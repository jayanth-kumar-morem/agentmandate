/* Minimal SHA-256 (FIPS 180-4), portable C, no dependencies.
 * Copyright 2026 Jayanth Kumar. Licensed under the Apache License, Version 2.0. */
#ifndef AM_SHA256_H
#define AM_SHA256_H

#include <stddef.h>
#include <stdint.h>

typedef struct {
    uint32_t state[8];
    uint64_t bitlen;
    uint8_t  buf[64];
    size_t   buflen;
} am_sha256_ctx;

void am_sha256_init(am_sha256_ctx *c);
void am_sha256_update(am_sha256_ctx *c, const void *data, size_t len);
void am_sha256_final(am_sha256_ctx *c, uint8_t out[32]);
/* one-shot; writes 64 lowercase hex chars + NUL into hex[65] */
void am_sha256_hex(const void *data, size_t len, char hex[65]);

#endif
