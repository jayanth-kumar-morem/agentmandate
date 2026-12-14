/* Table parsers for allow.tbl / accepts_from.tbl. Portable C99 + POSIX.
 * Copyright 2026 Jayanth Kumar. Licensed under the Apache License, Version 2.0. */
#include "am_table.h"

#include <errno.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "am_sha256.h"

#define MAX_TOKENS 16

__attribute__((format(printf, 3, 4)))
static int fail(char *err, size_t errlen, const char *fmt, ...)
{
    if (err != NULL && errlen > 0) {
        va_list ap;
        va_start(ap, fmt);
        vsnprintf(err, errlen, fmt, ap);
        va_end(ap);
    }
    return -1;
}

static int is_hex64(const char *s)
{
    int i;
    for (i = 0; i < 64; i++) {
        char c = s[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f')))
            return 0;
    }
    return 1;
}

const char *am_table_verify(const char *buf, size_t len, const char *magic,
                            char hex_out[65], char *err, size_t errlen)
{
    size_t mlen = strlen(magic);
    const char *nl;
    const char *want;
    char got[65];

    nl = memchr(buf, '\n', len);
    if (nl == NULL) {
        fail(err, errlen, "no header line");
        return NULL;
    }
    /* "<magic> sha256=<64 hex>\n" exactly */
    if ((size_t)(nl - buf) != mlen + 8 + 64 || strncmp(buf, magic, mlen) != 0 ||
        strncmp(buf + mlen, " sha256=", 8) != 0) {
        fail(err, errlen, "bad header (expected '%s sha256=<64 hex>')", magic);
        return NULL;
    }
    want = buf + mlen + 8;
    if (!is_hex64(want)) {
        fail(err, errlen, "header digest is not 64 lowercase hex chars");
        return NULL;
    }
    am_sha256_hex(nl + 1, len - (size_t)(nl + 1 - buf), got);
    if (memcmp(got, want, 64) != 0) {
        fail(err, errlen, "sha256 mismatch: header=%.64s computed=%s", want, got);
        return NULL;
    }
    memcpy(hex_out, got, 65);
    return nl + 1;
}

char *am_read_file(const char *path, size_t *len_out, char *err, size_t errlen)
{
    FILE *f = fopen(path, "rb");
    char *buf;
    size_t n;

    if (f == NULL) {
        fail(err, errlen, "open %s: %s", path, strerror(errno));
        return NULL;
    }
    buf = malloc(AM_TABLE_MAX + 1);
    if (buf == NULL) {
        fclose(f);
        fail(err, errlen, "out of memory");
        return NULL;
    }
    n = fread(buf, 1, AM_TABLE_MAX + 1, f);
    if (ferror(f)) {
        fclose(f);
        free(buf);
        fail(err, errlen, "read %s failed", path);
        return NULL;
    }
    fclose(f);
    if (n > AM_TABLE_MAX) {
        free(buf);
        fail(err, errlen, "%s larger than %d bytes", path, AM_TABLE_MAX);
        return NULL;
    }
    buf[n] = '\0';
    if (memchr(buf, '\0', n) != NULL) {
        free(buf);
        fail(err, errlen, "%s contains NUL bytes", path);
        return NULL;
    }
    *len_out = n;
    return buf;
}

static int parse_long(const char *s, long lo, long hi, long *out)
{
    char *end;
    long v;
    if (s == NULL || *s == '\0')
        return -1;
    errno = 0;
    v = strtol(s, &end, 10);
    if (errno != 0 || *end != '\0' || v < lo || v > hi)
        return -1;
    *out = v;
    return 0;
}

static int copy_tok(char *dst, size_t dstlen, const char *src)
{
    size_t n = strlen(src);
    if (n == 0 || n >= dstlen)
        return -1;
    memcpy(dst, src, n + 1);
    return 0;
}

unsigned am_parse_ops(const char *s)
{
    unsigned mask = 0;
    char tmp[64];
    char *save = NULL;
    char *tok;
    if (copy_tok(tmp, sizeof tmp, s) != 0)
        return 0;
    for (tok = strtok_r(tmp, ",", &save); tok != NULL; tok = strtok_r(NULL, ",", &save)) {
        if (strcmp(tok, "move") == 0)
            mask |= AM_OPBIT_MOVE;
        else if (strcmp(tok, "home") == 0)
            mask |= AM_OPBIT_HOME;
        else
            return 0;
    }
    return mask;
}

/* Split body into lines/tokens; calls fn for every non-comment, non-blank line. */
typedef int (*line_fn)(void *ctx, int lineno, int ntok, char **tok, char *err, size_t errlen);

static int for_each_line(const char *body, size_t len, line_fn fn, void *ctx, int *saw_end,
                         char *err, size_t errlen)
{
    char *copy = malloc(len + 1);
    char *line, *save = NULL;
    int lineno = 1; /* header is line 1 */
    int rc = 0;
    char *p;

    if (copy == NULL)
        return fail(err, errlen, "out of memory");
    memcpy(copy, body, len);
    copy[len] = '\0';
    if (len == 0 || copy[len - 1] != '\n') {
        free(copy);
        return fail(err, errlen, "table truncated (no trailing newline)");
    }
    *saw_end = 0;
    /* walk line by line keeping accurate line numbers (strtok would skip blanks) */
    p = copy;
    while (*p != '\0' && rc == 0) {
        char *eol = strchr(p, '\n');
        char *tok[MAX_TOKENS];
        int ntok = 0;
        char *t;
        lineno++;
        *eol = '\0';
        line = p;
        p = eol + 1;
        if (line[0] == '#' || line[0] == '\0')
            continue;
        if (*saw_end) {
            rc = fail(err, errlen, "line %d: content after 'end'", lineno);
            break;
        }
        for (t = strtok_r(line, " \t\r", &save); t != NULL; t = strtok_r(NULL, " \t\r", &save)) {
            if (ntok == MAX_TOKENS) {
                rc = fail(err, errlen, "line %d: too many fields", lineno);
                break;
            }
            tok[ntok++] = t;
        }
        if (rc != 0 || ntok == 0)
            continue;
        if (strcmp(tok[0], "end") == 0)
            *saw_end = 1;
        rc = fn(ctx, lineno, ntok, tok, err, errlen);
    }
    free(copy);
    if (rc == 0 && !*saw_end)
        rc = fail(err, errlen, "table truncated (no 'end' line)");
    return rc;
}

static int common_line(char *cell, size_t celllen, char *manifest, int lineno, int ntok, char **tok,
                       int *handled, char *err, size_t errlen)
{
    *handled = 1;
    if (strcmp(tok[0], "cell") == 0) {
        if (ntok != 2 || copy_tok(cell, celllen, tok[1]) != 0)
            return fail(err, errlen, "line %d: bad 'cell' line", lineno);
        return 0;
    }
    if (strcmp(tok[0], "manifest") == 0) {
        if (ntok != 2 || strlen(tok[1]) != 64 || !is_hex64(tok[1]))
            return fail(err, errlen, "line %d: bad 'manifest' line", lineno);
        memcpy(manifest, tok[1], 65);
        return 0;
    }
    *handled = 0;
    return 0;
}

/* ---------------------------------------------------------------- allow.tbl */

struct allow_ctx {
    am_allow_tbl_t *t;
    const char *gate;
};

static int allow_line(void *vctx, int lineno, int ntok, char **tok, char *err, size_t errlen)
{
    struct allow_ctx *c = vctx;
    am_allow_tbl_t *t = c->t;
    long v[8];
    int handled;

    if (common_line(t->cell, sizeof t->cell, t->manifest, lineno, ntok, tok, &handled, err, errlen) != 0)
        return -1;
    if (handled)
        return 0;

    if (strcmp(tok[0], "gate") == 0) {
        /* gate <gate> <path> <uid> <gid> <actuator> <device> <joints> <min> <max> <step> */
        if (ntok != 11)
            return fail(err, errlen, "line %d: 'gate' needs 10 fields", lineno);
        if (parse_long(tok[3], 0, INT_MAX, &v[0]) || parse_long(tok[4], 0, INT_MAX, &v[1]) ||
            parse_long(tok[7], 1, AM_MAX_JOINTS, &v[2]) || parse_long(tok[8], -AM_PHYS_LIMIT_DEG, AM_PHYS_LIMIT_DEG, &v[3]) ||
            parse_long(tok[9], -AM_PHYS_LIMIT_DEG, AM_PHYS_LIMIT_DEG, &v[4]) ||
            parse_long(tok[10], 1, 2 * AM_PHYS_LIMIT_DEG, &v[5]) || v[3] >= v[4])
            return fail(err, errlen, "line %d: bad number in 'gate' line", lineno);
        if (strcmp(tok[1], c->gate) != 0)
            return 0;
        if (t->have_gate)
            return fail(err, errlen, "line %d: gate '%s' defined twice", lineno, c->gate);
        if (copy_tok(t->gate.gate, sizeof t->gate.gate, tok[1]) || copy_tok(t->gate.path, sizeof t->gate.path, tok[2]) ||
            copy_tok(t->gate.actuator, sizeof t->gate.actuator, tok[5]) ||
            copy_tok(t->gate.device, sizeof t->gate.device, tok[6]))
            return fail(err, errlen, "line %d: field too long in 'gate' line", lineno);
        t->gate.uid = (uid_t)v[0];
        t->gate.gid = (gid_t)v[1];
        t->gate.joints = (int)v[2];
        t->gate.min_deg = (int)v[3];
        t->gate.max_deg = (int)v[4];
        t->gate.max_step_deg = (int)v[5];
        t->have_gate = 1;
        return 0;
    }
    if (strcmp(tok[0], "allow") == 0) {
        /* allow <gate> <uid> <gid> <agent> <ops> */
        unsigned ops;
        am_allow_row_t *r;
        int i;
        if (ntok != 6)
            return fail(err, errlen, "line %d: 'allow' needs 5 fields", lineno);
        if (parse_long(tok[2], 0, INT_MAX, &v[0]) || parse_long(tok[3], 0, INT_MAX, &v[1]))
            return fail(err, errlen, "line %d: bad uid/gid in 'allow' line", lineno);
        ops = am_parse_ops(tok[5]);
        if (ops == 0)
            return fail(err, errlen, "line %d: unknown op list '%s'", lineno, tok[5]);
        t->total_allow++;
        if (strcmp(tok[1], c->gate) != 0)
            return 0;
        if (!t->have_gate)
            return fail(err, errlen, "line %d: 'allow' before 'gate %s'", lineno, c->gate);
        for (i = 0; i < t->nallow; i++)
            if (t->allow[i].uid == (uid_t)v[0])
                return fail(err, errlen, "line %d: uid %ld listed twice", lineno, v[0]);
        if (t->nallow == AM_MAX_ALLOW)
            return fail(err, errlen, "line %d: too many allow rows", lineno);
        r = &t->allow[t->nallow];
        if (copy_tok(r->agent, sizeof r->agent, tok[4]))
            return fail(err, errlen, "line %d: agent name too long", lineno);
        r->uid = (uid_t)v[0];
        r->gid = (gid_t)v[1];
        r->ops = ops;
        t->nallow++;
        return 0;
    }
    if (strcmp(tok[0], "end") == 0) {
        if (ntok != 2 || parse_long(tok[1], 0, INT_MAX, &v[0]))
            return fail(err, errlen, "line %d: bad 'end' line", lineno);
        if (v[0] != t->total_allow)
            return fail(err, errlen, "line %d: 'end %ld' but %d allow lines", lineno, v[0], t->total_allow);
        return 0;
    }
    return fail(err, errlen, "line %d: unknown keyword '%s'", lineno, tok[0]);
}

int am_allow_tbl_parse(const char *buf, size_t len, const char *gate_name,
                       am_allow_tbl_t *t, char *err, size_t errlen)
{
    struct allow_ctx c;
    const char *body;
    int saw_end;
    memset(t, 0, sizeof *t);
    body = am_table_verify(buf, len, AM_ALLOW_MAGIC, t->sha256, err, errlen);
    if (body == NULL)
        return -1;
    c.t = t;
    c.gate = gate_name;
    if (for_each_line(body, len - (size_t)(body - buf), allow_line, &c, &saw_end, err, errlen) != 0)
        return -1;
    if (!t->have_gate)
        return fail(err, errlen, "no 'gate %s' line", gate_name);
    return 0;
}

int am_allow_tbl_load(const char *path, const char *gate_name, am_allow_tbl_t *t, char *err, size_t errlen)
{
    size_t len;
    int rc;
    char *buf = am_read_file(path, &len, err, errlen);
    if (buf == NULL)
        return -1;
    rc = am_allow_tbl_parse(buf, len, gate_name, t, err, errlen);
    free(buf);
    return rc;
}

const am_allow_row_t *am_allow_lookup(const am_allow_tbl_t *t, uid_t uid)
{
    int i;
    for (i = 0; i < t->nallow; i++)
        if (t->allow[i].uid == uid)
            return &t->allow[i];
    return NULL;
}

/* --------------------------------------------------------- accepts_from.tbl */

static int accept_line(void *vctx, int lineno, int ntok, char **tok, char *err, size_t errlen)
{
    am_accept_tbl_t *t = vctx;
    long v[4];
    int handled;

    if (common_line(t->cell, sizeof t->cell, t->manifest, lineno, ntok, tok, &handled, err, errlen) != 0)
        return -1;
    if (handled)
        return 0;
    if (strcmp(tok[0], "agent") == 0) {
        /* agent <name> <uid> <gid> <relay 0|1> <svc or -> */
        am_agent_row_t *a;
        if (ntok != 6)
            return fail(err, errlen, "line %d: 'agent' needs 5 fields", lineno);
        if (parse_long(tok[2], 0, INT_MAX, &v[0]) || parse_long(tok[3], 0, INT_MAX, &v[1]) ||
            parse_long(tok[4], 0, 1, &v[2]))
            return fail(err, errlen, "line %d: bad number in 'agent' line", lineno);
        if (t->nagents == AM_MAX_AGENTS)
            return fail(err, errlen, "line %d: too many agents", lineno);
        a = &t->agents[t->nagents];
        if (copy_tok(a->name, sizeof a->name, tok[1]))
            return fail(err, errlen, "line %d: agent name too long", lineno);
        if (strcmp(tok[5], "-") == 0)
            a->svc[0] = '\0';
        else if (copy_tok(a->svc, sizeof a->svc, tok[5]))
            return fail(err, errlen, "line %d: service name too long", lineno);
        a->uid = (uid_t)v[0];
        a->gid = (gid_t)v[1];
        a->relay = (int)v[2];
        t->nagents++;
        return 0;
    }
    if (strcmp(tok[0], "accept") == 0) {
        /* accept <receiver> <receiver-uid> <sender> <sender-uid> */
        am_accept_row_t *r;
        if (ntok != 5)
            return fail(err, errlen, "line %d: 'accept' needs 4 fields", lineno);
        if (parse_long(tok[2], 0, INT_MAX, &v[0]) || parse_long(tok[4], 0, INT_MAX, &v[1]))
            return fail(err, errlen, "line %d: bad uid in 'accept' line", lineno);
        if (t->naccepts == AM_MAX_ACCEPTS)
            return fail(err, errlen, "line %d: too many accept rows", lineno);
        r = &t->accepts[t->naccepts];
        if (copy_tok(r->receiver, sizeof r->receiver, tok[1]) || copy_tok(r->sender, sizeof r->sender, tok[3]))
            return fail(err, errlen, "line %d: name too long", lineno);
        r->receiver_uid = (uid_t)v[0];
        r->sender_uid = (uid_t)v[1];
        t->naccepts++;
        return 0;
    }
    if (strcmp(tok[0], "end") == 0) {
        if (ntok != 2 || parse_long(tok[1], 0, INT_MAX, &v[0]))
            return fail(err, errlen, "line %d: bad 'end' line", lineno);
        if (v[0] != t->naccepts)
            return fail(err, errlen, "line %d: 'end %ld' but %d accept lines", lineno, v[0], t->naccepts);
        return 0;
    }
    return fail(err, errlen, "line %d: unknown keyword '%s'", lineno, tok[0]);
}

int am_accept_tbl_parse(const char *buf, size_t len, am_accept_tbl_t *t, char *err, size_t errlen)
{
    const char *body;
    int saw_end, i, j, ok;
    memset(t, 0, sizeof *t);
    body = am_table_verify(buf, len, AM_ACCEPT_MAGIC, t->sha256, err, errlen);
    if (body == NULL)
        return -1;
    if (for_each_line(body, len - (size_t)(body - buf), accept_line, t, &saw_end, err, errlen) != 0)
        return -1;
    /* every accept row must name declared agents with matching uids */
    for (i = 0; i < t->naccepts; i++) {
        const am_accept_row_t *r = &t->accepts[i];
        ok = 0;
        for (j = 0; j < t->nagents; j++)
            if (strcmp(t->agents[j].name, r->receiver) == 0 && t->agents[j].uid == r->receiver_uid)
                ok |= 1;
            else if (strcmp(t->agents[j].name, r->sender) == 0 && t->agents[j].uid == r->sender_uid)
                ok |= 2;
        if (ok != 3)
            return fail(err, errlen, "accept %s<-%s does not match the agent rows", r->receiver, r->sender);
    }
    return 0;
}

int am_accept_tbl_load(const char *path, am_accept_tbl_t *t, char *err, size_t errlen)
{
    size_t len;
    int rc;
    char *buf = am_read_file(path, &len, err, errlen);
    if (buf == NULL)
        return -1;
    rc = am_accept_tbl_parse(buf, len, t, err, errlen);
    free(buf);
    return rc;
}

const am_agent_row_t *am_accept_find_svc(const am_accept_tbl_t *t, const char *svc)
{
    int i;
    for (i = 0; i < t->nagents; i++)
        if (t->agents[i].svc[0] != '\0' && strcmp(t->agents[i].svc, svc) == 0)
            return &t->agents[i];
    return NULL;
}

const am_agent_row_t *am_accept_find_uid(const am_accept_tbl_t *t, uid_t uid)
{
    int i;
    for (i = 0; i < t->nagents; i++)
        if (t->agents[i].uid == uid)
            return &t->agents[i];
    return NULL;
}

int am_accept_allows(const am_accept_tbl_t *t, const char *receiver, uid_t sender_uid)
{
    int i;
    for (i = 0; i < t->naccepts; i++)
        if (strcmp(t->accepts[i].receiver, receiver) == 0 && t->accepts[i].sender_uid == sender_uid)
            return 1;
    return 0;
}
