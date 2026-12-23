# Conversation History Retention

**Hands-free. Automate. Relax. Keep Execution Nimble.**

Harken is a recent working view of the existing CLI session, not a second
transcript archive.

## Policy

- Keep the latest **20 ordinary user prompts and all following assistant
  responses**, regardless of age.
- Beyond those 20 prompts, keep an exchange only if any message in it has a
  valid timestamp within the last **24 hours**, including the exact boundary.
- Keep a prompt and all of its visible assistant progress/final updates together.
  System command events do not count as prompts.
- Time is measured from message timestamps, not from polling or viewing. Repeated
  polls cannot renew an old exchange. Missing or malformed timestamps never make
  an older exchange recent; the newest 20 exchanges are still protected.
- The floor follows the latest prompts as new work arrives. It is not a permanent
  pin of the first 20 exchanges you viewed.

For example, if a thread has 35 exchanges and only its latest five are from today,
Harken keeps the newest 20, including 15 older ones. If all 35 exchanges had
activity in the last day, it keeps all 35. There is no fixed 200-message cap that
would cut off one of the protected prompts or split a multi-part response.

## Client and Server Boundaries

Retention runs before rendering and periodically trims inactive in-memory thread
caches. Associated readback entries are removed when exchanges expire. The
Up/Down composer recall remains a separate last-10-prompts convenience.

The server applies the same policy to its existing **2 MiB bounded active-branch
transcript read**, rather than arbitrarily returning only 40 messages. The byte
bound still wins: a large/tool-heavy transcript tail can contain fewer than 20
prompts or start in the middle of a response. When no prompts are available in
the tail, Harken retains the latest 20 assistant groups as a conservative
fallback, plus groups active in the last day. It does not scan an unlimited
transcript to satisfy the floor. Older already-viewed messages may still be in
the client until they expire under this policy.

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
- Legacy SQLite queue/attachment items, preserved intact, paused and inert in
  development 0.4.0; no automatic resend, migration, or deletion occurs.
- Uploaded screenshot files and their references. Harken no longer schedules
  prompts; native CLI buffered input is outside this display/cache policy.
- Configured thread order, connection preferences, or authentication state.

The floor and age rule control displayed conversation/cache contents only.
They are not a secure-erasure guarantee or an attachment/server-journal cleanup
policy. Those sensitive server records retain their existing independent
lifecycle and permission requirements.
