# Search Active Conversations

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Use the conversation-search icon in the header or **Ctrl+Shift+F**
(**Cmd+Shift+F** on Mac). Enter a keyword or literal phrase and press Enter.
Matching is case-insensitive; the whole query is treated as a literal substring,
not a regular expression or query language. Browser Ctrl+F remains native.

## Scope

- Only current transcript files belonging to discovered, authorized live sessions
  are searched. Idle, done, working, and running sessions are live; ended sessions
  are not. Server session restrictions remain authoritative.
- Search follows each file's final active parent chain. Side branches, metadata,
  tool payloads, tool-only records, and internal command envelopes are excluded.
- The search starts at the beginning of each current transcript, not at the
  normal retention tail. It can find a message not retained in the client view.
- No account-wide scan, archived transcript enumeration, or pre-`/clear` session
  search occurs. After a clear changes the current session ID, its prior file is
  outside the search scope.
- Search is local to the Harken server. No query or conversation is sent to an
  external search/model service; no persistent index or transcript copy is made.

## Results and Older Exchanges

Each result shows the current thread number/title/project, prompt or response,
timestamp when available, and a highlighted excerpt. Pages contain 20 matches.
Next/Previous pages rescan live files rather than maintaining a snapshot, so new
work can shift results between pages.

Click a result to open its prompt and associated visible responses inside a
**temporary search-result view**. Opening rechecks authorization, current session
ID, active-chain membership, file identity, and matched-record digest. A result
from an ended, changed, or no-longer-authorized session is refused. Signed match
tokens expire after ten minutes and on server restart; search again if needed.
Invalid/expired match tokens return HTTP 410, not an authentication/Host failure,
so opening an old result does not disconnect the desktop tunnel. Public results
and tokens do not expose raw CLI session IDs; a per-process keyed binding keeps
session-change checks server-side.

Each result also has an explicit **Switch to thread** button. It revalidates that
result's signed match against its live conversation and switches to the matched
thread, not whichever thread is currently selected. A successful switch closes
the search popup and preserves each thread's draft using normal navigation.
Stale, mismatched or disappeared results leave the popup open with an explanation;
close/cancel or connection changes discard late verification replies. Switching
opens the conversation's normal retained view; it does not restore an old search
match into history or automatically send anything.

The separate temporary preview does not switch the active thread, overwrite your draft, reinsert old
messages into retained history, add prompt-recall entries, or trigger read-back.
There are no Read aloud controls in it. Close exchange clears its text. Closing
the search dialog clears the query, results, temporary exchange, and pending
client request. Cancel ignores late native replies; a scan already executing on
the server can finish within its bounded budget. Opening search stops hands-free
capture/playback to prevent late voice actions while inspecting results.

The normal [History Retention](history-retention.md) policy remains unchanged:
latest 20 prompt exchanges regardless of age plus older exchanges active in 24h.
Unavailable/deleted transcripts cannot be recovered.

## Limits and Coverage

Search is bounded to avoid unbounded I/O/memory:

- Query: 1-256 UTF-8 bytes after trimming; no control characters.
- API result page: 1-50 hits (UI uses 20); offset 0-10000.
- At most 64 sessions, 64 MiB total input, 32 MiB per file.
- At most 200000 records total, 100000 per file, 1 MiB per JSONL record.
- Cooperative two-second scan budget, checked between reads and processing steps.
  A blocking filesystem operation itself cannot be preempted by this deadline.
- Excerpts: at most 320 characters.
- Temporary exchange: at most 100 visible messages and 256 KiB serialized JSON.
  A truncated exchange is labeled; the matched message is kept.
- One search/exchange operation runs at a time; another receives a busy response.

A session that cannot be fully scanned within the limits is skipped rather than
searched as an arbitrary prefix with an unknown active branch. Exact duplicate
UUID records are tolerated only when every parsed field agrees, including message
content, parent, and visibility flags. A duplicate does not select an older branch
or replace the first record's raw-byte digest used to revalidate match tokens.

Unreadable or ambiguous historical records can be discarded only by a later,
unique system `compact_boundary` record with an explicit `parentUuid: null`.
That boundary starts a new searchable chain; no earlier messages are restored,
even if replayed or referenced later. A duplicate boundary is not a new reset.
Corruption after the latest boundary, conflicting UUID records without a later
reset, missing active ancestors, and cycles still fail closed. Search never
invents missing context or returns a partial chain as complete.

Missing, malformed, ambiguous, changing, oversized, or incomplete-chain transcripts
that cannot be safely resolved are reported through **Search incomplete** coverage.
Never interpret no hits as proof a keyword is absent when coverage is incomplete.
Search does not fall back to archived sessions to fill missing results.

## Deployment

Restart the updated server with its required explicit private durable
`--state-dir` outside HOME and refresh the browser UI. Coordinated sending is
available on every server startup; search itself never submits input. There is
no separate read-only server mode. Browser requests use the existing bearer
and Host policy. Native clients need the updated allowlisted search GET routes
and a rebuilt desktop package. Query strings are omitted from native HTTP error
messages, and server access logging remains disabled.

Validation uses synthetic transcript/API fixtures, including matches older than
retention, pre-clear exclusion, stale-token refusal, skipped coverage, safe text
highlighting, pagination, and browser/native cancellation. It does not execute a
skill, send a prompt, read live private transcripts, or call a speech provider.
