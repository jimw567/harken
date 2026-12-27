# Coordinated Submission and Input Guards

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Status: development 0.4.0, 2026-12-18. Every server starts with coordinated
submission available and requires an explicit private durable `--state-dir`
outside HOME and temporary cleanup. There is no read-only server mode. This does
not provide atomic safe concurrent terminal/GUI control. The strict guard below
remains a proposed backend contract, not a capability supplied by Harken's
submission lock.

## Current Direct Input Path

With the required `--state-dir <durable-private-directory>` and client live-mode
acknowledgment, Harken authenticates input, pins and rechecks the selected
server/pane/terminal/session identity, and journals request intent before
forwarding once through Herdr. Ordinary prompts and screenshot file references
can be forwarded when idle/done or working/running; the native CLI owns when to
process them. Approval/blocked/unknown states and changed or unverified identities
remain unsupported. Commands, whitelisted skills, and model selection require
idle/done and no earlier unconfirmed accepted input. Exact argument-free
`/compact` submits directly without an additional Harken confirmation.

Harken uses [Herdr's private socket](integration-findings.md#current-prompt-transport)
for prompt delivery, not command-line arguments. It does not fall back to the CLI
or retry an unconfirmed request.

In earlier tests, Herdr 0.8.0's `AgentPromptParams` contained `target`, `text`, and optional `wait`,
not expected-session, draft, lease, or idempotency guards. On its working path,
text is written immediately using bracketed paste and Enter is scheduled 300 ms
later. There is no intentional interrupt or draft clearing. Harken spaces inline
prompt transport by 500 ms under its submission lock to reduce rapid text/Enter
collisions, not guarantee lossless delivery. This is not atomic text-plus-Enter
delivery, a future-turn scheduler, or proof of native queue insertion.

Herdr metadata includes pane/terminal/session identity and lifecycle state, but
none is a versioned empty-draft assertion. A Harken lock does not serialize local
terminal typing, pane reuse, or other controllers. Avoid concurrent terminal
input, pane changes, and other controllers during submission.

## Acknowledgment, Evidence, and Persistence

`accepted`, shown as **Sent to CLI**, means transport acknowledgment only, not
native enqueue, transcript observation, execution, or completion. Acknowledged
ordinary receipts require distinct exact-text records after the saved offsets,
assigned to older requests first; mismatches and already claimed UUIDs are skipped.
Commands and unknown outcomes still use first-eligible-user-only evidence.
Substrings never count; combined or differently recorded input may stay unobserved.

Restoring PR review controls requires an unambiguous match between a review or
re-review receipt and the saved conversation. Ordinary submissions do not use
up the 128-candidate review limit, but their receipt IDs still participate in
duplicate detection. If the limit or lookup budget is exceeded, the server
withholds proof rather than returning a partial set. This does not extend the
transcript window or authorize replay.

Unknown acknowledgment blocks fresh sends for up to 30 seconds. Unconfirmed
notifications expire after 30 seconds without replay; expiry releases the pending
gate but proves neither delivery failure nor success. UUIDs/digests remain
non-replayable after expiry and restart. Keep the same owner-only (mode `0700`)
state directory and private persistent journal intact across restarts; losing it
loses durable duplicate protection. See [Reconciliation](reconciliation.md).

There is no Harken scheduler or queue control. Existing SQLite queue/attachment
items remain intact, paused and inert, with no automatic resend, migration, or
deletion. GET/POST `/api/queue` return 410 Gone; native `queue_action` is removed.
Use matching 0.4.x UI/server/native components, not the unchanged published
0.2.3 packages. See [CLI-Owned Handling](queue.md).

## Proposed Atomic Backend Contract (Not an Existing API)

Strict concurrent control would need an operation at the process/input-owner
boundary that can:

- Compare expected server generation, process/terminal, and conversation identity.
- Validate actual editor/menu/approval and draft state, not screen-text heuristics.
- Serialize with terminal-originated input and lifecycle changes, rejecting stale
  input revisions or exclusive-control generations.
- Accept a bounded exact payload with a request ID and digest tied to that identity.
- Persist delivery evidence and return precise rejection/acceptance/unknown states
  without replay after crash or reconnect.

A multiplexer alone may not know the CLI editor's real draft state. Structured
agent-supported ingress may be required. Busy/running by itself is allowed for
ordinary input in today's coordinated mode; it must not be misrepresented as
an atomic guard or a guarantee of a distinct future turn.

## Validation Boundary

Synthetic backend fixtures can exercise changed identities, drafts, approvals,
disconnects, duplicates, crash recovery, and controllers without live injection.
Real-session validation needs a separately designated session and explicit user
authorization. This documentation update ran no tests or live session actions
and does not certify native queue behavior, terminal draft safety, or completion.
