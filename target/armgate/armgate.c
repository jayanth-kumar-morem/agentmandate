/*
 * armgate -- the /dev/arm gatekeeper resource manager.
 * Copyright 2026 Jayanth Kumar. Licensed under the Apache License, Version 2.0.
 *
 * Usage (as written by `mandate compile` into startup-agents.sh):
 *   armgate -g <gate> -p /dev/arm -m 0666 -r /dev/armraw -t /proc/boot/allow.tbl -u <uid>:<gid> [-k]
 *
 * Start-up (fail closed: any error => exit, so /dev/arm never appears):
 *   1. load allow.tbl, verify the SHA-256 in its header line over the body and
 *      PRINT it (B4 compares it with the host's generated/allow.sha256);
 *   2. check the table's "gate" row matches -g/-p/-r/-u;
 *   3. resmgr_attach(-p) with mode -m (0666: anyone may open, the caller's uid
 *      decides) -- needs root for the pathname space;
 *   4. drop to the gate uid/gid (setgid/setuid) unless -k;
 *   5. open the raw device (mode 0600, owned by the gate uid; armsim also checks
 *      every message comes from the gate uid).
 *
 * Every write() of an am_move_req_t is judged, in this order:
 *   kernel-supplied caller credentials (ConnectClientInfo on ctp->info.scoid)
 *   -> request well-formed -> uid in allow table -> op allowed for uid
 *   -> joint index -> angle within [min_deg,max_deg] -> |target-current| <= max_step_deg
 *   -> forward to the raw device.
 * Each decision is logged as one line to stderr (console) and to slog2:
 *   [armgate] ALLOW uid=2001 pid=12 op=MOVE j=0 deg=10 from=0 seq=1
 *   [armgate] DENY uid=2002 pid=13 op=MOVE j=0 deg=170 seq=1 reason=uid-not-in-allow-table
 * write() returns sizeof(request) on ALLOW, else -1 with errno (see am_proto.h).
 *
 * read() on /dev/arm returns the current joint state as one text line (anyone
 * may read it; reading cannot move the arm).
 *
 * Single-threaded dispatch loop: decisions and the position bookkeeping used
 * by the step bound are serialised.
 */
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/stat.h>
#include <sys/types.h>

#include <sys/iofunc.h>
#include <sys/dispatch.h>
#ifndef AM_NO_SLOG2
#include <sys/slog2.h>
#endif

#include "am_proto.h"
#include "am_qnx.h"
#include "am_table.h"

static struct {
    const char    *gate;
    const char    *path;
    const char    *raw;
    const char    *table_path;
    unsigned       mode;
    uid_t          uid;
    gid_t          gid;
    int            keep_root;
    int            rawfd;
    am_allow_tbl_t tbl;
    int            pos[AM_MAX_JOINTS];
    unsigned long  nallow;
    unsigned long  ndeny;
} g = {
    .gate = "armgate",
    .path = AM_DEFAULT_GATE_PATH,
    .raw = AM_DEFAULT_RAW_PATH,
    .table_path = AM_DEFAULT_ALLOW_TBL,
    .mode = 0666,
    .rawfd = -1,
};

static iofunc_attr_t g_attr;

#ifndef AM_NO_SLOG2
static slog2_buffer_t g_slog;
static int g_slog_ok;

static void slog_init(void)
{
    /* slog2_buffer_set_config_t / slog2_register() as in QNX 8.0 <sys/slog2.h>, link with
     * -lslog2 (B3: compiles, and no registration warning on the boot console). If slogger2 is
     * not running, registration fails and we continue with console logging only. */
    slog2_buffer_set_config_t cfg;
    memset(&cfg, 0, sizeof cfg);
    cfg.buffer_set_name = "armgate";
    cfg.num_buffers = 1;
    cfg.verbosity_level = SLOG2_INFO;
    cfg.buffer_config[0].buffer_name = "decisions";
    cfg.buffer_config[0].num_pages = 4;
    if (slog2_register(&cfg, &g_slog, 0) == 0) {
        g_slog_ok = 1;
    } else {
        fprintf(stderr, "[armgate] warning: slog2_register failed (%s); logging to console only\n",
                strerror(errno));
    }
}
#endif

/* One line to the console (stderr) and the same line to slog2. */
__attribute__((format(printf, 1, 2)))
static void logline(const char *fmt, ...)
{
    char line[256];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(line, sizeof line, fmt, ap);
    va_end(ap);
    fprintf(stderr, "[armgate] %s\n", line);
#ifndef AM_NO_SLOG2
    if (g_slog_ok)
        slog2f(g_slog, 0, SLOG2_INFO, "%s", line);
#endif
}

static int deny(const am_creds_t *cr, const am_move_req_t *r, const char *reason, int err)
{
    g.ndeny++;
    if (r != NULL && r->op == AM_OP_MOVE)
        logline("DENY uid=%d pid=%d op=MOVE j=%d deg=%d seq=%u reason=%s",
                cr ? (int)cr->euid : -1, cr ? (int)cr->pid : -1, (int)r->joint, (int)r->deg,
                (unsigned)r->seq, reason);
    else
        logline("DENY uid=%d pid=%d op=%s seq=%u reason=%s",
                cr ? (int)cr->euid : -1, cr ? (int)cr->pid : -1,
                r ? am_op_name(r->op) : "?", r ? (unsigned)r->seq : 0u, reason);
    return err;
}

/* Decide on one request. Returns 0 (ALLOW, forwarded) or an errno. */
static int judge(const am_creds_t *cr, const am_move_req_t *r)
{
    const am_gate_row_t *gr = &g.tbl.gate;
    const am_allow_row_t *row;
    int from;

    if (r->magic != AM_REQ_MAGIC || r->version != AM_PROTO_VERSION)
        return deny(cr, NULL, "malformed-request", EINVAL);
    if (am_op_bit(r->op) == 0)
        return deny(cr, r, "unknown-op", EINVAL);

    row = am_allow_lookup(&g.tbl, cr->euid);
    if (row == NULL)
        return deny(cr, r, "uid-not-in-allow-table", EACCES);
    if ((row->ops & am_op_bit(r->op)) == 0)
        return deny(cr, r, "op-not-allowed-for-uid", EACCES);

    if (r->op == AM_OP_MOVE) {
        if (r->joint < 0 || r->joint >= gr->joints)
            return deny(cr, r, "joint-out-of-range", EINVAL);
        if (r->deg < gr->min_deg || r->deg > gr->max_deg)
            return deny(cr, r, "angle-out-of-bounds", ERANGE);
        from = g.pos[r->joint];
        if (abs(r->deg - from) > gr->max_step_deg)
            return deny(cr, r, "step-too-large", ERANGE);
        g.nallow++;
        logline("ALLOW uid=%d pid=%d op=MOVE j=%d deg=%d from=%d seq=%u agent=%s",
                (int)cr->euid, (int)cr->pid, (int)r->joint, (int)r->deg, from, (unsigned)r->seq, row->agent);
    } else {
        /* HOME must be granted explicitly ("home" in the agent's ops); it is a
         * reset to 0 on every joint and is not subject to the step bound. */
        g.nallow++;
        logline("ALLOW uid=%d pid=%d op=HOME seq=%u agent=%s",
                (int)cr->euid, (int)cr->pid, (unsigned)r->seq, row->agent);
    }

    /* forward: the raw device sees the gate's uid, never the agent's */
    if (write(g.rawfd, r, sizeof *r) != (ssize_t)sizeof *r) {
        int e = errno;
        logline("ERROR forward to %s failed after ALLOW: %s (seq=%u)", g.raw, strerror(e), (unsigned)r->seq);
        return EIO;
    }
    if (r->op == AM_OP_MOVE)
        g.pos[r->joint] = r->deg;
    else
        memset(g.pos, 0, sizeof g.pos);
    return 0;
}

static int io_write(resmgr_context_t *ctp, io_write_t *msg, RESMGR_OCB_T *ocb)
{
    am_move_req_t req;
    am_creds_t cr;
    size_t nbytes;
    int status;

    if ((status = iofunc_write_verify(ctp, msg, ocb, NULL)) != EOK)
        return status;
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE)
        return ENOSYS;
    nbytes = _IO_WRITE_GET_NBYTES(msg);                 /* SDP 8.0 macro (B3: compiles, writes work) */

    /* who is asking: from the kernel, per message -- not from the request body */
    if (am_client_creds(ctp->info.scoid, &cr) == -1) {
        logline("DENY uid=? pid=%d op=? reason=no-client-info (%s)", (int)ctp->info.pid, strerror(errno));
        g.ndeny++;
        return EACCES;
    }
    if (nbytes != sizeof req)
        return deny(&cr, NULL, "malformed-request", EINVAL);
    if (MsgRead(ctp->rcvid, &req, sizeof req, sizeof(msg->i)) != (ssize_t)sizeof req)
        return deny(&cr, NULL, "malformed-request", EINVAL);

    status = judge(&cr, &req);
    if (status != 0)
        return status;
    _IO_SET_WRITE_NBYTES(ctp, nbytes);                  /* SDP 8.0 macro (B3: compiles, writes work) */
    return EOK;
}

static int io_read(resmgr_context_t *ctp, io_read_t *msg, RESMGR_OCB_T *ocb)
{
    char text[512];
    size_t len, nbytes, off;
    int status, j, n;

    if ((status = iofunc_read_verify(ctp, msg, ocb, NULL)) != EOK)
        return status;
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE)
        return ENOSYS;
    nbytes = _IO_READ_GET_NBYTES(msg);                  /* SDP 8.0 macro (B3: compiles, writes work) */

    n = snprintf(text, sizeof text, "gate=%s actuator=%s joints=%d allow=%lu deny=%lu pos=",
                 g.tbl.gate.gate, g.tbl.gate.actuator, g.tbl.gate.joints, g.nallow, g.ndeny);
    for (j = 0; j < g.tbl.gate.joints && n > 0 && (size_t)n < sizeof text; j++)
        n += snprintf(text + n, sizeof text - (size_t)n, "%s%d", j ? " " : "", g.pos[j]);
    if (n > 0 && (size_t)n < sizeof text - 1) {
        text[n++] = '\n';
        text[n] = '\0';
    }
    len = strlen(text);

    off = (size_t)ocb->offset;
    if (off >= len)
        nbytes = 0;
    else if (nbytes > len - off)
        nbytes = len - off;
    ocb->offset += (off_t)nbytes;
    MsgReply(ctp->rcvid, (long)nbytes, text + (off < len ? off : len), nbytes);
    return _RESMGR_NOREPLY;
}

static void usage(void)
{
    fprintf(stderr, "usage: armgate -g <gate> -p <path> -m <octal-mode> -r <raw-device> -t <allow.tbl> "
                    "-u <uid>:<gid> [-k]\n");
    exit(2);
}

__attribute__((format(printf, 1, 2), noreturn))
static void fatal(const char *fmt, ...)
{
    char line[320];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(line, sizeof line, fmt, ap);
    va_end(ap);
    fprintf(stderr, "[armgate] FATAL %s -- refusing to serve (fail closed)\n", line);
    exit(1);
}

int main(int argc, char **argv)
{
    resmgr_connect_funcs_t connect_funcs;
    resmgr_io_funcs_t io_funcs;
    resmgr_attr_t rattr;
    dispatch_t *dpp;
    dispatch_context_t *ctp;
    char err[200];
    int have_ids = 0, opt, i, tries;

    while ((opt = getopt(argc, argv, "g:p:m:r:t:u:k")) != -1) {
        switch (opt) {
        case 'g': g.gate = optarg; break;
        case 'p': g.path = optarg; break;
        case 'r': g.raw = optarg; break;
        case 't': g.table_path = optarg; break;
        case 'k': g.keep_root = 1; break;
        case 'm':
            if (am_parse_mode(optarg, &g.mode) != 0)
                usage();
            break;
        case 'u':
            if (am_parse_uidgid(optarg, &g.uid, &g.gid) != 0)
                usage();
            have_ids = 1;
            break;
        default:
            usage();
        }
    }
    if (!have_ids)
        usage();

#ifndef AM_NO_SLOG2
    slog_init();
#endif

    /* 1. table + digest */
    if (am_allow_tbl_load(g.table_path, g.gate, &g.tbl, err, sizeof err) != 0)
        fatal("%s: %s", g.table_path, err);
    logline("allow.tbl sha256=%s verified (cell %s, gate %s)", g.tbl.sha256, g.tbl.cell, g.gate);

    /* 2. the table must describe exactly the gate we were asked to be */
    if (strcmp(g.tbl.gate.path, g.path) != 0 || strcmp(g.tbl.gate.device, g.raw) != 0 ||
        g.tbl.gate.uid != g.uid || g.tbl.gate.gid != g.gid)
        fatal("allow.tbl gate row (%s %s uid %d) does not match arguments (%s %s uid %d)",
              g.tbl.gate.path, g.tbl.gate.device, (int)g.tbl.gate.uid, g.path, g.raw, (int)g.uid);
    logline("bounds: %s %d joints, [%d, %d] deg, max step %d deg", g.tbl.gate.actuator, g.tbl.gate.joints,
            g.tbl.gate.min_deg, g.tbl.gate.max_deg, g.tbl.gate.max_step_deg);
    for (i = 0; i < g.tbl.nallow; i++)
        logline("allow uid=%d (%s) ops=%s%s%s", (int)g.tbl.allow[i].uid, g.tbl.allow[i].agent,
                (g.tbl.allow[i].ops & AM_OPBIT_MOVE) ? "MOVE" : "",
                (g.tbl.allow[i].ops & AM_OPBIT_MOVE) && (g.tbl.allow[i].ops & AM_OPBIT_HOME) ? "," : "",
                (g.tbl.allow[i].ops & AM_OPBIT_HOME) ? "HOME" : "");
    if (g.tbl.nallow == 0)
        logline("allow table is empty: every request will be denied");

    /* 3. pathname */
    if ((dpp = dispatch_create()) == NULL)
        fatal("dispatch_create: %s", strerror(errno));
    memset(&rattr, 0, sizeof rattr);
    rattr.nparts_max = 1;
    rattr.msg_max_size = 2048;
    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &connect_funcs, _RESMGR_IO_NFUNCS, &io_funcs);
    io_funcs.write = io_write;
    io_funcs.read = io_read;
    iofunc_attr_init(&g_attr, S_IFCHR | g.mode, NULL, NULL);
    g_attr.uid = g.uid;
    g_attr.gid = g.gid;
    if (resmgr_attach(dpp, &rattr, g.path, _FTYPE_ANY, 0, &connect_funcs, &io_funcs, &g_attr) == -1)
        fatal("resmgr_attach %s: %s", g.path, strerror(errno));

    /* 4. drop root: from here on the gate is just uid g.uid */
    if (!g.keep_root) {
        int groups_ok;
        if (am_drop_to(g.uid, g.gid, &groups_ok) == -1)
            fatal("drop privileges to %d:%d: %s", (int)g.uid, (int)g.gid, strerror(errno));
        if (!groups_ok)
            logline("warning: setgroups failed; supplementary groups not cleared");
    } else {
        logline("warning: -k given, keeping root (debug fallback; armsim must then be told -o 0:0)");
    }

    /* 5. raw device (armsim may still be starting) */
    for (tries = 0; tries < 10 && (g.rawfd = open(g.raw, O_WRONLY)) == -1; tries++)
        sleep(1);
    if (g.rawfd == -1)
        fatal("open %s: %s", g.raw, strerror(errno));

    logline("serving %s (mode %04o) as uid %d; forwarding allowed moves to %s",
            g.path, g.mode, (int)geteuid(), g.raw);

    ctp = dispatch_context_alloc(dpp);
    for (;;) {
        if ((ctp = dispatch_block(ctp)) == NULL)
            fatal("dispatch_block: %s", strerror(errno));
        dispatch_handler(ctp);
    }
}
