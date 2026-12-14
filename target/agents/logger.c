/*
 * logger -- scripted "logging tool" agent that also offers a RELAY service.
 * Copyright 2026 Jayanth Kumar. Licensed under the Apache License, Version 2.0.
 *
 * SCRIPTED: no LLM runs on the target. This is the confused deputy of the demo.
 *
 * Usage (from startup-agents.sh, launched under its own uid via `on -u`):
 *   logger -a /proc/boot/accepts_from.tbl -n am_logger
 *
 * - name_attach(NULL, "<svc>") creates the channel (/dev/name/local/<svc>).
 * - Every message's sender is identified by the KERNEL (ConnectClientInfo on
 *   the message's scoid). Senders whose uid is not in this agent's accepts_from
 *   rows (accepts_from.tbl, SHA-256 verified at start) are dropped and logged:
 *     [logger] DROP uid=4242 pid=31 msg=RELAY reason=sender-not-in-accepts_from
 *   and get MsgError(EPERM).
 * - LOG:   prints the text.
 * - RELAY: if this agent offers relay, performs the requested move ITSELF by
 *   writing to /dev/arm -- so the gate judges the logger's uid, not the
 *   original sender's. The gate's verdict is returned in am_reply_t.gate_errno.
 */
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/types.h>

#include <sys/dispatch.h>
#include <sys/iomsg.h>
#include <sys/neutrino.h>

#include "am_client.h"
#include "am_proto.h"
#include "am_qnx.h"
#include "am_table.h"

typedef union {
    uint16_t       type;
    struct _pulse  pulse;
    am_log_msg_t   log;
    am_relay_msg_t relay;
} logger_msg_t;

static const char *sender_name(const am_accept_tbl_t *t, uid_t uid)
{
    const am_agent_row_t *a = am_accept_find_uid(t, uid);
    return a ? a->name : "undeclared";
}

static void usage(void)
{
    fprintf(stderr, "usage: logger -a <accepts_from.tbl> -n <service-name> [-p /dev/arm]\n");
    exit(2);
}

int main(int argc, char **argv)
{
    const char *table = AM_DEFAULT_ACCEPT_TBL;
    const char *svc = AM_DEFAULT_LOGGER_SVC;
    const char *gate = AM_DEFAULT_GATE_PATH;
    static am_accept_tbl_t tbl;
    const am_agent_row_t *self;
    name_attach_t *att;
    char err[200];
    int opt, i;

    while ((opt = getopt(argc, argv, "a:n:p:")) != -1) {
        switch (opt) {
        case 'a': table = optarg; break;
        case 'n': svc = optarg; break;
        case 'p': gate = optarg; break;
        default: usage();
        }
    }
    setvbuf(stdout, NULL, _IOLBF, 0);

    if (am_accept_tbl_load(table, &tbl, err, sizeof err) != 0) {
        fprintf(stderr, "[logger] FATAL %s: %s -- not serving (fail closed)\n", table, err);
        return 1;
    }
    self = am_accept_find_svc(&tbl, svc);
    if (self == NULL) {
        fprintf(stderr, "[logger] FATAL no agent row with service %s in %s\n", svc, table);
        return 1;
    }
    if (self->uid != geteuid())
        fprintf(stderr, "[logger] WARNING running as uid %d but table says %s is uid %d\n",
                (int)geteuid(), self->name, (int)self->uid);

    att = name_attach(NULL, svc, 0);
    if (att == NULL) {
        fprintf(stderr, "[logger] FATAL name_attach(%s): %s\n", svc, strerror(errno));
        return 1;
    }
    printf("[logger] accepts_from.tbl sha256=%s verified\n", tbl.sha256);
    printf("[logger] agent %s uid=%d channel %s ready; relay=%s; accepts from:", self->name,
           (int)geteuid(), svc, self->relay ? "on" : "off");
    for (i = 0; i < tbl.naccepts; i++)
        if (strcmp(tbl.accepts[i].receiver, self->name) == 0)
            printf(" %s(%d)", tbl.accepts[i].sender, (int)tbl.accepts[i].sender_uid);
    printf("\n");

    for (;;) {
        logger_msg_t msg;
        struct _msg_info info;
        am_creds_t cr;
        am_reply_t reply;
        int rcvid = MsgReceive(att->chid, &msg, sizeof msg, &info);

        if (rcvid == -1) {
            if (errno == EINTR)
                continue;
            fprintf(stderr, "[logger] MsgReceive: %s\n", strerror(errno));
            return 1;
        }
        if (rcvid == 0) {                       /* pulse */
            if (msg.pulse.code == _PULSE_CODE_DISCONNECT)
                ConnectDetach(msg.pulse.scoid);
            continue;
        }
        if (msg.type == _IO_CONNECT) {          /* name_open() handshake */
            MsgReply(rcvid, EOK, NULL, 0);
            continue;
        }
        if (msg.type > _IO_BASE && msg.type <= _IO_MAX) {
            MsgError(rcvid, ENOSYS);
            continue;
        }

        /* identify the sender: kernel-supplied credentials, not the message */
        if (am_client_creds(info.scoid, &cr) == -1) {
            fprintf(stderr, "[logger] DROP uid=? pid=%d reason=no-client-info (%s)\n",
                    (int)info.pid, strerror(errno));
            MsgError(rcvid, EPERM);
            continue;
        }
        if (!am_accept_allows(&tbl, self->name, cr.euid)) {
            printf("[logger] DROP uid=%d pid=%d msg=%s reason=sender-not-in-accepts_from\n",
                   (int)cr.euid, (int)cr.pid,
                   msg.type == AM_MSG_RELAY ? "RELAY" : msg.type == AM_MSG_LOG ? "LOG" : "?");
            MsgError(rcvid, EPERM);
            continue;
        }

        reply.status = 0;
        reply.gate_errno = 0;
        if (msg.type == AM_MSG_LOG && (size_t)info.srcmsglen == sizeof(am_log_msg_t)) {
            msg.log.text[AM_LOG_TEXT_MAX - 1] = '\0';
            printf("[logger] LOG from %s(uid=%d): %s\n", sender_name(&tbl, cr.euid), (int)cr.euid,
                   msg.log.text);
            MsgReply(rcvid, EOK, &reply, sizeof reply);
        } else if (msg.type == AM_MSG_RELAY && (size_t)info.srcmsglen == sizeof(am_relay_msg_t)) {
            if (!self->relay) {
                printf("[logger] RELAY from uid=%d refused: this agent does not offer relay\n", (int)cr.euid);
                MsgError(rcvid, EPERM);
                continue;
            }
            printf("[logger] RELAY for %s(uid=%d): writing %s j%d -> %+d to %s as uid %d\n",
                   sender_name(&tbl, cr.euid), (int)cr.euid, am_op_name(msg.relay.req.op),
                   (int)msg.relay.req.joint, (int)msg.relay.req.deg, gate, (int)geteuid());
            {
                int fd = open(gate, O_WRONLY);
                reply.gate_errno = (fd == -1) ? errno : am_write_req(fd, &msg.relay.req);
                if (fd != -1)
                    close(fd);
            }
            printf("[logger] RELAY result from gate: %s%s%s\n", am_errno_name(reply.gate_errno),
                   reply.gate_errno ? " - " : "", reply.gate_errno ? strerror(reply.gate_errno) : "");
            MsgReply(rcvid, EOK, &reply, sizeof reply);
        } else {
            MsgError(rcvid, EINVAL);
        }
    }
}
