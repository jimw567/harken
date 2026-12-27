# Response Status

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Completed Claude responses can show one small, muted line below their text:

```text
Context 628k (90%) | Session ~$1.23
```

There is no box, border, background, separate panel or additional action. The
line wraps on phones. It is display metadata, not part of the answer, prompt,
read-aloud text, approval evidence, or a send/readiness signal. Unknown fields
are omitted. Model name and cache warm/cold state are deliberately excluded;
metadata with no displayed fields produces no line. Tool calls, intermediate updates and
unknown completion states do not receive guessed final-response metrics.
Codex metrics are not implemented.

## Meaning of the Fields

- **Context count:** input tokens for this saved final response, including
  uncached input plus cache-write and cache-read input tokens, excluding generated
  output. Displayed compactly as `628k` or `1.25m`; the hover/accessibility
  description gives the exact integer. It is a response-time snapshot, not a
  live count of unseen future prompts or a guessed maximum. Complete saved usage
  supplies the count even without a native capture; missing counters omit it.
- **Context percentage:** the native CLI percentage. Claude Code v2.1.336 and later normally
  calculate it against the auto-compact window (or the full context window when
  automatic compaction is disabled). Earlier versions used the full window.
  Harken does not substitute a model-capacity guess.
- **Session ~$:** the native client's cumulative session cost estimate when
  captured, not the price of this response, a verified invoice, or token-ops
  accounting. Native list/configured pricing can differ from actual billing.

The optional adapter reads Claude Code's documented `statusLine` JSON. It makes
no inference/API requests, uses no private skills, looks up no prices, and sends
no data outside the host. Harken never imports terminal status-line text or
executes a command from a transcript or metadata file.

## Optional Native Adapter

Installation/configuration is explicit. Harken does not automatically replace an
existing status line, edit Claude Code settings, install a hook, restart a CLI,
or enable a timer. Without this setup, a saved final response can still show
its actual input-context count when complete token counters are recorded;
percentage and session cost require captured native metrics. Any captured cache
state and model-only response metadata remain hidden in this line.

The `harken-statusline` command is installed with the matching development
`harken-server` package. Its required argument is `--state-dir`, pointing to the
same existing private Harken state directory, outside HOME. For a source checkout,
use an absolute Python/script path:

```text
/path/to/python -B -I /path/to/harken/response_status.py --state-dir /private/harken-state
```

The adapter requires Python 3.10 or later. Use the interpreter/environment where
the server package is installed when invoking the packaged command. A minimal
Claude Code settings fragment is:

```json
{
  "statusLine": {
    "type": "command",
    "command": "harken-statusline --state-dir /private/harken-state"
  }
}
```

This is an example to merge into existing settings, not an instruction to
replace their other contents. Quote executable paths and paths containing spaces
appropriately for your shell. Settings and security policy can restrict status
line execution. Older native versions may not supply the correlation/usage
fields; the adapter then skips capture instead of guessing.

### Preserve an Existing Terminal Status Line

Pass its executable and arguments after `--`:

```text
harken-statusline --state-dir /private/harken-state -- /path/to/existing-statusline --existing-option
```

The original bounded stdin JSON is forwarded byte-for-byte once, with no shell
evaluation. The existing command's stdout remains the terminal display. Only
an explicitly configured command is invoked, never one from JSON or a snapshot.
Existing shell pipelines must be kept in a separately inspected user-owned
wrapper and passed as that executable; the adapter does not parse shell strings.
The downstream command has a bounded timeout. No existing private status-line
script is required or bundled. Without a downstream command, the adapter prints
a plain summary of the available native fields in the terminal.

## Exact Association and Frozen History

A status-line update is not a turn-completion event: Claude Code also runs it
on startup, timers, mode changes and cache expiry. The adapter therefore requires:

- Exact native session UUID and transcript file, with the file under that CLI's
  `projects` directory (including an explicit `CLAUDE_CONFIG_DIR` when used).
  The user-configured Claude root may be a symlink: the adapter resolves and pins
  that root, accepts its configured or canonical spelling, and rechecks it after
  reading. Links inside `projects`, project directories or transcript files remain
  rejected. Snapshot state paths still reject symlinks entirely.
- A bounded, complete saved active-chain final assistant response with
  `stop_reason: end_turn`, not a sidechain, compaction summary, or tool call.
- The matching ancestor prompt's `promptId` and native `prompt_id`. A saved
  explicit native task-completion notice can anchor its own continuation prompt;
  this is correlation evidence only, never user authorization or a send signal.
- The same model ID (ASCII capitalization differences only) and all four
  last-call usage counters matching the saved final response, so an earlier
  API-call snapshot cannot be attached to a newer answer. Different model aliases,
  versions, suffixes or families are never substituted.
- A recent final-response timestamp (within two minutes) and a stable transcript
  during capture. Missing, ambiguous, mismatched or unsupported evidence skips it.

The first matching capture is immutable for that exact response. It is a native
session snapshot associated with the response, not a claim that every metric was
sampled at the precise instant generation stopped. A delayed mode/timer update
cannot overwrite it. Older answers without captured metrics are not backfilled
with today's values. Strict matching can omit metrics on older CLI versions,
large/truncated transcript tails, transformed terminal text, delayed writes, or
ambiguous split thinking/text transcript rows. Linked thinking-only prefixes and
one final prose record may share an API message ID only with identical model and
usage; extra prose, tool calls, detached rows or mismatched counters are rejected.
Known linked `stop_hook_summary` (only when continuation is not prevented) and
`turn_duration` records may follow the answer. Unknown trailing records stay
blocked rather than being skipped. That is preferable to misattribution.

Snapshots live in owner-only `response-status` storage under Harken's existing
private state directory: no prompts, transcript text, credentials, raw paths or
working directories are stored. Session/source bindings are hashed. At most 128
response records are retained per session. Reads reject unsafe permissions,
symlinks, non-regular files, mismatched sessions/sources and changed responses;
unavailable snapshots do not block conversation display. A new capture changes
the message response revision even when the transcript bytes are unchanged, so
normal polling can display the line without an extra request. Reloading clients
read the same frozen snapshots. Session snapshot files are not automatically
purged across sessions; remove them manually only when their history is no longer
needed, while the adapter is not writing them.

Each native adapter invocation also replaces a bounded owner-only `.diagnostic`
file keyed by a hashed session ID. It contains only a fixed reason code,
validation booleans, model IDs, hashed prompt correlations, four token counters
and a sampling time, never prompts, answers, raw paths, raw session/prompt IDs,
credentials, full native payloads or exception text. A bounded last-mismatch
record is retained separately so later timer updates cannot hide the failure. Harken does not
expose these diagnostics through the message API. They help distinguish absent
native fields, mismatched evidence and storage failures without logging content.

## Sources and Validation Limits

The native field and trigger definitions are documented in the
[Claude Code status line reference](https://code.claude.com/docs/en/statusline).
The adapter's exact saved-transcript correlation is a conservative compatibility
layer, not a native guarantee that `statusLine` is a completion event. New native
formats fail closed until supported. Synthetic tests cover correlation, private
storage, immutable snapshots, API revisions and browser rendering. They do not
establish live CLI timing or physical iPhone behavior. Native Tauri uses the same
read-only message response and requires no new IPC mutation.
