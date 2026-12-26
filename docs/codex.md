# Codex Sessions

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Harken discovers existing Codex sessions across named Herdr servers with
`--discover`. It never starts an agent, installs hooks, changes permissions or
sends a test prompt during discovery.

## Two Integration Modes

### Verified Conversation

Structured support requires all of the following:

- One local, same-user foreground Codex process, pinned by PID/starttime and
  server/pane/terminal identity.
- Codex running with `--no-daemon`. The shared daemon's inherited hook environment
  is not reliable enough to identify a pane's conversation.
- An exact conversation UUID reported by the trusted `herdr:codex` integration.
- One matching main rollout under that process's `CODEX_HOME/sessions`, with
  matching `session_meta.id`, cross-checked against an exact open descriptor and
  device/inode. Additional open rollouts are allowed only when their bounded
  metadata explicitly identifies subagent thread spawns whose parent chain leads
  back to that main conversation. Unrelated conversations, duplicate IDs, missing
  parents, cycles, malformed metadata, symlinked/replaced files and stale-hook
  mismatches fail closed. Child histories are not merged into the main thread.
  Verification is bounded to 4096 descriptors, 128 unique rollouts, 1 MiB per
  metadata record and 8 MiB total metadata; exceeding a bound refuses discovery.

The thread identity includes the conversation UUID. Adopting verified mode from
an older process-only binding creates a new thread entry; existing local drafts
are not silently reassigned to it. Finish/copy an unsent draft before selecting
the new verified entry.

The verified binding changes when the conversation changes. An unrequested in-process
switch or process replacement changes it rather than silently inheriting another
thread's history, drafts or pending sends. An acknowledged Harken `/clear` may
continue the same display thread only after the trusted hook reports a new
conversation within the bounded transition window and the exact process
starttime/terminal still match. This is evidence of a conversation change, not
independent proof that a fresh context was created. Hook reports can lag an in-process switch;
there is no atomic expected-conversation or empty-draft guard in Herdr. Avoid
simultaneous terminal input and other controllers.

In this mode Harken provides formatted saved user/assistant messages, bounded
history, conversation search, last-turn model display, exact-text delivery
receipt matching, manual/opt-in response readback, hands-free, `/rename <name>`, `/compact`, `/clear`,
and best-effort Stop agent. Existing navigation, screenshots, PR prompts and
ordinary dictation use the same UI as Claude.

The rollout reader targets the observed Codex 0.179 format. It takes actual user
`item_completed/UserMessage` records and assistant message records, not injected
user-role context, reasoning, tool output, or duplicate event mirrors. Record IDs
are preserved with a provider prefix. History keeps the latest 20 exchanges plus
24-hour activity within a 2 MiB tail; search has its own bounded full-file budget.
Unknown formats may omit history, never justify scanning another conversation.
For sidebar response summaries only, an unchanged full process/conversation binding,
rollout path and device/inode/size/mtime/ctime may reuse transcript verification
for up to 15 seconds. Polling does not extend that deadline. Binding or observed
file-stat changes, removal, lost structured support, read/verification errors and
clock rollback discard the cached verification. Discovery still verifies the live
binding on every discovery; message reads and sends perform their own uncached
verification. This display cache never authorizes input or proves completion.
Compaction retains the native display history without rendering replacement model
context. Unsupported rollback/history-replacement records refuse structured
reads/search rather than displaying an invented active history.

Hands-free resumes only after the exact submitted user record is observed,
that record belongs to the explicitly completed saved turn, and a fresh Herdr
listing reports idle/done. A busy-to-idle transition or another turn's response
alone is insufficient. Missing/expired receipt evidence leaves capture paused.
Automatic response speech remains an explicit per-page opt-in, not a persistent
permission to read old history aloud.

`/rename <name>` submits literal inline arguments only while idle. A fresh exact-ID
`session_index.jsonl` update for that name is required before showing
`Session renamed to: <name>`. Acknowledged transport is not rename success.
Argument-free `/compact` requires a saved `context_compacted` event after its
pinned source offset and before another user turn; sending the command or seeing
a raw compacted-context record alone does not confirm completion.

Stop agent sends at most one Escape per request, after verifying the same live
process/conversation, working state and an active, incomplete saved turn. The
existing cooldown and durable no-retry tracking apply. Escape is Codex's default
interrupt binding, but custom bindings or open UI can consume it; this is an
interrupt request, not proof of cancellation or rollback. Harken never sends
approval keystrokes automatically.

### Terminal Preview Fallback

Without the verified binding, Harken displays an explicitly labeled **LIVE
TERMINAL PREVIEW**. It is plain text, not structured history or inferred roles.
It can include terminal chrome, tool output, reasoning and partial output.

Reads use Herdr's `visible` source only, request at most 160 lines and display at
most a 64 KiB tail. They never scroll the terminal for alternate-screen history,
and remain usable while Codex is working or waiting for approval. Approval
screens are display-only; Harken does not answer them or bypass a failed sandbox.

Idle-only ordinary Send, screenshot file references, fixed PR-action prompts and
dictation into local drafts remain available. Search skips unbound Codex with
incomplete coverage. Readback, hands-free, commands and Stop stay unavailable.
An older read-only server remains read-only in the current UI.

## Sending and Delivery

Input is forwarded once through Herdr after rechecking pinned identity and
supported state. Verified conversation mode allows ordinary text/file references
while idle or working, using native Enter (start-or-steer, or CLI buffering under
its own conditions). Commands/model selection require idle/done. Preview mode
remains idle-only. Native `!` shell escapes are rejected; Send is not the deferred
host-terminal feature. Request IDs and dispatch intent are durable before forwarding.
Duplicates never replay, including after restart. Timeout is unknown, not a
retryable rejection. Unconfirmed notifications expire after 30 seconds without
resend, cancellation or a delivery claim.

Verified ordinary sends can become `observed` only after an exact saved user
record after the pinned source offset, with distinct IDs assigned in order. That
is receipt evidence, not task completion. Terminal-only sends retain no native
conversation receipt. Local send echoes persist through preview refreshes but
are never receipt authority.

Screenshots use the same validated private host-file reference as Claude, not
native inline image injection. The agent must support reading images at that
path. Upload happens on explicit Send. Ordinary dictation only edits a draft.

PR buttons send the same fixed natural-language prompts through the shared
composer, preserving unsent drafts/screenshots. Ownership, snapshot freshness,
thread/context and external-write confirmation checks still apply. The CLI needs
the named tools/skills installed. Harken neither installs them nor calls the
forge/messaging service to perform an action; transport acceptance is not proof
that the action succeeded.

Claude UUID allowlists authorize only Claude; `--discover` authorizes Codex
visibility and supported coordinated actions. Bearer authentication and normal
Host/Origin protections apply in both modes. Internal process, conversation and
CODEX_HOME fields are not exposed in the public thread listing.

## Remaining Parity Work

- Codex `/clear` is native and starts a new chat. Identity reporting can lag until
  a later session event; Harken stays pinned instead of guessing from screen text.
  Do not translate it to `/new`, which has different native behavior.
- Rollback/history replacement needs an active-turn removal projection; until
  supported, affected structured history and search fail closed.
- Model switching is available only when the native user config explicitly sets
  an absolute `model_catalog_json` with visible API-supported entries. No catalog
  or network model probe is invented, and Claude settings are never reused.
  `/api/model` forwards a validated idle-only `/model <id>` once and confirms only
  an exact same-thread `thread_settings_applied` event after dispatch. Configured
  catalogs load in Codex at startup; profiles/CLI overrides/provider availability
  can differ, so displayed candidates are not an availability promise. The normal
  model label remains the last turn context, distinct from requested settings.
- Busy Send follows native Enter semantics verified in Codex 0.179 source; it
  can steer the active turn or be buffered by Codex. It is not a guaranteed
  future turn, an interrupt, Tab queue injection or a Harken scheduler. This
  path has synthetic coverage but still needs separate live validation.
- Hook startup/resume identity can lag. Shared-daemon sessions remain preview-only.
- Native inline attachments, approval forwarding and an atomic identity/draft
  guard are not implemented. The latter also limits Claude's terminal fallback.

## Development and Deployment

Python changes require an explicitly authorized Harken restart with the same
state directory, token, connector configuration, origin and transcription
environment. UI refresh cannot load new Python code. Harken never restarts
Herdr or coding agents as a side effect. Keep the original terminal available
for checking identity, delivery, approvals and completion.
