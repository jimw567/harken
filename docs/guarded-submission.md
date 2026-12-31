# Coordinated Submission and Input Guards

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Status: updated for 0.5.0. Every server starts with coordinated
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

## Proceed

`Your turn:` and `Authorization required:` never offer Proceed. Both the client
and server withhold Proceed when an answer has more than one follow-up label
at the start of a line, even if the last one is `Next:`. Proceed does not grant
permission to perform an action that requires separate authorization.

Proceed, Restart Harken Server and Raise PR depend only on the end of the
latest reply: it is the finished last reply of the verified session, ends with
its single follow-up line, and no newer input or reply follows it, including a
queued message. What started the turn does not matter: a person, another
session, a background job, a skill or a turn split by auto-compaction. The
user's own click, spoken Proceed or confirmation is the consent. A reply that
contains `harken-pr-` metadata or a `Status:` line belongs to the PR actions
and never offers these.

For an eligible final `Next:` paragraph, the messages endpoint offers a stable
application-defined UUIDv8 `proceed_id`. Browser and desktop use it as the
request ID instead of a random UUIDv4. It is not a credential. The server
reserves these action IDs for a single fixed plain prompt without attachments
or PR metadata, and rechecks the current binding, saved answer and idle/done
state under the dispatch lock. The journal records the ID before forwarding.
Another client sending the same request gets the existing receipt, even after
notification expiry. This is not a lock on independent terminal input.

Two permission requests use dedicated confirmation dialogs, never Proceed.
[Restart Harken Server](follow-up-actions.md#restart-harken-server) uses a
separate `restart_id` bound to the exact action, answer,
thread, session and server checkout. The fixed restart request cannot use an
ordinary ID or a Proceed ID. Confirming submits a request to the CLI, not a
server management API. No receipt proves that a restart occurred.

[Raise PR](follow-up-actions.md#raise-pr) uses `raise_pr_id` for one literal
`raise PR` reply. The ID binds the thread, session, project
and complete final answer, including both repository and branch names. A change
to either endpoint invalidates the old confirmation. The client also checks
that both paragraphs are top-level Markdown, not a quote or code example.
Manually typed messages remain ordinary input. Harken does not check Git state,
run `/pr raise` or attest that a PR was created. The CLI must verify the
prepared change, both endpoints and permissions before acting.

After `/clear`, native rows name both the new session and the ID the process
launched with. Silent-turn notices accept that second ID only when the first
1 MiB of the transcript opens with the native `/clear` command, before any
input, reply or launch ID, and the launch session's transcript is in the same
directory. A linked idle `away_summary` is bookkeeping, not a new answer. It
never changes the request ID or restores a consumed offer.

## Acknowledgment, Evidence, and Persistence

`accepted`, shown as **Sent to CLI**, means transport acknowledgment only, not
native enqueue, transcript observation, execution, or completion. Acknowledged
ordinary receipts require distinct exact-text records after the saved offsets,
assigned to older requests first; mismatches and already claimed UUIDs are skipped.
Commands and unknown outcomes still use first-eligible-user-only evidence.
Substrings never count; combined or differently recorded input may stay unobserved.

For plain Claude text sends (including Proceed), a separate notice can appear
under the exact observed prompt: **Delivered. CLI turn ended without a reply or
recorded tool activity.** It is not an assistant reply, a rejection, or proof
that nothing happened outside the transcript. It never retries or restores
Proceed. A later, distinct human prompt starts its own reply group.

This requires two stable reads at least a second apart of the same linked
human prompt, request bookkeeping, clean stop-hook summary and duration record.
One recognized native no-output recovery companion may precede the stop.
Outgoing request snapshots can repeat prior messages and tool results; they
are not new output. Unknown records still invalidate the check.

A different notice says **Delivered. CLI used tools but ended without a final
reply.** It requires matched foreground calls and results, including parallel
results outside the displayed branch, followed by an unanswered request and
native no-output recovery. For a verified local peer request there is no
Harken delivery receipt or visible prompt. Only while that turn is current,
Harken shows **Peer request: CLI used tools but ended without a final reply.**
It does not display the private request or attach it to a previous prompt.
Neither notice reports task success, generates a reply or resends anything.
Busy or input waits, background jobs, errors, interruptions, compaction,
ambiguous or incomplete evidence do not qualify. Idle and elapsed time are never enough.
The check uses the current bounded transcript and up to 128 recent matching
receipts. Other CLI formats, commands, attachments and missing evidence may
produce no notice. A late answer on the same turn invalidates the notice.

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
Use matching 0.5.x UI/server/native components. See [CLI-Owned Handling](queue.md).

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
