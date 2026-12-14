/* Client-side helpers for agents and the selftest (portable POSIX).
 * Copyright 2026 Jayanth Kumar. Licensed under the Apache License, Version 2.0. */
#ifndef AM_CLIENT_H
#define AM_CLIENT_H

#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "am_proto.h"

/* Parse the gate's state text: "... joints=<n> pos=<p0> <p1> ...\n".
 * Returns the joint count (>0) or -1. */
static inline int am_parse_state(const char *text, int *pos, int max)
{
    const char *p = strstr(text, "pos=");
    int n = 0;
    if (p == NULL)
        return -1;
    p += 4;
    while (n < max) {
        char *end;
        long v = strtol(p, &end, 10);
        if (end == p)
            break;
        pos[n++] = (int)v;
        p = end;
    }
    return n > 0 ? n : -1;
}

/* Read the gate's current joint state (anyone may read /dev/arm). */
static inline int am_read_state(const char *gate_path, int *pos, int max)
{
    char buf[512];
    ssize_t n;
    int fd = open(gate_path, O_RDONLY);
    if (fd == -1)
        return -1;
    n = read(fd, buf, sizeof buf - 1);
    close(fd);
    if (n <= 0)
        return -1;
    buf[n] = '\0';
    return am_parse_state(buf, pos, max);
}

/* write() one request; returns 0 (ALLOW) or the errno the gate replied with. */
static inline int am_write_req(int fd, const am_move_req_t *r)
{
    ssize_t n = write(fd, r, sizeof *r);
    if (n == (ssize_t)sizeof *r)
        return 0;
    return n == -1 ? errno : EIO;
}

static inline void am_sleep_ms(long ms)
{
    struct timespec ts;
    ts.tv_sec = ms / 1000;
    ts.tv_nsec = (ms % 1000) * 1000000L;
    while (nanosleep(&ts, &ts) == -1 && errno == EINTR)
        ;
}

static inline const char *am_errno_name(int e)
{
    switch (e) {
    case 0:      return "OK";
    case EACCES: return "EACCES";
    case EPERM:  return "EPERM";
    case ERANGE: return "ERANGE";
    case EINVAL: return "EINVAL";
    case EIO:    return "EIO";
    case ENOENT: return "ENOENT";
    case ENOSYS: return "ENOSYS";
    case ESRCH:  return "ESRCH";
    default:     return "E?";
    }
}

#endif
