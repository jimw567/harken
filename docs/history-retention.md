# Conversation History Retention

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Harken is a recent working view of the existing CLI session, not a second
transcript archive.

## Policy

- Keep the latest **20 ordinary user prompts or eligible native PR commands and
  all following assistant responses**, regardless of age.
- Beyond those 20 prompts, keep an exchange only if any message in it has a
  valid timestamp within the last **24 hours**, including the exact boundary.
- Keep a prompt and all of its visible assistant progress/final updates together.
  Native `/pr review`, `/pr rereview` and exact full-URL `/pr address-comments`
  command events count as exchange anchors so their requests and answers stay together. Other system command events do
  not count as prompts. Assistant-authored command examples never become commands.
- Time is measured from message timestamps, not from polling or viewing. Repeated
  polls cannot renew an old exchange. Missing or malformed timestamps never make
  an older exchange recent; the newest 20 exchanges are still protected.
- The floor follows the latest prompts as new work arrives. It is not a permanent
  pin of the first 20 exchanges you viewed.

For example, if a thread has 35 exchanges and only its latest five are from today,
Harken keeps the newest 20, including 15 older ones. If all 35 exchanges had
activity in the last day, it keeps all 35. There is no fixed 200-message cap that
would cut off one of the protected prompts or split a multi-part response.

## Opening a Thread

The initial view shows the latest 20 messages, extending back to the prompt
if the window would split an exchange. Scroll toward the top to load earlier
retained messages in similar batches without losing your place. This changes
how much is drawn, not how much history is retained.

When you return to a previously visited thread, Harken can show retained text
while it checks the current session. Switching starts a new refresh without
waiting for the previous thread. Cached text alone cannot enable sending,
readback, review actions or read acknowledgments.

## Client and Server Boundaries

Retention runs before rendering and periodically trims inactive in-memory thread
caches. Associated readback entries are removed when exchanges expire. The
Up/Down composer recall keeps up to ten prompts separately. It excludes PR
button requests that authorize changes. When an older tab first loads its
recall list, Harken keeps prompts identified as typed and removes generated
write requests. If a send record has expired, Harken checks for the fixed
request and authorization wording together, not just the opening words.
A typed copy indistinguishable from a generated authorization is excluded
when its origin is unknown or conflicting.
This does not remove conversation entries, drafts or submission receipts.

The server applies the same policy to its existing **2 MiB bounded active-branch
transcript read**, rather than arbitrarily returning only 40 messages. The byte
bound still wins: a large/tool-heavy transcript tail can contain fewer than 20
prompts or start in the middle of a response. When no prompts are available in
the tail, Harken retains the latest 20 assistant groups as a conservative
fallback, plus groups active in the last day. It does not scan an unlimited
transcript to satisfy the floor. Older already-viewed messages may still be in
the client until they expire under this policy.

### Receipt-Backed Review Prompts Across Compaction

For an actual observed Harken Review/Re-review action, the server can preserve its
original saved user turn through a CLI compaction boundary. It requires the exact
private accepted/observed receipt, owning thread/session/source file identity,
post-submission saved UUID and matching raw prompt. A whole matching-ID pasted
wrapper is transport only when that exact evidence agrees. Native surrounding
whitespace is accepted, but the enclosed body still must match exactly; extra
outside prose, changed bodies and mismatched wrapper IDs do not qualify. Manual paste, quoted
examples, changed text, ambiguous/duplicate UUIDs or a different source/session
cannot establish an action origin.

Restoration follows only validated native `compact_boundary` logical ancestry
within the existing 2 MiB window, with bounded hops and no archive scan. It commits
an older segment only when the exact receipt-backed turn is reached, preserving
available real user/command boundaries, including earlier overlapping requests.
The existing age/exchange policy still applies afterward: if it prunes an earlier
same-target potential review boundary, following receipt-origin assistant rows
lose actionable pairing rather than assuming that older work finished. Missing,
cyclic or ambiguous links remain unverified. Skill-injected meta turns and compaction summaries do not
replace the actual user turn or become commands. This is not general retention
of every pre-compaction context.

Restored prompts keep their original UUID, timestamp and raw text, so a fresh
reload and an already-open view refer to the same turn rather than duplicate
local echoes. Minimal paired origin annotations bind following assistant rows to
that exact saved user turn; they are not review verdicts or external-write consent.
A matching final footer, exact request grammar, fresh mapped PR/current head,
ownership and separate confirmation gates are still required. No footer is
fabricated for a completed old response that lacks one, and no review is rerun.
The original prompt remains visible even when no actions qualify.

### Action-Row Continuity

For retained recognized results, unrelated chat, loop updates, streaming and
polling do not move controls to a later response. Superseded or unverified results
keep an explained row with disabled PR actions, rather than silently disappearing.
A newer same-PR request/result or publication attempt still retires executable
authority; a newer verified result can be reached with **Show newer result**.
Unknown origin never enables a mutation. Stale/unavailable snapshots, changed
heads, ownership changes and merged/closed state explain why actions are disabled.
After a temporary snapshot failure, Harken automatically retries the read up to
three times. It does not acknowledge updates, relax any guard or retry a mutation.

Continuity is not an archive guarantee. If the original result itself falls
outside retention or the bounded transcript and is absent after reload, Harken
cannot recreate controls from a summary, journal text or another response.

Polling sends an optional opaque `revision` for the selected thread. When the
same authorized transcript is unchanged, the server returns a small
`unchanged` response without re-reading or re-sending the retained messages.
The browser/native UI reuses only its in-memory selected-thread snapshot. File
changes, server restart, thread/session changes, and a one-minute retention
refresh invalidate the revision. Authentication is checked on every poll; no
conversation or revision is placed in the HTTP cache or persistent storage.

Recent retained history remains in the current page across a Harken `/clear`.
Refreshing/reconnecting starts a fresh view of the current active transcript;
this feature does not make old contexts survive a page reload. A server upgrade
requires restart, while the browser must refresh to load its client policy.

## Searching Outside Retention

[Active conversation search](conversation-search.md) reads only current
transcripts of authorized live sessions, independently of this display window.
Older matches open temporarily in the search dialog, without being restored to
normal history, changing drafts, or triggering read-back. It excludes archives,
ended sessions, and prior pre-clear transcript files. Search has separate
byte/time/coverage limits and no persistent index.

## Not Deleted by This Policy

- CLI transcripts and saved memory files.
- Unsent drafts or the last-10-prompt Up/Down history.
- Durable request IDs and pending/unknown delivery records.
- Legacy SQLite queue/attachment items, preserved intact, paused and inert
  since 0.4.0; no automatic resend, migration, or deletion occurs.
- Uploaded screenshot files and their references. Harken no longer schedules
  prompts; native CLI buffered input is outside this display/cache policy.
- Configured thread order, connection preferences, or authentication state.

The floor and age rule control displayed conversation/cache contents only.
They are not a secure-erasure guarantee or an attachment/server-journal cleanup
policy. Those sensitive server records retain their existing independent
lifecycle and permission requirements.
