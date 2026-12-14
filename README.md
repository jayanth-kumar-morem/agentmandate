# AgentMandate

One capability manifest for a multi-agent robot cell: checked on the host for hidden
agent -> actuator paths before the image is built, then compiled into what QNX 8.0
enforces at run time (per-agent uids, a `/dev/arm` gatekeeper resource manager, a
relay channel that only accepts declared senders).

Work in progress — full README (architecture, exact build + run steps, honesty
section) lands in step B5. Licence: Apache-2.0 (see LICENSE).
