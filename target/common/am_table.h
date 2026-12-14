/* Parsers for generated/allow.tbl and generated/accepts_from.tbl (portable C).
 * Copyright 2026 Jayanth Kumar. Licensed under the Apache License, Version 2.0.
 *
 * Both loaders verify the SHA-256 in the header line before parsing and fail
 * closed: any unknown keyword, bad number, missing "end" line or count mismatch
 * is an error and the caller must not start serving.
 */
#ifndef AM_TABLE_H
#define AM_TABLE_H

#include <stddef.h>
#include <sys/types.h>

#include "am_proto.h"

#define AM_NAME_MAX      32
#define AM_PATH_MAX      64
#define AM_MAX_ALLOW     64
#define AM_MAX_AGENTS    64
#define AM_MAX_ACCEPTS   256
#define AM_TABLE_MAX     65536

typedef struct {
    char  gate[AM_NAME_MAX];
    char  path[AM_PATH_MAX];
    uid_t uid;
    gid_t gid;
    char  actuator[AM_NAME_MAX];
    char  device[AM_PATH_MAX];
    int   joints;
    int   min_deg;
    int   max_deg;
    int   max_step_deg;
} am_gate_row_t;

typedef struct {
    uid_t    uid;
    gid_t    gid;
    char     agent[AM_NAME_MAX];
    unsigned ops;             /* AM_OPBIT_* */
} am_allow_row_t;

typedef struct {
    char           sha256[65];        /* verified digest of the body */
    char           cell[AM_NAME_MAX * 2];
    char           manifest[65];
    int            have_gate;
    am_gate_row_t  gate;              /* the row for the requested gate */
    int            nallow;            /* rows for the requested gate */
    am_allow_row_t allow[AM_MAX_ALLOW];
    int            total_allow;       /* allow lines for all gates (checked against "end") */
} am_allow_tbl_t;

typedef struct {
    char  name[AM_NAME_MAX];
    uid_t uid;
    gid_t gid;
    int   relay;
    char  svc[AM_NAME_MAX + 8];       /* name_attach name, "" if "-" */
} am_agent_row_t;

typedef struct {
    char  receiver[AM_NAME_MAX];
    uid_t receiver_uid;
    char  sender[AM_NAME_MAX];
    uid_t sender_uid;
} am_accept_row_t;

typedef struct {
    char            sha256[65];
    char            cell[AM_NAME_MAX * 2];
    char            manifest[65];
    int             nagents;
    am_agent_row_t  agents[AM_MAX_AGENTS];
    int             naccepts;
    am_accept_row_t accepts[AM_MAX_ACCEPTS];
} am_accept_tbl_t;

/* Verify "<magic> sha256=<hex>\n<body>" in buf[0..len). On success returns a
 * pointer to the body and copies the digest into hex_out[65]. */
const char *am_table_verify(const char *buf, size_t len, const char *magic,
                            char hex_out[65], char *err, size_t errlen);

/* Read a whole file (<= AM_TABLE_MAX bytes) into a NUL-terminated malloc'd buffer. */
char *am_read_file(const char *path, size_t *len_out, char *err, size_t errlen);

/* Parse from memory / from a file. gate_name selects which gate's rows are kept. */
int am_allow_tbl_parse(const char *buf, size_t len, const char *gate_name,
                       am_allow_tbl_t *t, char *err, size_t errlen);
int am_allow_tbl_load(const char *path, const char *gate_name,
                      am_allow_tbl_t *t, char *err, size_t errlen);
const am_allow_row_t *am_allow_lookup(const am_allow_tbl_t *t, uid_t uid);

int am_accept_tbl_parse(const char *buf, size_t len, am_accept_tbl_t *t, char *err, size_t errlen);
int am_accept_tbl_load(const char *path, am_accept_tbl_t *t, char *err, size_t errlen);
const am_agent_row_t *am_accept_find_svc(const am_accept_tbl_t *t, const char *svc);
const am_agent_row_t *am_accept_find_uid(const am_accept_tbl_t *t, uid_t uid);
/* 1 if `receiver` declares sender_uid in accepts_from, else 0 */
int am_accept_allows(const am_accept_tbl_t *t, const char *receiver, uid_t sender_uid);

/* "move,home" -> AM_OPBIT_* mask; returns 0 on any unknown op */
unsigned am_parse_ops(const char *s);

#endif
