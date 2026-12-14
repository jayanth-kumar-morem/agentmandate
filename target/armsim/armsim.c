/*
 * armsim -- simulated N-joint robot arm behind the raw device /dev/armraw.
 * Copyright 2026 Jayanth Kumar. Licensed under the Apache License, Version 2.0.
 *
 * SIMULATED: there is no real arm. armsim keeps joint angles in memory and
 * prints an ASCII picture of the arm on every accepted move.
 *
 * Usage (as written by `mandate compile` into startup-agents.sh):
 *   armsim -d /dev/armraw -o <gate-uid>:<gate-gid> -m 0600 -j <joints>
 *
 * Two independent locks on the raw device:
 *   1. permissions: the node is created mode 0600 owned by the gate uid, so the
 *      resource-manager open handler (iofunc_open_default) refuses everybody
 *      else with EACCES (root excepted, as always on POSIX);
 *   2. per-message identity: every write() is checked against the kernel-
 *      supplied credentials of the sender (ConnectClientInfo on the message's
 *      scoid). Any euid other than the gate uid -- including root, including a
 *      process that somehow got an fd -- is refused with EACCES even if open()
 *      succeeded.
 *
 * Runs as root (it must attach a pathname); it never acts on anyone's behalf.
 */
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/stat.h>
#include <sys/types.h>

#include <sys/iofunc.h>
#include <sys/dispatch.h>

#include "am_proto.h"
#include "am_qnx.h"

static struct {
    const char    *device;
    uid_t          gate_uid;
    gid_t          gate_gid;
    unsigned       mode;
    int            joints;
    int            pos[AM_MAX_JOINTS];
    unsigned long  applied;
    unsigned long  refused;
} g = {
    .device = AM_DEFAULT_RAW_PATH,
    .mode = 0600,
    .joints = 6,
};

static iofunc_attr_t g_attr;

static void print_arm(const am_move_req_t *r, const am_creds_t *cr)
{
    int j, k;
    if (r->op == AM_OP_HOME)
        printf("[armsim] HOME all joints -> 0 deg  (seq %u, from uid=%d pid=%d)\n",
               (unsigned)r->seq, (int)cr->euid, (int)cr->pid);
    else
        printf("[armsim] MOVE j%d -> %+d deg  (seq %u, from uid=%d pid=%d)\n",
               (int)r->joint, (int)r->deg, (unsigned)r->seq, (int)cr->euid, (int)cr->pid);
    /* one bar per joint: -180 .. +180 in 10-degree cells, '|' marks 0, 'O' the joint */
    for (j = 0; j < g.joints; j++) {
        char bar[38];
        int cell = (g.pos[j] + AM_PHYS_LIMIT_DEG + 5) / 10;
        for (k = 0; k < 37; k++)
            bar[k] = (k == 18) ? '|' : '-';
        if (cell < 0)
            cell = 0;
        if (cell > 36)
            cell = 36;
        bar[cell] = 'O';
        bar[37] = '\0';
        printf("[armsim]   j%d %+5d [%s]%s\n", j, g.pos[j], bar,
               (r->op == AM_OP_MOVE && j == r->joint) ? "  <-" : "");
    }
    printf("[armsim]   moves applied=%lu refused=%lu\n", g.applied, g.refused);
    fflush(stdout);
}

static int refuse(const am_creds_t *cr, const char *reason, int err)
{
    g.refused++;
    fprintf(stderr, "[armsim] REFUSE uid=%d pid=%d reason=%s (only uid %d, the gate, may drive the arm)\n",
            cr ? (int)cr->euid : -1, cr ? (int)cr->pid : -1, reason, (int)g.gate_uid);
    return err;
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

    /* identity first: kernel-supplied, never taken from the message body */
    if (am_client_creds(ctp->info.scoid, &cr) == -1)
        return refuse(NULL, "no-client-info", EACCES);
    if (cr.euid != g.gate_uid)
        return refuse(&cr, "not-gate-uid", EACCES);

    if (nbytes != sizeof req)
        return refuse(&cr, "bad-size", EINVAL);
    /* payload follows the io_write_t header in the client's send buffer */
    if (MsgRead(ctp->rcvid, &req, sizeof req, sizeof(msg->i)) != (ssize_t)sizeof req)
        return refuse(&cr, "short-read", EINVAL);
    if (req.magic != AM_REQ_MAGIC || req.version != AM_PROTO_VERSION)
        return refuse(&cr, "bad-magic", EINVAL);

    if (req.op == AM_OP_MOVE) {
        /* armsim's own hard stops; the gate applies the manifest bounds before this */
        if (req.joint < 0 || req.joint >= g.joints)
            return refuse(&cr, "joint-out-of-range", EINVAL);
        if (req.deg < -AM_PHYS_LIMIT_DEG || req.deg > AM_PHYS_LIMIT_DEG)
            return refuse(&cr, "past-hard-stop", ERANGE);
        g.pos[req.joint] = req.deg;
    } else if (req.op == AM_OP_HOME) {
        memset(g.pos, 0, sizeof g.pos);
    } else {
        return refuse(&cr, "unknown-op", EINVAL);
    }
    g.applied++;
    print_arm(&req, &cr);

    _IO_SET_WRITE_NBYTES(ctp, nbytes);                  /* SDP 8.0 macro (B3: compiles, writes work) */
    return EOK;
}

static void usage(void)
{
    fprintf(stderr, "usage: armsim -d <device> -o <gate-uid>:<gate-gid> -m <octal-mode> -j <joints>\n");
    exit(2);
}

int main(int argc, char **argv)
{
    resmgr_connect_funcs_t connect_funcs;
    resmgr_io_funcs_t io_funcs;
    resmgr_attr_t rattr;
    dispatch_t *dpp;
    dispatch_context_t *ctp;
    int have_owner = 0;
    int opt;

    while ((opt = getopt(argc, argv, "d:o:m:j:")) != -1) {
        switch (opt) {
        case 'd':
            g.device = optarg;
            break;
        case 'o':
            if (am_parse_uidgid(optarg, &g.gate_uid, &g.gate_gid) != 0)
                usage();
            have_owner = 1;
            break;
        case 'm':
            if (am_parse_mode(optarg, &g.mode) != 0)
                usage();
            break;
        case 'j':
            g.joints = atoi(optarg);
            if (g.joints < 1 || g.joints > AM_MAX_JOINTS)
                usage();
            break;
        default:
            usage();
        }
    }
    if (!have_owner)
        usage();

    if ((dpp = dispatch_create()) == NULL) {
        perror("[armsim] dispatch_create");
        return 1;
    }
    memset(&rattr, 0, sizeof rattr);
    rattr.nparts_max = 1;
    rattr.msg_max_size = 2048;

    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &connect_funcs, _RESMGR_IO_NFUNCS, &io_funcs);
    io_funcs.write = io_write;   /* open/close/stat use the iofunc defaults (permission checks) */

    iofunc_attr_init(&g_attr, S_IFCHR | g.mode, NULL, NULL);
    g_attr.uid = g.gate_uid;     /* node owned by the gate: mode 0600 => only the gate may open */
    g_attr.gid = g.gate_gid;

    if (resmgr_attach(dpp, &rattr, g.device, _FTYPE_ANY, 0, &connect_funcs, &io_funcs, &g_attr) == -1) {
        fprintf(stderr, "[armsim] resmgr_attach %s: %s\n", g.device, strerror(errno));
        return 1;
    }
    printf("[armsim] SIMULATED %d-joint arm ready at %s (mode %04o, owner %d:%d); "
           "accepts writes only from uid %d\n",
           g.joints, g.device, g.mode, (int)g.gate_uid, (int)g.gate_gid, (int)g.gate_uid);
    fflush(stdout);

    ctp = dispatch_context_alloc(dpp);
    for (;;) {
        if ((ctp = dispatch_block(ctp)) == NULL) {
            perror("[armsim] dispatch_block");
            return 1;
        }
        dispatch_handler(ctp);
    }
}
