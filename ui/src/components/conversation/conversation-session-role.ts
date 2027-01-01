/** The sidecar on a conversation's context entry that marks a process as THE conversation's session — one
 *  launched from it, or one that wrote into it (`flow conversation send/new`). Mirrors Python `SESSION_ROLE`.
 *  A session shared as a message attachment is linked onto the conversation too, without it. */
export const SESSION_ROLE = { role: 'session' } as const;

/** The sidecar that marks a linked process as a message's plan-implementation session (Implement Plan), with
 *  the message it implements. Mirrors Python `PLAN_ROLE`. */
export const PLAN_ROLE = { role: 'plan' } as const;

/** The sidecar on a session's `flow_message-` entry for a message the session SENT (`flow conversation send`)
 *  rather than was started on: the `--on-reply` wait reads it, no chip shows for it. Mirrors Python `SENT_ROLE`. */
export const SENT_ROLE = { role: 'sent' } as const;

/** The sidecar on a session's `flow_message-` entry for the message it was asked to automate ("Automate messages
 *  like this"): it has its own chip, and never takes the place of the worker started on the message. */
export const AUTOMATE_ROLE = { role: 'automate' } as const;
