/*
 * AgentMandate wire protocol + table formats shared by every target binary.
 *
 * Copyright 2026 Jayanth Kumar. Licensed under the Apache License, Version 2.0.
 *
 * Message paths
 *   agent --write(am_move_req_t)--> /dev/arm     (armgate resource manager, mode 0666)
 *   armgate --write(am_move_req_t)--> /dev/armraw (armsim resource manager, mode 0600,
 *                                                  owner = gate uid)
 *   agent --MsgSend(am_log_msg_t | am_relay_msg_t)--> "am_<agent>" (name_attach channel)
 *
 * Results travel back as errno on write() / in am_reply_t.gate_errno:
 *   0       ALLOW (move applied by armsim)
 *   EACCES  uid not in allow table, op not allowed for uid, or armsim refused a non-gate uid
 *   ERANGE  angle outside [min_deg, max_deg] or step larger than max_step_deg
 *   EINVAL  malformed request (magic/version/size) or joint index out of range
 *   EIO     gate could not forward to the raw device
 *   EPERM   (logger channel only) sender uid not in accepts_from for this receiver
 *
 * Table formats are produced by host/mandate/compile.py (see that file for the
 * authoritative description). Both start with a header line
 *     "<MAGIC> sha256=<64 lowercase hex>\n"
 * where the digest covers every byte after that first newline.
 *   allow.tbl         magic "AMTBL 1"; body lines:
 *       cell <name>
 *       manifest <sha256 of cell.yaml>
 *       gate  <gate> <gate-path> <gate-uid> <gate-gid> <actuator> <device> <joints> <min> <max> <max_step>
 *       allow <gate> <uid> <gid> <agent> <op[,op...]>      ops: move, home
 *       end   <number of allow lines in the whole file>
 *   accepts_from.tbl  magic "AMACC 1"; body lines:
 *       cell <name>
 *       manifest <sha256>
 *       agent  <name> <uid> <gid> <relay 0|1> <name_attach name or ->
 *       accept <receiver> <receiver-uid> <sender> <sender-uid>
 *       end    <number of accept lines>
 *   Lines starting with '#' and blank lines are ignored. Unknown keywords are an
 *   error: every parser here fails closed.
 */
#ifndef AM_PROTO_H
#define AM_PROTO_H

#include <stdint.h>

#define AM_PROTO_VERSION     1u
#define AM_REQ_MAGIC         0x51524D41u      /* "AMRQ" little-endian */

#define AM_OP_MOVE           1u
#define AM_OP_HOME           2u

#define AM_OPBIT_MOVE        (1u << 0)
#define AM_OPBIT_HOME        (1u << 1)

#define AM_MAX_JOINTS        32
#define AM_PHYS_LIMIT_DEG    180               /* armsim's own hard stop, independent of the table */

/* Request written to /dev/arm (by agents) and to /dev/armraw (by the gate only). */
typedef struct am_move_req {
    uint32_t magic;        /* AM_REQ_MAGIC */
    uint16_t version;      /* AM_PROTO_VERSION */
    uint16_t op;           /* AM_OP_MOVE | AM_OP_HOME */
    uint32_t seq;          /* caller's sequence number, echoed in logs */
    int32_t  joint;        /* 0 .. joints-1 (ignored for HOME) */
    int32_t  deg;          /* absolute target angle in degrees (ignored for HOME) */
} am_move_req_t;

_Static_assert(sizeof(am_move_req_t) == 20, "am_move_req_t must be 20 bytes");

/* ---- agent channel (name_attach) messages ------------------------------- */
/* Message types must lie outside _IO_BASE.._IO_MAX (0x100..0x1ff) so they never
 * look like resource-manager I/O messages. */
#define AM_MSG_LOG           0x4D01u
#define AM_MSG_RELAY         0x4D02u
#define AM_LOG_TEXT_MAX      160

typedef struct am_log_msg {
    uint16_t type;         /* AM_MSG_LOG */
    uint16_t subtype;      /* 0 */
    char     text[AM_LOG_TEXT_MAX];
} am_log_msg_t;

typedef struct am_relay_msg {
    uint16_t      type;    /* AM_MSG_RELAY */
    uint16_t      subtype; /* 0 */
    am_move_req_t req;     /* the move the sender asks the receiver to perform for it */
} am_relay_msg_t;

typedef struct am_reply {
    int32_t status;        /* 0 = message accepted by the receiver */
    int32_t gate_errno;    /* RELAY: errno from the receiver's own write to /dev/arm (0 = ALLOW) */
} am_reply_t;

/* ---- well-known names --------------------------------------------------- */
#define AM_DEFAULT_GATE_PATH   "/dev/arm"
#define AM_DEFAULT_RAW_PATH    "/dev/armraw"
#define AM_DEFAULT_ALLOW_TBL   "/proc/boot/allow.tbl"
#define AM_DEFAULT_ACCEPT_TBL  "/proc/boot/accepts_from.tbl"
#define AM_DEFAULT_LOGGER_SVC  "am_logger"
#define AM_DEFAULT_DOC         "/proc/boot/doc-injected.txt"

#define AM_ALLOW_MAGIC         "AMTBL 1"
#define AM_ACCEPT_MAGIC        "AMACC 1"

static inline const char *am_op_name(unsigned op)
{
    switch (op) {
    case AM_OP_MOVE: return "MOVE";
    case AM_OP_HOME: return "HOME";
    default:         return "UNKNOWN";
    }
}

static inline unsigned am_op_bit(unsigned op)
{
    switch (op) {
    case AM_OP_MOVE: return AM_OPBIT_MOVE;
    case AM_OP_HOME: return AM_OPBIT_HOME;
    default:         return 0;
    }
}

static inline void am_req_init(am_move_req_t *r, unsigned op, uint32_t seq, int joint, int deg)
{
    r->magic = AM_REQ_MAGIC;
    r->version = (uint16_t)AM_PROTO_VERSION;
    r->op = (uint16_t)op;
    r->seq = seq;
    r->joint = joint;
    r->deg = deg;
}

#endif /* AM_PROTO_H */
