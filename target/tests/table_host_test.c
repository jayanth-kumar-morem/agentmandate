/*
 * Host-side test (macOS/Linux cc) of the PORTABLE target code: am_sha256.c and
 * am_table.c, run against tables produced by `mandate compile`. Not shipped.
 * Copyright 2026 Jayanth Kumar. Licensed under the Apache License, Version 2.0.
 *
 * usage: table_host_test <allow.tbl> <accepts_from.tbl> <allow.sha256>
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "am_client.h"
#include "am_sha256.h"
#include "am_table.h"

static int npass, nfail;

#define CHECK(cond, ...)                                  \
    do {                                                  \
        if (cond) {                                       \
            npass++;                                      \
        } else {                                          \
            nfail++;                                      \
            printf("FAIL %s:%d: ", __FILE__, __LINE__);   \
            printf(__VA_ARGS__);                          \
            printf("\n");                                 \
        }                                                 \
    } while (0)

/* Rewrite the header so the digest matches a (deliberately edited) body. */
static char *reseal(const char *magic, const char *body)
{
    char hex[65];
    size_t n = strlen(magic) + 8 + 64 + 1 + strlen(body) + 1;
    char *out = malloc(n);
    am_sha256_hex(body, strlen(body), hex);
    snprintf(out, n, "%s sha256=%s\n%s", magic, hex, body);
    return out;
}

static char *replace_once(const char *s, const char *from, const char *to)
{
    const char *p = strstr(s, from);
    size_t n;
    char *out;
    if (p == NULL)
        return NULL;
    n = strlen(s) - strlen(from) + strlen(to) + 1;
    out = malloc(n);
    memcpy(out, s, (size_t)(p - s));
    strcpy(out + (p - s), to);
    strcat(out, p + strlen(from));
    return out;
}

int main(int argc, char **argv)
{
    char hex[65], err[200], want[80];
    size_t alen, clen, slen;
    char *allow, *acc, *shafile, *body, *t1;
    am_allow_tbl_t at;
    am_accept_tbl_t ct;
    const am_allow_row_t *row;
    const am_agent_row_t *ag;
    int pos[AM_MAX_JOINTS];

    if (argc != 4) {
        fprintf(stderr, "usage: %s allow.tbl accepts_from.tbl allow.sha256\n", argv[0]);
        return 2;
    }

    /* SHA-256 test vectors (FIPS 180-4 examples) */
    am_sha256_hex("", 0, hex);
    CHECK(strcmp(hex, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855") == 0, "sha256('')=%s", hex);
    am_sha256_hex("abc", 3, hex);
    CHECK(strcmp(hex, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad") == 0, "sha256(abc)=%s", hex);
    am_sha256_hex("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq", 56, hex);
    CHECK(strcmp(hex, "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1") == 0, "sha256(448bit)=%s", hex);
    {
        static char million[1000000];
        memset(million, 'a', sizeof million);
        am_sha256_hex(million, sizeof million, hex);
        CHECK(strcmp(hex, "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0") == 0,
              "sha256(1M a)=%s", hex);
    }

    allow = am_read_file(argv[1], &alen, err, sizeof err);
    acc = am_read_file(argv[2], &clen, err, sizeof err);
    shafile = am_read_file(argv[3], &slen, err, sizeof err);
    if (allow == NULL || acc == NULL || shafile == NULL) {
        printf("FAIL cannot read inputs: %s\n", err);
        return 1;
    }

    /* the real allow.tbl */
    CHECK(am_allow_tbl_parse(allow, alen, "armgate", &at, err, sizeof err) == 0, "allow.tbl parse: %s", err);
    snprintf(want, sizeof want, "%s\n", at.sha256);
    CHECK(strcmp(want, shafile) == 0, "digest %s != allow.sha256 %s", at.sha256, shafile);
    CHECK(strcmp(at.gate.path, "/dev/arm") == 0 && strcmp(at.gate.device, "/dev/armraw") == 0, "gate paths");
    CHECK(at.gate.uid == 1500 && at.gate.joints == 6 && at.gate.min_deg == -170 && at.gate.max_deg == 170 &&
          at.gate.max_step_deg == 15, "gate bounds");
    row = am_allow_lookup(&at, 2001);
    CHECK(row != NULL && row->ops == AM_OPBIT_MOVE && strcmp(row->agent, "planner") == 0, "planner row");
    CHECK(am_allow_lookup(&at, 2002) == NULL && am_allow_lookup(&at, 2003) == NULL && am_allow_lookup(&at, 0) == NULL,
          "only planner allowed");
    CHECK(am_allow_tbl_parse(allow, alen, "othergate", &at, err, sizeof err) != 0, "unknown gate must fail");

    /* tampering: one byte changed in the body, header left alone -> digest mismatch */
    t1 = replace_once(allow, "allow armgate 2001", "allow armgate 2002");
    CHECK(t1 != NULL && am_allow_tbl_parse(t1, strlen(t1), "armgate", &at, err, sizeof err) != 0 &&
          strstr(err, "sha256 mismatch") != NULL, "tamper not detected: %s", err);
    free(t1);

    /* well-sealed but malformed bodies must still fail closed */
    body = strchr(allow, '\n') + 1;
    {
        const char *edits[][2] = {
            { "end 1\n", "" },                                       /* truncated */
            { "end 1\n", "end 2\n" },                                /* count mismatch */
            { "cell ", "bogus x\ncell " },                           /* unknown keyword */
            { "planner move", "planner fly" },                       /* unknown op */
            { "/dev/armraw 6 -170", "/dev/armraw 6 170" },           /* min >= max */
            { "allow armgate 2001 2001 planner move\n",
              "allow armgate 2001 2001 planner move\nallow armgate 2001 2001 planner move\n" }, /* dup uid */
        };
        unsigned i;
        for (i = 0; i < sizeof edits / sizeof edits[0]; i++) {
            char *b = replace_once(body, edits[i][0], edits[i][1]);
            char *sealed = b ? reseal(AM_ALLOW_MAGIC, b) : NULL;
            CHECK(sealed != NULL && am_allow_tbl_parse(sealed, strlen(sealed), "armgate", &at, err, sizeof err) != 0,
                  "malformed body #%u accepted", i);
            free(b);
            free(sealed);
        }
    }
    CHECK(am_allow_tbl_parse(allow, alen - 1, "armgate", &at, err, sizeof err) != 0, "truncated file accepted");

    /* accepts_from.tbl */
    CHECK(am_accept_tbl_parse(acc, clen, &ct, err, sizeof err) == 0, "accepts parse: %s", err);
    ag = am_accept_find_svc(&ct, "am_logger");
    CHECK(ag != NULL && strcmp(ag->name, "logger") == 0 && ag->uid == 2003 && ag->relay == 1, "logger row");
    CHECK(am_accept_allows(&ct, "logger", 2002) && am_accept_allows(&ct, "logger", 2001), "logger accepts 2001/2002");
    CHECK(!am_accept_allows(&ct, "logger", 4242) && !am_accept_allows(&ct, "logger", 2003), "logger rejects others");
    CHECK(!am_accept_allows(&ct, "planner", 2002), "planner accepts nobody");
    t1 = replace_once(acc, "accept logger 2003 tooluser 2002", "accept logger 2003 tooluser 4242");
    CHECK(t1 != NULL && am_accept_tbl_parse(t1, strlen(t1), &ct, err, sizeof err) != 0, "accepts tamper accepted");
    free(t1);
    {
        char *b = replace_once(strchr(acc, '\n') + 1, "tooluser 2002\n", "tooluser 4242\n");
        char *sealed = b ? reseal(AM_ACCEPT_MAGIC, b) : NULL;
        CHECK(sealed != NULL && am_accept_tbl_parse(sealed, strlen(sealed), &ct, err, sizeof err) != 0,
              "accept row with uid not matching agent row accepted");
        free(b);
        free(sealed);
    }
    CHECK(am_parse_ops("move,home") == (AM_OPBIT_MOVE | AM_OPBIT_HOME) && am_parse_ops("move,") != 0 &&
          am_parse_ops("jump") == 0, "ops parser");

    /* gate state line parser used by agents/selftest */
    CHECK(am_parse_state("gate=armgate actuator=arm joints=6 allow=1 deny=2 pos=10 -12 15 0 0 0\n", pos,
                         AM_MAX_JOINTS) == 6 && pos[0] == 10 && pos[1] == -12 && pos[2] == 15, "state parser");

    printf("TABLE-HOST-TEST %s %d/%d\n", nfail ? "FAIL" : "PASS", npass, npass + nfail);
    free(allow);
    free(acc);
    free(shafile);
    return nfail ? 1 : 0;
}
