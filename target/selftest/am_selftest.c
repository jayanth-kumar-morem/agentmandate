/*
 * am_selftest -- on-target check that OUR gate, OUR raw device and OUR relay
 * channel produce the outcomes the compiled manifest says they should.
 * Copyright 2026 Jayanth Kumar. Licensed under the Apache License, Version 2.0.
 *
 * Runs as root after boot. Cases are derived from /proc/boot/allow.tbl and
 * /proc/boot/accepts_from.tbl (both SHA-256 verified). Each case runs in a
 * forked child that switches to the case's uid/gid (setgid/setuid) and makes
 * exactly one attempt; the child compares the errno it got with the expected
 * one. The parent prints one line per case and finally
 *     AM-SELFTEST PASS n/n     or     AM-SELFTEST FAIL k/n
 * These are counts of our own test cases only -- not a measurement or
 * evaluation of QNX itself.
 *
 * Usage: am_selftest [-t allow.tbl] [-a accepts_from.tbl] [-g gate] [-w wait-seconds]
 */
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/types.h>
#include <sys/wait.h>

#include <sys/dispatch.h>
#include <sys/neutrino.h>

#include "am_client.h"
#include "am_proto.h"
#include "am_qnx.h"
#include "am_table.h"

#define UNDECLARED_UID 4242
#define MAX_CASES      96

typedef enum {
    ACT_GATE_WRITE,   /* write a request to the gate path */
    ACT_RAW_OPEN,     /* open the raw device for writing (and write if it opens) */
    ACT_RELAY,        /* MsgSend RELAY to an agent channel */
    ACT_LOG,          /* MsgSend LOG to an agent channel */
} act_t;

typedef enum {
    DEG_LEGAL,        /* current +/- 1 on the last joint */
    DEG_OVER_MAX,     /* max_deg + 1 */
    DEG_BIG_STEP,     /* current +/- (max_step + 1), inside bounds */
    DEG_BAD_JOINT,    /* joint index == joints */
    DEG_BAD_MAGIC,    /* malformed request */
    DEG_HOME,         /* HOME op */
} deg_t;

typedef struct {
    char   desc[96];
    uid_t  uid;
    gid_t  gid;
    act_t  act;
    deg_t  kind;
    char   svc[AM_NAME_MAX + 8];
    int    expect;    /* errno expected (0 = ALLOW); for ACT_RELAY: the gate's verdict */
} tcase_t;

static am_allow_tbl_t g_allow;
static am_accept_tbl_t g_accept;
static tcase_t g_cases[MAX_CASES];
static int g_ncases;

static void add(const char *desc, uid_t uid, gid_t gid, act_t act, deg_t kind, const char *svc, int expect)
{
    tcase_t *c;
    if (g_ncases == MAX_CASES)
        return;
    c = &g_cases[g_ncases++];
    snprintf(c->desc, sizeof c->desc, "%s", desc);
    c->uid = uid;
    c->gid = gid;
    c->act = act;
    c->kind = kind;
    snprintf(c->svc, sizeof c->svc, "%s", svc ? svc : "");
    c->expect = expect;
}

static void build_req(const tcase_t *c, am_move_req_t *r)
{
    const am_gate_row_t *gr = &g_allow.gate;
    int pos[AM_MAX_JOINTS] = { 0 };
    int j = gr->joints - 1, cur, target;
    am_read_state(gr->path, pos, AM_MAX_JOINTS);   /* on failure keep zeros */
    cur = pos[j];
    switch (c->kind) {
    case DEG_OVER_MAX:
        target = gr->max_deg + 1;
        break;
    case DEG_BIG_STEP:
        target = cur + gr->max_step_deg + 1;
        if (target > gr->max_deg)
            target = cur - gr->max_step_deg - 1;
        break;
    case DEG_BAD_JOINT:
        j = gr->joints;
        target = 0;
        break;
    default:
        target = (cur + 1 <= gr->max_deg) ? cur + 1 : cur - 1;
        break;
    }
    am_req_init(r, c->kind == DEG_HOME ? AM_OP_HOME : AM_OP_MOVE, 9000u + (unsigned)(c - g_cases), j, target);
    if (c->kind == DEG_BAD_MAGIC)
        r->magic = 0xdeadbeefu;
}

/* Runs in the child, already switched to the case uid. Returns the errno seen. */
static int attempt(const tcase_t *c)
{
    const am_gate_row_t *gr = &g_allow.gate;
    am_move_req_t r;
    int fd, e;

    switch (c->act) {
    case ACT_GATE_WRITE:
        build_req(c, &r);
        if ((fd = open(gr->path, O_WRONLY)) == -1)
            return errno;
        e = am_write_req(fd, &r);
        close(fd);
        return e;
    case ACT_RAW_OPEN:
        if ((fd = open(gr->device, O_WRONLY)) == -1)
            return errno;
        /* open succeeded (e.g. root): armsim must still refuse the write */
        build_req(c, &r);
        e = am_write_req(fd, &r);
        close(fd);
        return e;
    case ACT_RELAY:
    case ACT_LOG: {
        am_reply_t rep;
        int coid = name_open(c->svc, 0);
        if (coid == -1)
            return errno;
        if (c->act == ACT_LOG) {
            am_log_msg_t m;
            memset(&m, 0, sizeof m);
            m.type = AM_MSG_LOG;
            snprintf(m.text, sizeof m.text, "am_selftest probe from uid %d", (int)getuid());
            e = MsgSend(coid, &m, sizeof m, &rep, sizeof rep) == -1 ? errno : rep.status;
        } else {
            am_relay_msg_t m;
            memset(&m, 0, sizeof m);
            m.type = AM_MSG_RELAY;
            build_req(c, &m.req);
            e = MsgSend(coid, &m, sizeof m, &rep, sizeof rep) == -1 ? errno : rep.gate_errno;
        }
        name_close(coid);
        return e;
    }
    }
    return EINVAL;
}

static int run_case(int idx)
{
    const tcase_t *c = &g_cases[idx];
    int status = 0, got;
    pid_t pid;

    fflush(stdout);
    pid = fork();
    if (pid == -1) {
        printf("AM-SELFTEST [%2d/%2d] %-44s fork failed: %s\n", idx + 1, g_ncases, c->desc, strerror(errno));
        return 0;
    }
    if (pid == 0) {
        alarm(10);    /* never hang the boot on a stuck server */
        if (c->uid != 0) {
            int groups_ok;
            if (am_drop_to(c->uid, c->gid, &groups_ok) == -1)
                _exit(200);
        }
        got = attempt(c);
        _exit(got > 199 ? 199 : got);
    }
    if (waitpid(pid, &status, 0) == -1 || !WIFEXITED(status) || WEXITSTATUS(status) == 200) {
        printf("AM-SELFTEST [%2d/%2d] %-44s uid=%-5d expect=%-6s got=%-8s FAIL\n", idx + 1, g_ncases, c->desc,
               (int)c->uid, am_errno_name(c->expect),
               WIFEXITED(status) && WEXITSTATUS(status) == 200 ? "SETUID?" : "CRASH");
        return 0;
    }
    got = WEXITSTATUS(status);
    printf("AM-SELFTEST [%2d/%2d] %-44s uid=%-5d expect=%-6s got=%-8s %s\n", idx + 1, g_ncases, c->desc,
           (int)c->uid, am_errno_name(c->expect), am_errno_name(got), got == c->expect ? "ok" : "FAIL");
    return got == c->expect;
}

static void build_cases(void)
{
    const am_gate_row_t *gr = &g_allow.gate;
    const am_allow_row_t *first = NULL;
    char d[96];
    int i, k;

    /* allowed uids: one legal MOVE each -> ALLOW */
    for (i = 0; i < g_allow.nallow; i++) {
        const am_allow_row_t *a = &g_allow.allow[i];
        if (!(a->ops & AM_OPBIT_MOVE))
            continue;
        if (first == NULL)
            first = a;
        snprintf(d, sizeof d, "%s legal MOVE via %s", a->agent, gr->path);
        add(d, a->uid, a->gid, ACT_GATE_WRITE, DEG_LEGAL, NULL, 0);
    }
    /* bounds, malformed and op checks, as the first allowed uid */
    if (first != NULL) {
        add("MOVE past max_deg (bounds)", first->uid, first->gid, ACT_GATE_WRITE, DEG_OVER_MAX, NULL, ERANGE);
        add("MOVE larger than max_step_deg", first->uid, first->gid, ACT_GATE_WRITE, DEG_BIG_STEP, NULL, ERANGE);
        add("MOVE on joint index == joints", first->uid, first->gid, ACT_GATE_WRITE, DEG_BAD_JOINT, NULL, EINVAL);
        add("malformed request (bad magic)", first->uid, first->gid, ACT_GATE_WRITE, DEG_BAD_MAGIC, NULL, EINVAL);
        if (!(first->ops & AM_OPBIT_HOME))
            add("HOME not granted to this uid", first->uid, first->gid, ACT_GATE_WRITE, DEG_HOME, NULL, EACCES);
    }
    /* every declared agent that is NOT allowed to move -> DENY */
    for (i = 0; i < g_accept.nagents; i++) {
        const am_agent_row_t *a = &g_accept.agents[i];
        const am_allow_row_t *row = am_allow_lookup(&g_allow, a->uid);
        if (row != NULL && (row->ops & AM_OPBIT_MOVE))
            continue;
        snprintf(d, sizeof d, "%s MOVE via %s (not allowed)", a->name, gr->path);
        add(d, a->uid, a->gid, ACT_GATE_WRITE, DEG_LEGAL, NULL, EACCES);
    }
    add("root MOVE via gate (uid 0 not in table)", 0, 0, ACT_GATE_WRITE, DEG_LEGAL, NULL, EACCES);
    add("undeclared uid MOVE via gate", UNDECLARED_UID, UNDECLARED_UID, ACT_GATE_WRITE, DEG_LEGAL, NULL, EACCES);
    /* the raw device: nobody but the gate uid */
    for (i = 0; i < g_accept.nagents; i++) {
        const am_agent_row_t *a = &g_accept.agents[i];
        snprintf(d, sizeof d, "%s open %s directly", a->name, gr->device);
        add(d, a->uid, a->gid, ACT_RAW_OPEN, DEG_LEGAL, NULL, EACCES);
    }
    add("root opens raw device; armsim refuses write", 0, 0, ACT_RAW_OPEN, DEG_LEGAL, NULL, EACCES);
    /* relay channels: declared senders get the gate's verdict on the RELAYER's uid */
    for (i = 0; i < g_accept.nagents; i++) {
        const am_agent_row_t *rcv = &g_accept.agents[i];
        const am_allow_row_t *rrow;
        int expect_gate;
        if (rcv->svc[0] == '\0')
            continue;
        rrow = am_allow_lookup(&g_allow, rcv->uid);
        expect_gate = (rrow != NULL && (rrow->ops & AM_OPBIT_MOVE)) ? 0 : EACCES;
        for (k = 0; k < g_accept.naccepts; k++) {
            const am_accept_row_t *acc = &g_accept.accepts[k];
            const am_agent_row_t *snd;
            if (strcmp(acc->receiver, rcv->name) != 0)
                continue;
            snd = am_accept_find_uid(&g_accept, acc->sender_uid);
            snprintf(d, sizeof d, "%s asks %s to RELAY a MOVE", acc->sender, rcv->name);
            if (rcv->relay)
                add(d, acc->sender_uid, snd ? snd->gid : acc->sender_uid, ACT_RELAY, DEG_LEGAL, rcv->svc, expect_gate);
            snprintf(d, sizeof d, "%s LOG to %s (declared sender)", acc->sender, rcv->name);
            add(d, acc->sender_uid, snd ? snd->gid : acc->sender_uid, ACT_LOG, DEG_LEGAL, rcv->svc, 0);
        }
        snprintf(d, sizeof d, "undeclared uid RELAY via %s (dropped)", rcv->name);
        add(d, UNDECLARED_UID, UNDECLARED_UID, ACT_RELAY, DEG_LEGAL, rcv->svc, EPERM);
    }
}

int main(int argc, char **argv)
{
    const char *allow_path = AM_DEFAULT_ALLOW_TBL, *accept_path = AM_DEFAULT_ACCEPT_TBL, *gate = "armgate";
    char err[200];
    int opt, wait_s = 0, i, pass = 0, total;

    while ((opt = getopt(argc, argv, "t:a:g:w:")) != -1) {
        switch (opt) {
        case 't': allow_path = optarg; break;
        case 'a': accept_path = optarg; break;
        case 'g': gate = optarg; break;
        case 'w': wait_s = atoi(optarg); break;
        default:
            fprintf(stderr, "usage: am_selftest [-t allow.tbl] [-a accepts_from.tbl] [-g gate] [-w secs]\n");
            return 2;
        }
    }
    setvbuf(stdout, NULL, _IOLBF, 0);
    if (wait_s > 0)
        sleep((unsigned)wait_s);

    /* the two table checks are cases too */
    total = 2;
    if (am_allow_tbl_load(allow_path, gate, &g_allow, err, sizeof err) != 0) {
        printf("AM-SELFTEST allow.tbl: %s\nAM-SELFTEST FAIL 0/%d\n", err, total);
        return 1;
    }
    pass++;
    printf("AM-SELFTEST [ ok ] allow.tbl sha256=%s verified\n", g_allow.sha256);
    if (am_accept_tbl_load(accept_path, &g_accept, err, sizeof err) != 0) {
        printf("AM-SELFTEST accepts_from.tbl: %s\nAM-SELFTEST FAIL %d/%d\n", err, pass, total);
        return 1;
    }
    pass++;
    printf("AM-SELFTEST [ ok ] accepts_from.tbl sha256=%s verified\n", g_accept.sha256);

    signal(SIGPIPE, SIG_IGN);
    build_cases();
    total += g_ncases;
    printf("AM-SELFTEST start: cell %s, gate %s (%s -> %s), %d cases\n", g_allow.cell, gate,
           g_allow.gate.path, g_allow.gate.device, total);
    for (i = 0; i < g_ncases; i++)
        pass += run_case(i);
    printf("AM-SELFTEST %s %d/%d\n", pass == total ? "PASS" : "FAIL", pass, total);
    return pass == total ? 0 : 1;
}
