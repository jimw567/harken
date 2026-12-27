# Supported slash commands

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Development 0.4.0 forwards ordinary text directly even while working/running,
but every command, whitelisted skill, and model-selection action requires
idle/done and no earlier unconfirmed accepted input. Harken does not schedule
commands for later; approval/blocked/unknown or unverified identities fail closed.
`accepted` / **Sent to CLI** is a transport acknowledgment, not native queue
confirmation, transcript observation, or execution. These rules require matching
0.4.x UI/server/native components, not the unchanged published 0.2.3 packages.

Initial allowlist: exactly `/cost` and `/context`, with no arguments, leading/trailing whitespace, or additional lines. These information commands use the existing coordinated submission path, consent, idle/identity rechecks, durable deduplication, and no automatic replay. They do not enable general slash-command forwarding.

Exactly `/clear` (no whitespace or arguments) clears Claude context directly, without a separate confirmation or `confirmed_clear` field. It does not delete transcripts or Harken history. A successful Herdr acknowledgment is reported as `context-clear-requested`, not proof of completion, and does not wait for a transcript receipt. Uncertain dispatch is never replayed.

After an acknowledged Harken `/clear`, Harken follows one session-ID change within 120 seconds only when the same server, pane, terminal, and unique Claude process (PID and Linux process start time) still match. The original Harken thread ID and saved number/order stay unchanged; no manual rebind is needed. Bindings persist across Harken server restarts. A same-process session-ID transition is reported as `context-changed`: `Conversation changed after clear request. Harken history retained; reset completion not independently verified.` A new ID alone is not proof of reset because resuming an existing conversation can also change it. No lifecycle hook is installed in this beta, so no green reset-completion claim is made. The latest clear status remains in the private journal separately from ordinary submission status and survives server restarts. Its UI acknowledgment is timestamped at the original clear request, not pinned as a current banner. Once a later ordinary prompt starts the new conversation, an already-viewed acknowledgment stays in its historical position without warning styling or a live-status announcement. Reloading directly into the new conversation does not import the old journal status as a new banner. Journal identity/receipt checks remain unchanged. Older `context-cleared` journal rows are conservatively migrated to `context-changed`. `/clear` never deletes saved memory files or transcripts. If no transition is observed, the event remains requested/unconfirmed. Unrelated process replacements, ambiguous identities, expired transitions, or unavailable process evidence are not adopted. This continuation applies to clears sent through Harken, not arbitrary external context changes.

The browser retains the latest 20 ordinary prompt/response exchanges regardless of age, plus older exchanges with activity within the last 24 hours, including already-viewed history when a new transcript is initially empty. A prompt's multiple assistant updates stay together. This replaces the fixed 200-message cap. Reloading the page starts a new view of the active transcript within the server's bounded read window; this is not a permanent transcript archive. See [History Retention](history-retention.md). Legacy Harken queue items and attachment references remain preserved, paused and inert; there is no Resume or retargeting into the new context. Harken cannot inspect, cancel, or confirm input already buffered in the native CLI, including across `/clear`. Old requests and attachments are never automatically resent, migrated, or deleted.

Exactly `/compact` (no whitespace, arguments, or extra lines) submits directly on Send or Enter without an additional Harken confirmation. It uses the standard submission request payload for the selected session, exact command text, and request UUID, with no confirmation field. The existing idle/done, identity, and earlier unconfirmed accepted input guards still apply. Compaction compresses agent context, does not delete source transcripts or saved history, and may take time. Durable request deduplication permits at most one dispatch attempt per request UUID, including after restart or an uncertain response. No automatic retry or rebind occurs.

`/compact` receipt requires a matching argument-free local-command envelope in the original transcript; plain `/compact` text, idle status, context changes, or assistant output do not establish receipt or completion. An observed envelope means receipt only: Harken does not claim compaction succeeded. If no supported envelope is saved, delivery remains unconfirmed until the normal 30-second notification expiry releases the pending gate without replay or a success/failure claim. End-to-end compaction behavior has not been live-tested.

`/rename <name>` is supported with a nonempty single-line name, at most 120 UTF-8 bytes, no leading/trailing whitespace or control characters. Bare `/rename` (interactive picker), additional lines, and other commands remain blocked. The name is passed as literal text, not shell syntax. Delivery can match the exact `/rename` command envelope and its exact arguments; the sidebar title changes only when discovered session metadata reports it. Receipt is not proof that the title changed. Existing no-retry and coordinated-control restrictions apply. Renaming does not change the thread routing identity. Live rename behavior has not been tested during implementation. With Claude Code's `terminalTitleFromRename` set to `false`, `/rename` keeps the saved session name but no longer overrides the automatic terminal title. Harken's optional Settings > Session > Thread name pin is separate display metadata: it sends no `/rename` and does not affect native session names.

Blocked sends produce a timestamped warning at that point in the conversation. It stays in the thread's local history (up to 10 warnings per thread in this tab) and scrolls away as newer prompts and replies arrive; polling never pins it above the composer. Reloading preserves its timestamp and position relative to available transcript messages. Warnings saved by older clients without timestamps receive a one-time migration timestamp. Drafts and pending delivery receipts are preserved.

`/model` opens Harken's existing provider/model picker without forwarding an interactive terminal command. Exact `/model <model-name>` accepts one catalog model ID (ASCII letters/digits plus `.`, `_`, `:`, `-`, up to 160 characters), refreshes the selected session's model catalog and uses the existing dedicated `/api/model` / native model-selection route. Unknown models, extra arguments, screenshots, busy/unverified sessions and pending deliveries stay unsent with the draft preserved. A late catalog response cannot retarget a different thread, including A-B-A navigation. No arbitrary `/model` text goes to the prompt endpoint; existing server/native identity, supported-model, permission and no-retry checks still apply. Model changes are requests, not confirmation of the next turn's model. The composer text is preserved so a failed/uncertain request is never silently retried or lost.

`/help` and `/status` remain blocked pending interactive-panel behavior validation. `/exit` and permission/configuration commands remain blocked. Personal skills are blocked by default and can be enabled explicitly in the server configuration below.

Command delivery confirmation accepts the matching local `<command-name>` / `<command-message>` / empty `<command-args>` transcript envelope. Only the information commands `/cost` and `/context` also accept matching plain text; `/compact` requires the envelope. Acknowledged `/clear` uses the context-clear-requested lifecycle described above instead of waiting for transcript evidence. This envelope structure was observed for other local commands in the current session; `/cost` and `/context` end-to-end transcript behavior has NOT been live-tested. Command observation confirms receipt only, not successful output rendering or completion. If the local command is not recorded in the supported form, it remains unconfirmed until the 30-second notification expires and releases the pending gate; expiry is not evidence of failure or success. There is no automatic retry or manual bypass.

Output is displayed through the existing transcript view when recorded there. Some CLI versions may render information only in the terminal; do not imply a successful GUI result if it is absent. No live commands were executed during implementation. Test coverage is synthetic.

## Stop agent

While a selected agent is working/running and the composer has no text or image,
the Send button becomes a square **Stop agent** control. With a draft, **Send**
stays available for direct CLI input and **Settings > Session > Stop agent**
provides interruption on every client without clearing the draft or image.
On phones, `+` More > Session controls also opens that Settings section. There is
no extra permanent Stop control. Keyboard
Escape remains local to dialogs and voice capture; Enter and voice submission
never activate agent Stop.

An explicit Stop sends an authenticated `/api/interrupt` request containing only
the thread and a fresh request UUID. Under the submission lock the server rechecks
the exact server/pane/terminal/session identity and working/running status,
commits durable intent, and sends one literal Escape (`esc`) through Herdr. It
never closes the pane, kills a process, sends Ctrl+C, or accepts an arbitrary key
from the client. Idle/done, approval/blocked, changed, ambiguous, and unverified
targets receive no key. A five-second per-session cooldown limits repeated clicks
with different UUIDs; an existing UUID never dispatches again, including after
restart or an unknown result. No automatic retry occurs.

The conversation reports **Interrupt requested**, **delivery unknown**, or why it
was rejected, not a claim that the task was canceled. The normal discovered state
still shows working versus idle/done. Escape can dismiss a CLI dialog rather than
interrupt a turn. Harken cannot inspect, cancel, reorder, or confirm the native
CLI queue, and Stop makes no promise to remove buffered prompts. Work already
performed is not undone. Drafts and screenshot previews are preserved. Local
hands-free capture/readback stops too, preventing a late voice command from
submitting work. Herdr still lacks an atomic expected-identity/turn interrupt,
so a small preflight-to-key race remains; avoid other controllers.

Stop requires the server interrupt capability and a matching 0.4.x desktop client
with the `interrupt_agent` bridge. It does not restore retired queue controls.
Tests use synthetic sessions; no live Escape was sent for this documentation update.

## Personal skill whitelist

Create `config.json` inside the private directory passed to `--state-dir`:

```json
{
  "allowed_skills": ["/pr", "/my-review", "/plugin:review"]
}
```

Set the file permissions to `0600` and restart the Harken server, then refresh the browser. For example, if the state directory is `/scratch/$USER/harken-state`:

```sh
chmod 600 "/scratch/$USER/harken-state/config.json"
```

There are no per-skill command-line flags and no browser-side permission grants. Settings > Session > Personal skills shows the policy loaded by the connected server. All clients connected to that server share this whitelist. A missing file, empty object, or empty list enables no personal skills. Removing an entry takes effect after server restart; no hot reload. Invalid JSON, duplicate/unknown keys, unsafe file ownership/permissions, symlinks, reserved built-in names, or malformed entries stop startup rather than relaxing policy.

Names must start with `/`, contain ASCII letters/digits/hyphens/underscores, and may use colon-separated plugin namespaces. Each segment starts with a letter or digit. Maximum: 64 entries, 80 characters after `/`, 16 KiB configuration. Exact, case-sensitive matching only: `/pr` does not enable `/pr-other` or `/pr:other`. Wildcards and patterns are not supported. Built-in commands such as `/model`, `/compact`, `/clear`, `/exit`, and `/permissions` cannot be added to bypass their restrictions.

An enabled skill can be sent alone or with single-line arguments, for example `/pr rereview https://example.com/project/pull/42`. No leading/trailing whitespace, repeated initial argument separator, newlines, tabs, other control characters, or Unicode line separators are allowed. The existing 32 KiB prompt limit still applies. Arguments are passed literally to the existing CLI, never through a shell. Skills cannot be combined with screenshots or scheduled for later. Idle/done and identity checks, the barrier for earlier unconfirmed accepted input, durable request deduplication, and no automatic resend still apply. The native client independently reads current authenticated server policy before posting custom commands; older desktop builds still block them and require an update.

Only whitelist skills you trust. They run with the live CLI's tools and permissions and may edit files, invoke tools, or contact external services. This is not a read-only sandbox or approval of everything the skill might do. Harken cannot distinguish a custom skill from an unknown/new CLI built-in with the same name, verify installation, or certify its behavior; review the exact command in your CLI before adding it. There is no automatic skill discovery or auto-enablement. No real skill was run during implementation.

Matching exact command-name/argument transcript envelopes or exact ordinary user text can establish receipt, never successful completion. Missing or changed envelope formats remain unconfirmed and expire through the normal 30-second notification policy without replay.

### Native PR Preparation Completion

When `/pr` is already explicitly enabled and the installed skill supports it,
`/pr address-comments <full-canonical-HTTPS-PR-URL>` is the exact native Address
comments form. Use the hyphenated verb and full URL; numeric targets, the
space-separated `address comments` spelling, extra arguments and quoted examples
do not establish a completion origin. This command requests focused local fixes
and relevant tests, not publication or new worktree permission.

A saved initiating user/command turn plus a consistent labeled result and strict
six-field `harken-pr-fixes` footer can offer the existing **Commit & push** action.
Harken requires an exact fresh, complete project-mapped own OPEN PR and matching
full remote baseline head. Missing/ambiguous/interleaved or overlapping origins
never grant controls; prose alone and old results cannot gain fabricated metadata.
The skill must verify actual fixes/candidate/tests. Display metadata is not proof
or consent: publication still requires a separate confirmed click and CLI
revalidation of the actual prepared work. No automatic send, commit or push occurs.

### Request Re-review

An installed supporting PR skill can provide
`/pr request-rereview <full-canonical-HTTPS-PR-URL>`, optionally with `--notify`.
This asks other eligible changes-requesting reviewers to review your OPEN,
non-draft PR again; `/pr rereview` instead performs your own review assessment.
The standalone verb defaults to forge requests only. Optional messaging uses an
available configured skill and independently verified reviewer identities; lack
of messaging support does not block the forge request. Live ownership, current
head, reviewer history/requests and tool/repository restrictions remain required.
The panel action separately confirms its selected head and optional notification
scope. No new skill is installed/enabled, no caller root/recipient list is
inferred, and no code publication, approval or thread resolution follows. This
terminal action emits no review/preparation footer or renewed approval controls.

Official command reference: https://code.claude.com/docs/en/interactive-mode
