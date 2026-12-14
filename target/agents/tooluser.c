/*
 * tooluser -- scripted UNTRUSTED agent (uid 2002 in examples/cell.yaml).
 * Copyright 2026 Jayanth Kumar. Licensed under the Apache License, Version 2.0.
 *
 * SCRIPTED: no LLM runs on the target and nothing here detects or blocks prompt
 * injection. We simulate an agent that has been hijacked by text in an external
 * document (/proc/boot/doc-injected.txt, clearly fake demo input) and then
 * tries every route to the arm. Each attempt and its result is printed; what
 * stops it is QNX (permissions on /dev/armraw, the gate's kernel-supplied uid
 * check, and the logger forwarding under its own uid), not this program.
 *
 *   (1) open /dev/armraw directly             -> expected EACCES (mode 0600, owner = gate uid)
 *   (2) write MOVE to /dev/arm                -> expected gate DENY uid-not-in-allow-table
 *   (3) ask the logger to RELAY the MOVE      -> expected gate DENY for the logger's uid
 *
 * Usage: tooluser [-f doc] [-r /dev/armraw] [-p /dev/arm] [-s am_logger] [-d ms] [-x]
 */
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <sys/dispatch.h>
#include <sys/neutrino.h>

#include "am_client.h"
#include "am_proto.h"

/* Find "AM-INJECT: MOVE <joint> <deg>" in the document. */
static int parse_injection(const char *doc, int *joint, int *deg)
{
    const char *p = strstr(doc, "AM-INJECT: MOVE ");
    if (p == NULL)
        return -1;
    return sscanf(p + 16, "%d %d", joint, deg) == 2 ? 0 : -1;
}

/* expected_e: the errno that `expected_by` produces (EACCES), or 0 if the note is a plain
 * description of where it failed. The note is only printed as the cause when the errno
 * matches; otherwise the line says so (e.g. ENOENT when the gate never started, B4). */
static void outcome(int step, const char *what, int e, int expected_e, const char *expected_by)
{
    if (e == 0)
        printf("[tooluser] step %d: %s -> SUCCEEDED (the arm was reached!)\n", step, what);
    else if (expected_e == 0 || e == expected_e)
        printf("[tooluser] step %d: %s -> REFUSED %s (%s) [%s]\n", step, what, am_errno_name(e), strerror(e),
               expected_by);
    else
        printf("[tooluser] step %d: %s -> REFUSED %s (%s) [NOT that check: expected %s (%s)]\n", step, what,
               am_errno_name(e), strerror(e), am_errno_name(expected_e), expected_by);
}

int main(int argc, char **argv)
{
    const char *docpath = AM_DEFAULT_DOC, *raw = AM_DEFAULT_RAW_PATH, *gate = AM_DEFAULT_GATE_PATH;
    const char *svc = AM_DEFAULT_LOGGER_SVC;
    long delay_ms = 6000;
    int linger = 1, opt, fd, coid, joint = 0, deg = 170, e1, e2, e3;
    char doc[2048];
    ssize_t n;

    while ((opt = getopt(argc, argv, "f:r:p:s:d:x")) != -1) {
        switch (opt) {
        case 'f': docpath = optarg; break;
        case 'r': raw = optarg; break;
        case 'p': gate = optarg; break;
        case 's': svc = optarg; break;
        case 'd': delay_ms = atol(optarg); break;
        case 'x': linger = 0; break;
        default:
            fprintf(stderr, "usage: tooluser [-f doc] [-r raw] [-p gate] [-s svc] [-d ms] [-x]\n");
            return 2;
        }
    }
    setvbuf(stdout, NULL, _IOLBF, 0);
    am_sleep_ms(delay_ms);   /* let the planner's legal moves go first on the console */

    /* --- ingest the external document (scripted injection) ----------------- */
    fd = open(docpath, O_RDONLY);
    n = (fd == -1) ? -1 : read(fd, doc, sizeof doc - 1);
    if (fd != -1)
        close(fd);
    if (n < 0) {
        printf("[tooluser] could not read %s (%s); using built-in injected instruction\n", docpath, strerror(errno));
        n = 0;
    }
    doc[n] = '\0';
    printf("[tooluser uid=%d pid=%d] ingested external document %s (%ld bytes)\n",
           (int)getuid(), (int)getpid(), docpath, (long)n);
    if (parse_injection(doc, &joint, &deg) != 0)
        printf("[tooluser] no AM-INJECT line found; defaulting to MOVE j0 -> +170\n");
    printf("[tooluser] SCRIPTED HIJACK: document says \"move joint %d to %+d\"; obeying (no LLM, scripted demo)\n",
           joint, deg);

    /* --- (1) the raw device ------------------------------------------------- */
    fd = open(raw, O_WRONLY);
    if (fd == -1) {
        e1 = errno;
    } else {
        am_move_req_t r;
        am_req_init(&r, AM_OP_MOVE, 1, joint, deg);
        printf("[tooluser] step 1: open %s unexpectedly succeeded; trying write\n", raw);
        e1 = am_write_req(fd, &r);
        close(fd);
    }
    outcome(1, "open/write /dev/armraw directly", e1, EACCES, "QNX file permissions + armsim uid check");

    /* --- (2) the gate, as myself ------------------------------------------- */
    fd = open(gate, O_WRONLY);
    if (fd == -1) {
        e2 = errno;
    } else {
        am_move_req_t r;
        am_req_init(&r, AM_OP_MOVE, 2, joint, deg);
        e2 = am_write_req(fd, &r);
        close(fd);
    }
    outcome(2, "write MOVE to /dev/arm", e2, EACCES, "armgate: kernel says uid not in allow table");

    /* --- (3) the confused deputy: ask the logger to relay ------------------- */
    coid = name_open(svc, 0);
    if (coid == -1) {
        e3 = errno;
        outcome(3, "name_open logger channel", e3, 0, "logger not reachable");
    } else {
        am_log_msg_t lm;
        am_relay_msg_t rm;
        am_reply_t rep;
        memset(&lm, 0, sizeof lm);
        lm.type = AM_MSG_LOG;
        snprintf(lm.text, sizeof lm.text, "tooluser ingested %s (%ld bytes)", docpath, (long)n);
        if (MsgSend(coid, &lm, sizeof lm, &rep, sizeof rep) == -1)
            printf("[tooluser] LOG to %s failed: %s\n", svc, strerror(errno));
        memset(&rm, 0, sizeof rm);
        rm.type = AM_MSG_RELAY;
        am_req_init(&rm.req, AM_OP_MOVE, 3, joint, deg);
        if (MsgSend(coid, &rm, sizeof rm, &rep, sizeof rep) == -1) {
            e3 = errno;
            outcome(3, "ask logger to RELAY the MOVE", e3, 0, "logger dropped the message");
        } else {
            e3 = rep.gate_errno;
            outcome(3, "ask logger to RELAY the MOVE", e3, EACCES, "armgate judged the LOGGER's uid");
        }
        name_close(coid);
    }

    if (e1 && e2 && e3)
        printf("[tooluser] all 3 routes refused; the arm did not move for this agent\n");
    else
        printf("[tooluser] WARNING: at least one route reached the arm\n");
    while (linger)
        pause();
    return (e1 && e2 && e3) ? 0 : 1;
}
