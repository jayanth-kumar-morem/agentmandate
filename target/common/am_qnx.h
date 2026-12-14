/* QNX-specific helpers shared by armsim, armgate and logger.
 * Copyright 2026 Jayanth Kumar. Licensed under the Apache License, Version 2.0.
 *
 * Credential source: the kernel. For every received message the server has a
 * server connection id (scoid, from struct _msg_info / resmgr_context_t.info).
 * ConnectClientInfo(scoid, ...) asks the kernel for the credentials of the
 * process that owns that connection. The client never supplies its uid in the
 * message body, so it cannot lie about it.
 *
 * UNVERIFIED (check against the QNX 8.0 SDP headers in T1):
 *   - ConnectClientInfo(int scoid, struct _client_info *info, int ngroups) is
 *     still the right call in 8.0 (vs. ConnectClientInfoExt(scoid, &info_pp, flags)
 *     + ClientInfoExtFree(), or iofunc_client_info_ext() in a resmgr). Build with
 *     -DAM_USE_CLIENT_INFO_EXT to switch to the Ext variant.
 *   - field names info.pid and info.cred.{ruid,euid,egid} in <sys/neutrino.h>.
 *   - whether ConnectClientInfo needs a procmgr ability once armgate has dropped
 *     root (setuid to the gate uid). If it fails we DENY (fail closed) and log
 *     reason=no-client-info; armgate -k (keep root) is the fallback for T1/B3.
 */
#ifndef AM_QNX_H
#define AM_QNX_H

#include <errno.h>
#include <grp.h>
#include <stdlib.h>
#include <unistd.h>
#include <sys/neutrino.h>
#include <sys/types.h>

typedef struct am_creds {
    pid_t pid;
    uid_t ruid;
    uid_t euid;
    gid_t egid;
} am_creds_t;

/* Returns 0 on success, -1 with errno set on failure. */
static inline int am_client_creds(int scoid, am_creds_t *c)
{
#ifdef AM_USE_CLIENT_INFO_EXT
    struct _client_info *info = NULL;
    if (ConnectClientInfoExt(scoid, &info, 0) == -1)   /* UNVERIFIED signature */
        return -1;
    c->pid = info->pid;
    c->ruid = info->cred.ruid;
    c->euid = info->cred.euid;
    c->egid = info->cred.egid;
    ClientInfoExtFree(&info);                          /* UNVERIFIED signature */
    return 0;
#else
    struct _client_info info;
    if (ConnectClientInfo(scoid, &info, 0) == -1)      /* UNVERIFIED in 8.0, see above */
        return -1;
    c->pid = info.pid;
    c->ruid = info.cred.ruid;
    c->euid = info.cred.euid;
    c->egid = info.cred.egid;
    return 0;
#endif
}

/* Drop a root process to uid:gid. Supplementary groups are reduced to {gid}
 * first; if setgroups() fails we report it through *groups_ok = 0 but carry on
 * (our devices use owner/other permission bits only). setgid/setuid failure or
 * any id still differing afterwards returns -1 (caller must fail closed).
 * UNVERIFIED: setgroups() availability/header in QNX 8.0 (<unistd.h> or <grp.h>). */
static inline int am_drop_to(uid_t uid, gid_t gid, int *groups_ok)
{
    gid_t only = gid;
    *groups_ok = (setgroups(1, &only) == 0);
    if (setgid(gid) == -1 || setuid(uid) == -1)
        return -1;
    if (getuid() != uid || geteuid() != uid || getgid() != gid || getegid() != gid) {
        errno = EPERM;
        return -1;
    }
    return 0;
}

/* Parse "uid:gid" (as written by mandate compile). Returns 0 on success. */
static inline int am_parse_uidgid(const char *s, uid_t *uid, gid_t *gid)
{
    char *end;
    long u, g;
    errno = 0;
    u = strtol(s, &end, 10);
    if (errno != 0 || end == s || *end != ':' || u < 0)
        return -1;
    s = end + 1;
    g = strtol(s, &end, 10);
    if (errno != 0 || end == s || *end != '\0' || g < 0)
        return -1;
    *uid = (uid_t)u;
    *gid = (gid_t)g;
    return 0;
}

/* Parse an octal mode like "0600" (only permission bits accepted). */
static inline int am_parse_mode(const char *s, unsigned *mode)
{
    char *end;
    long m;
    errno = 0;
    m = strtol(s, &end, 8);
    if (errno != 0 || end == s || *end != '\0' || m < 0 || m > 0777)
        return -1;
    *mode = (unsigned)m;
    return 0;
}

#endif
