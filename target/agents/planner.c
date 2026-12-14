/*
 * planner -- scripted trusted agent (uid 2001 in examples/cell.yaml).
 * Copyright 2026 Jayanth Kumar. Licensed under the Apache License, Version 2.0.
 *
 * SCRIPTED: no LLM runs on the target. The planner issues a short fixed
 * sequence of legal moves through the gate (/dev/arm) and prints each result.
 * It never touches /dev/armraw. After the script it stays alive (so `pidin`
 * shows it under its own uid) unless -x is given.
 *
 * Usage: planner [-p /dev/arm] [-d <start-delay-ms>] [-i <interval-ms>] [-x]
 */
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "am_client.h"
#include "am_proto.h"

/* relative moves; each stays within max_step_deg (15) of the current angle */
static const struct { int joint; int delta; } script[] = {
    { 0, +10 }, { 1, -12 }, { 2, +15 }, { 0, +10 }, { 3, +5 }, { 1, +6 },
};

int main(int argc, char **argv)
{
    const char *gate = AM_DEFAULT_GATE_PATH;
    long delay_ms = 1000, interval_ms = 600;
    int linger = 1, opt, fd, n, ok = 0;
    int pos[AM_MAX_JOINTS] = { 0 };
    unsigned i;

    while ((opt = getopt(argc, argv, "p:d:i:x")) != -1) {
        switch (opt) {
        case 'p': gate = optarg; break;
        case 'd': delay_ms = atol(optarg); break;
        case 'i': interval_ms = atol(optarg); break;
        case 'x': linger = 0; break;
        default:
            fprintf(stderr, "usage: planner [-p /dev/arm] [-d ms] [-i ms] [-x]\n");
            return 2;
        }
    }
    setvbuf(stdout, NULL, _IOLBF, 0);
    am_sleep_ms(delay_ms);
    printf("[planner uid=%d pid=%d] starting scripted plan (%u moves) via %s\n",
           (int)getuid(), (int)getpid(), (unsigned)(sizeof script / sizeof script[0]), gate);

    if ((n = am_read_state(gate, pos, AM_MAX_JOINTS)) < 0)
        printf("[planner] could not read arm state (%s); assuming all joints at 0\n", strerror(errno));
    fd = open(gate, O_WRONLY);
    if (fd == -1) {
        printf("[planner] open %s: %s\n", gate, strerror(errno));
        return 1;
    }
    for (i = 0; i < sizeof script / sizeof script[0]; i++) {
        am_move_req_t r;
        int j = script[i].joint, target = pos[j] + script[i].delta, e;
        am_req_init(&r, AM_OP_MOVE, i + 1, j, target);
        e = am_write_req(fd, &r);
        if (e == 0) {
            pos[j] = target;
            ok++;
            printf("[planner] MOVE j%d -> %+d: ALLOWED by gate\n", j, target);
        } else {
            printf("[planner] MOVE j%d -> %+d: refused (%s - %s)\n", j, target, am_errno_name(e), strerror(e));
        }
        am_sleep_ms(interval_ms);
    }
    close(fd);
    printf("[planner] plan done: %d/%u moves applied\n", ok, (unsigned)(sizeof script / sizeof script[0]));
    while (linger)
        pause();
    return ok == (int)(sizeof script / sizeof script[0]) ? 0 : 1;
}
