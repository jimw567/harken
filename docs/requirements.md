# Harken requirements

Status: Updated for development 0.4.0, 2026-12-18. Current submission requirements supersede the initial 2026-12-14 scheduler proposal. This is not a complete specification; product goals and unresolved details remain identified below. Public 0.2.3 packages remain unchanged and do not implement this breaking API; use matching 0.4.x UI/server/native components.

## 1. Purpose

Harken is a lightweight graphical Harken server for existing Claude Code sessions running on a host. It provides another presentation of the same work, rather than requiring a separate coding environment or moving work out of the terminal.

The name reflects listening closely, especially understanding the user's speech and technical vocabulary.

## 2. Confirmed requirements

### R1. Existing-session access

- Work with existing Claude Code sessions running on a host.
- Do not require Herdr. A session running in a Herdr pane is one supported use case, not the defining dependency.
- Present the same underlying session, not a second agent or an independently copied conversation.
- Search prompts/responses only in current transcripts of authorized live sessions (idle/done included), never account-wide archives, ended sessions, or pre-clear files. Search full active chains within explicit byte/time limits; report incomplete coverage. Revalidate signed result identity/authorization before a temporary older exchange view that cannot change normal retention, drafts, prompt recall, or read-back.
- Preserve the ability to work directly in the original terminal.
- Keep the latest 20 ordinary user prompts and all associated assistant responses regardless of age; beyond those 20, retain complete exchanges only when they have valid timestamped activity within 24 hours. Apply before client rendering and on inactive cache cleanup; repeated polling must not revive expired exchanges. No CLI transcript, draft, prompt-recall history, delivery/queue journal, or attachment deletion. Server tail byte bounds remain authoritative.

### R2. Graphical presentation

- Provide a graphical experience in the direction of T3 Code, rather than only embedding a raw terminal.
- Present transcript responses, activity previews, search excerpts, and temporary exchanges as clean text, not raw terminal output. Remove ANSI/terminal control sequences and unsupported invisible controls before rendering or copying; normalize CRLF/carriage returns to newlines. Preserve normal Unicode, tabs, line breaks, Markdown/code, and literal escaped examples. Code-block Copy, ordinary text selection, and read-aloud must not reintroduce hidden controls. This is presentation cleanup only: leave source transcripts, exact delivery evidence, drafts, and send-side safety validation unchanged.
- Conserve phone screen space: keep conversation activity/send-problem status to at most one visual line. Do not show routine receipt bookkeeping, matched-to-transcript footnotes, or response-to-prompt annotation rows. Trust the CLI to process forwarded input while retaining actual error visibility and no automatic resend.
- Remain lightweight. The user found T3 Code too heavyweight; the specific causes and measurable resource budgets remain to be defined.
- Support a custom workflow rather than assuming Ovis's feature set is sufficient.
- Keep the GUI as close to T3 Code as possible, not merely loosely inspired by it. The user likes its project and thread management and wants those organizational capabilities in Harken.
- Match T3 Code's layout, spacing, sidebar/thread organization, composer, and searchable provider/model picker interactions where applicable. Do not substitute plain native dropdowns for its picker design.
- Use one compact oval composer with a single-line input by default and icon-only controls across browser, desktop, and mobile. Grow longer drafts only as needed within a bounded height. Preserve accessible names, touch targets, and active/busy/error state feedback without persistent multi-row control labels. Do not add a `+` or More composer menu. Desktop keeps direct model, image-picker, and hands-free controls; the phone composer keeps the microphone and Send/Stop, with model/image controls in Settings > Session and hands-free in Settings > Voice. Screenshot paste remains available in the composer.
- Provide a full T3-inspired Settings workspace, not a small miscellaneous popup: General, Appearance, Voice, Session, Connection, Data connectors, Shortcuts, and About. Use a desktop section sidebar in a workspace up to 980 x 720 pixels; on phones use a full-screen view with horizontally scrollable sections. Keep secondary controls here rather than cluttering the conversation/header. This describes T3-inspired organization, not verified pixel-exact parity; upstream Settings source was not cached for comparison.
- Prefer extracting reusable T3 UI code with license attribution over independently redesigning equivalent controls. Keep Harken branding and the same-live-session integration; visual fidelity does not authorize adopting a replacement agent runtime.
- Represent unsupported operations through disabled controls and clear explanations while preserving the familiar layout. Do not show invented selectable models or imply unimplemented provider support.
- Project/thread organization must still refer to the same underlying sessions, not introduce independently copied agent conversations.
- Provide a searchable thread switcher using Mod+Shift+K in browsers and additionally Mod+K in desktop. A numeric-only query selects the exact displayed thread number, including numbers beyond nine; title/project searches remain available.
- Freeze the displayed number-to-session mapping while the switcher is open, revalidate the target identity before selection, and preserve drafts when switching.
- Support Ctrl+Shift+0..9 for displayed threads 10..19 (digit plus ten), Alt+Shift+0..9 fallback, and Cmd+Shift equivalents on Mac. Resolve physical digit keys despite shifted punctuation. Preserve existing 1..9 bindings and respect dialogs, IME, filtering, reordering, drafts, and composer focus.
- Match T3's desktop MRU thread navigation: Ctrl+Tab toggles the last threads, holding Ctrl cycles a frozen recent list, Ctrl+Shift+Tab reverses, modifier release commits, and Escape cancels. Offer Alt+Q / Alt+Shift+Q in browsers without capturing browser Ctrl+Tab. Keep recency per endpoint and page lifetime, independent of sidebar filters/order; reject stale IDs, preserve drafts, and focus the composer after selection.
- Allow users to reorder threads with desktop dragging and touch-accessible move controls. Persist custom order per connected host; visible numbering and numbered navigation must follow that order. Reordering a filtered subset must not discard or reorder hidden threads unexpectedly.
- Support pasting a screenshot into the composer with a removable preview and image-picker fallback. Use a bounded, validated private host upload and a same-session prompt file reference where native attachment input is unavailable; do not claim inline multimodal delivery.
- Bind screenshot uploads to the selected session and forward their file references once with ordinary prompts, including while working/running. Do not auto-submit on paste or change models automatically. Agent image-reading permissions and model vision support still apply. Preserve legacy queued attachment items intact and inert.
- While an agent is working and the composer is empty, replace Send with a square Stop agent control. With a draft or screenshot, retain Send and offer a secondary Stop agent action under Settings > Session on all clients, preserving the draft and screenshot. Explicit Stop verifies identity and working state, applies the per-session cooldown, and sends one Escape without retry, rollback, or a native queue cancellation promise. Keyboard Escape and local voice Stop must not become remote interrupts.
- Optional project-data connectors are self-contained readers of normalized snapshots landed by external producers in a private Harken inbox. Never search dashboards/project trees, run collectors, schedule collection, or add source-service credentials/dependencies to Harken. First type: project PRs, explicitly mapped to workspace roots and forge/repository identities, available via a compact project-data header control in a default-hidden right-side desktop panel or a dedicated full-screen mobile view. Keep the desktop panel open across thread/project changes and show that repository's delivered tracked PR list; immediately clear old-project content and reject late responses. On phones use compact PR cards with wrapping titles, state/review/CI summaries, expandable Details, and a per-card Actions menu; Back returns to the conversation without changing drafts. Settings holds only configuration/help, never PR browsing; no composer button is added. Publish a versioned handoff contract and standalone producer example so any user can integrate their own external collection tool. See [connector contract](connectors.md).
- The desktop connector panel supports drag/keyboard resizing with a viewport-safe width remembered in per-profile browser storage across close/reopen when storage is available. Opening remains explicit. Render PRs in the dashboard-style table column order using normalized producer-supplied labels; preserve row order, wrap desktop text cells to at most two lines once the wrapper fits the 890px table minimum (full values stay in tooltips/DOM), keep narrower tables single-line with local horizontal scroll, leave phone cards unchanged, and never import dashboard code or calculate review/CI/date values in Harken.
- PR rows offer one-click Rev, ReRev, Appr, and Post, with full action names in tooltips/accessibility labels, via fixed natural-language prompts sent through the shared composer submission path to the pinned current CLI session. Preserve unsent drafts/screenshots, never simulate Enter or call GitHub/messaging services directly, serialize mutations, reject stale thread/project/endpoint contexts and invalid PR URLs/states, and never replay an uncertain request. Review/re-review request read-only subagents with no posting/resolution/code edits; Approve requests the CLI skill's feedback-verification gates, then a short linked notification to the verified live author only after confirmed approval; blockers mean no approval/message, unknown recipient means report notification unsent, and merge/automatic retries are forbidden. Post requests existing exact-PR findings from the CLI conversation be revalidated against live head/discussion, deduplicated, and posted inline; only confirmed posting permits a short linked notification to the verified live author through the CLI messaging skill. Missing/stale/unverifiable findings or no new findings mean no post/message; unknown recipient means report notification unsent. No code changes, approval, merge, resolution, guessed identities, or automatic external retries. The click requests publication/notification; normal skill/tool permissions remain authoritative. Snapshot delivery alone never authorizes an action.
- Mark a PR action button green only after its fixed prompt receives a verified accepted/observed response; this means sent, not completed. Keep labels/review/CI untouched, expose send time/meaning in tooltip and accessibility text, remember per-PR/action in guarded per-browser storage scoped to endpoint/repository, and reset on a different opaque export snapshot identity even if source time/data are unchanged. Failed/unknown/rejected sends create no mark; a late old-export acknowledgment must not mark the new export. No extra polling or collection.
- Detailed remaining management actions and code/diff features are not yet specified.

### R3. Voice input that works for the user

- Accommodate the user's accent without requiring them to change how they naturally speak.
- Handle technical jargon, acronyms, and context much better than the dictation tools they have tried.
- Evaluate accuracy on the user's actual technical voice prompts, not just generic speech benchmarks.
- Reduce the effort of turning spoken intent into a correct prompt.
- Do not claim perfect transcription: the user has not found any existing tool that transcribes their prompts with 100% accuracy.

### R3a. API dictation evaluation

- Paid speech APIs are acceptable; provide a provider abstraction rather than require only local models.
- Support a free local inference option before requiring cloud API keys. Initial CPU baseline is faster-whisper with a predownloaded Whisper English model; assess actual accent/technical-term accuracy before selecting a production default.
- Also support comparing OpenAI transcription and Deepgram using the same consented recordings, with optional vocabulary hints on/off.
- Explicitly show when transcription uploads audio and vocabulary to a paid provider. Keys stay in the Harken server/native backend, never browser JavaScript or browser storage.
- Use T3-style composer-integrated dictation: mic toggle, visible recording/transcribing state, elapsed recording time, Mod+Shift+D toggle, and Escape to discard recording. Keep provider/vocabulary/comparison settings out of the primary composer flow.
- After informed provider consent, stopping dictation transcribes and fills the captured thread's draft; it must never automatically submit an agent prompt. If the selected session changed, retain a reviewable result instead of inserting into the wrong thread.
- Keep recordings/results reviewable and advanced same-clip comparisons available; cloud-paid calls remain explicit and disclosed.
- Initial trial uses user-entered vocabulary only, not automatic upload of session history or project files. Adaptive vocabulary/correction learning remains subsequent work.
- No implementation tests should send real audio to providers or incur transcription charges without a deliberate user action.

### R4. Voice output

- Include read-back of agent responses.
- Dictation and read-back are core cross-client capabilities, including the Windows desktop app, browser, and eventual iPhone client, not optional browser-only extras. Use the same Harken server speech backend and equivalent controls where possible; document actual platform permission/runtime limits and verify each client rather than advertising unsupported parity.
- Provide per-response read-aloud, global Stop, and optional automatic reading of newly completed assistant text; skip code/tool logs by default and never read historical messages on enable/load.
- Prefer local browser voices and expose unavailable voice support explicitly. Do not silently route response text to cloud TTS.

### R4a. Opt-in hands-free loop

- Browser-session opt-in enables local-provider voice-activity detection, automatic utterance transcription into drafts, and exact standalone voice commands: 'submit message', 'discard', and 'stop listening'. No wake phrase is required. 'send it', partial phrases, and commands prefixed with 'Hey Harken' or 'Okay Buddy' do not trigger actions.
- Silence alone ends recording, not agent submission. Only an exact recognized send command may forward the captured same-thread ordinary text draft once through direct-send safeguards, including while working/running; no screenshots, commands, skills, or model changes are voice-sent.
- Pause microphone listening during read-back and resume only while the same hands-free session/thread is still active. Stop/Escape must prevent late callbacks from restarting capture or submitting. Keep the microphone Stop control usable during startup and transcription; clicking it while hands-free is active turns off the whole loop rather than merely ending a clip.
- Do not voice-automate approvals, slash commands, model changes, or context management. Initial continuous mode uses local STT only to avoid surprise repeated paid calls.
- Speech recognition remains fallible; label the mode and current listening/transcribing/speaking state. Do not claim reliable background or locked-phone operation.

### R5. Remote access

- Support access over a VPN to the host running the session.
- Account for browser microphone security requirements if a browser client is selected; a VPN alone does not make plain HTTP a secure browser context.
- A hosted relay is not a confirmed requirement.
- Support mobile-browser access through a VPN-reachable authenticated HTTPS reverse proxy while keeping the Harken server loopback-only. Require an explicit trusted public origin for browser mutations; never infer trust from arbitrary Host/forwarded headers.
- Microphone use requires a trusted secure context and platform permission. TLS deployment, VPN DNS/routing, and real iPhone testing remain environment-specific; no claim of background/locked-phone voice reliability.

### R6. Built-in port forwarding and automatic reconnection

- Current pain point: the user accesses T3 Code through port forwarding in Termius and must manually refresh the forwarding almost every time they use it.
- Harken must manage port forwarding itself rather than require a separately maintained Termius tunnel.
- Automatically refresh or re-establish forwarding when it becomes stale or disconnects, without routine manual intervention.
- Reconnect the GUI to the same underlying session after forwarding is restored; do not start a replacement agent session.
- The first phone client targets iPhone (iOS).
- Native versus browser-based implementation, forwarding protocol, authentication, and reconnect timing remain to be specified.
- iOS background-execution constraints must be accounted for; continuous background tunnel operation is not yet established as feasible.

### R7. Context-focused terminal-to-phone handoff

- The user may work in terminal-based Herdr sessions on a VDI for an entire day, with extensive interaction, before switching to their phone.
- On the phone, provide the context of what they were last working on without requiring them to load or read the entire day's conversation.
- This is a presentation/handoff requirement: preserve the same underlying session and its context rather than clearing, compacting, or replacing it just to simplify the phone view.
- Show recent exchanges on the phone; a generated catch-up summary is not required. The number of exchanges or size of the recent window remains to be specified.
- Phone-originated interactions, including submitted prompts and resulting agent responses, must also appear in the original Herdr pane on the VDI as they happen, not only after switching back to the VDI.
- The Herdr pane must retain the full session history across terminal and phone use; the phone's limited recent-history view must not limit what appears in the pane.
- Whether and how to retrieve older history on demand on the phone remains to be specified.

### R8a. Visible versions and compatibility

- Show web UI, native client when applicable, server, and protocol versions in Settings/About without consuming permanent phone screen space.
- Detect legacy/mismatched server metadata and report actual/unknown versions plus an actionable install/restart instruction. Do not reduce a version mismatch to a generic connection timeout.
- Compatibility is same major/minor release line plus matching protocol; patch versions may differ (for example, 0.4.0 and 0.4.1). Development 0.4.0 is a breaking API change: older UI/server/native release lines are incompatible. Published 0.2.3 artifacts remain old and unmodified; do not imply a 0.4 release is downloadable. Display exact versions even when compatible.
- Fail closed for incompatible/unknown/malformed version or protocol combinations; no mutation should be initiated by an incompatible client. Preserve the distinction between version failure, authentication failure, and SSH failure.

### R8. Windows-first delivery and hosted Apple builds

- Get an app working on Windows 11 first to validate core functionality before moving to iPhone.
- Include project/thread organization, existing-session interaction, and built-in forwarding/reconnection in the Windows prototype.
- iPhone remains the first phone target, but is the second client milestone rather than the first implementation target.
- Use GitHub Actions hosted macOS runners for later Apple/Xcode builds and automated simulator tests; a personal Mac is not a build prerequisite.
- Signed iPhone distribution requires Apple signing/provisioning setup; real-device testing is still required for sleep, VPN, and network recovery.

### R9. Existing VDI sessions are the starting point

- The user starts from an already-running Herdr server and terminal sessions on the VDI; Harken attaches to that existing work.
- Automatic Harken server startup is not required. Do not launch a Harken server, Herdr server, or agent implicitly as part of discovery.
- The GUI must discover running Herdr servers and their Claude sessions on the connected VDI, rather than requiring users to enter each Claude session UUID manually.
- Also discover running Claude Code sessions outside Herdr where possible; distinguish discoverable/readable sessions from those with a supported control path. Plain-terminal attachment remains an unresolved integration capability, not assumed equivalent to Herdr.
- Discovery is limited to sessions accessible to the authenticated user; it does not authorize reading every discovered transcript or sending input. Present selection/access controls and clearly mark unsupported sessions.

### R10a. Coordinated live-session submission

- User approved enabling submission for live sessions without a disposable-session test on 2026-12-14, accepting the current integration's residual races.
- Present this as coordinated control, not atomic safe submission. The user must not type in or replace the same terminal pane during GUI submission.
- Every Harken server startup has coordinated sending available; remove the opt-in sending flag and read-only server mode. Require an explicit `--state-dir` on every startup, including browsing/search-only use: private durable host-local storage outside HOME and temporary cleanup, owned by the server account with mode `0700`, with no implicit default. Reuse it across restarts; losing the journal loses durable duplicate protection. Preserve session authorization, client compatibility, exact session identity checks, blocked/approval/unknown rejection, durable request deduplication, and no automatic resend on uncertainty. Ordinary text and screenshot prompts may be forwarded while working/running; commands, whitelisted skills, and model selection remain idle/done-only and blocked by earlier unconfirmed accepted input.
- Do not interpret this approval as permission for the implementation agent to inject arbitrary test prompts into live sessions, approve tools, change models, interrupt work, or bypass permission prompts.

### R10e. Ambiguous delivery reconciliation

- Current policy supersedes the initial manual-resolution proposal: unconfirmed receipt notifications expire after 30 seconds without retry. An unknown acknowledgment blocks fresh sends for up to that window; expiry releases the pending gate without establishing delivery.
- `accepted`, displayed as Sent to CLI, means transport acknowledgment only, not native queue insertion, transcript observation, execution, or completion. Reconcile acknowledged ordinary inputs in journal order using distinct exact-text transcript records after their saved offsets, skipping already claimed UUIDs and mismatches. Expired acknowledged inputs reserve their own delayed UUIDs without reviving state/notifications; unavailable older baselines reserve one candidate each, not every later identical receipt. Unknown transport outcomes and commands retain first-eligible-record matching. Substrings never count; combined or differently recorded inputs may remain unobserved.
- Expiry is not proof of delivery failure, receipt, or completion, and cannot cancel native buffered input. Keep request IDs/digests; a duplicate UUID never dispatches again, even after restart. There is no manual-resolution dialog or automatic replay.

### R10b. Explicit session clear

- Support exact `/clear` for an attached live Claude session through coordinated mode.
- Typed exact `/clear` sends without an additional confirmation, per the revised user preference. Existing idle/identity/no-retry checks remain; hands-free sending of slash commands stays blocked.
- Do not delete transcript files or Harken's durable submission journal. Preserve historical records where the underlying CLI does so; clearing context is not deleting history.
- `/clear` clears context only in the existing CLI. Keep the Harken thread, number, saved order, draft, and already displayed history stable without user rebinding.
- Track an expected clear-induced conversation-ID transition separately from Harken's thread identity. Preserve pane/terminal validation; unrelated process replacements must not silently inherit the thread. Never replay the clear or a previous prompt.

### R10c. Explicit context compaction

- Support exact argument-free `/compact` in coordinated mode, submitting directly on Send or Enter without an additional Harken confirmation. Use the standard submission request payload, not a confirmation field; whitespace, arguments, and extra lines remain unsupported.
- Preserve source transcript files and submission history. Receipt is not completion; compaction can take time, and the UI must not claim success solely from command delivery.
- Preserve idle/done and identity checks and the barrier for earlier unconfirmed accepted input. Permit at most one dispatch attempt per request UUID, including after restart; do not automatically retry an uncertain compaction command.

### R10d. Direct input and CLI-owned handling (replaces future-turn queue)

- Remove Harken's prompt scheduler and queue API/UI. Forward ordinary text and screenshot prompts once directly to the pinned same CLI, including while working/running. The native CLI owns when/how to process them; Harken does not guarantee separate future turns.
- Do not expose Pause, Resume, Send next, Edit queued, or Continue when disconnected. Harken cannot inspect, cancel, reorder, or confirm the native CLI queue. No background worker drains Harken prompts after disconnect.
- Herdr 0.8.0's working path writes text immediately using bracketed paste and schedules Enter 300 ms later. No intentional interruption or terminal draft clearing is performed. Terminal draft/input races remain; avoid simultaneous terminal typing, pane changes, and other controllers.
- Space inline prompt transport by 500 ms, releasing locks during the wait and rechecking before dispatch, to reduce rapid text/Enter collisions, not guarantee lossless delivery. This is transport spacing, not a future-turn scheduler, turn-completion gate, or queue confirmation.
- Keep commands, whitelisted skills, and model selection idle/done-only and blocked by earlier unconfirmed accepted input. Exact argument-free `/compact` submits directly without an additional Harken confirmation. Unsupported interactive states and identities fail closed.
- Preserve all legacy SQLite queue/attachment items intact, paused and inert, without automatic resend, migration to native input, or deletion. There is no Resume/drain operation.
- Retire authenticated GET/POST `/api/queue` with HTTP 410 Gone and remove native `queue_action`. Require matching 0.4.x UI/server/native components; published 0.2.3 artifacts remain unchanged.
- Preserve durable at-most-once dispatch accounting and exact transcript evidence: distinct records in journal order for acknowledged ordinary input; first-user-only for unknown transport outcomes and commands. Sent to CLI is transport acknowledgment, not natively enqueued/observed/executed. Unconfirmed notifications expire after 30 seconds with no replay; duplicate UUIDs remain non-replayable across restart.
- Provide best-effort display-only pairing for buffered prompts using exact transcript text/whole-record paste wrappers or known receipt UUIDs. Prefer ambiguity over guessing; repeated sends require distinct matching records. Associate following assistant updates with their transcript prompt or shared consecutive-prompt group as background metadata only, without visible matching footnotes/reply-link rows, claiming execution/completion, or changing receipt decisions, read-aloud opt-in, drafts, or forwarding behavior.

### R10. Selectable CLI and model

- Support selectable coding CLIs, including Claude Code and Codex, with an extensible provider/adapter boundary for others.
- Provide CLI and model selectors in the style of T3 Code rather than inventing a different interaction pattern.
- Populate model choices from the selected CLI's supported/configured capabilities where available; do not assume every CLI supports every model or hard-code a universal model list.
- For an attached running session, display its actual CLI and current model when verifiable. Show unknown/unavailable explicitly rather than a guessed default.
- Selecting another CLI must not silently replace, restart, or fork the attached session. Distinguish selecting an existing session from starting a new one; new-session launch behavior remains to be specified.
- Model switching is required, not just display: selecting a supported model must change the model used by subsequent turns of the same running session without restarting or forking it.
- Distinguish the requested/configured model from the last response's reported model. Show pending, confirmed, failed, and unverified changes explicitly; do not label a request confirmed merely because input was delivered.
- Discover switchable models per CLI and configured provider; transcript model IDs alone are not a supported-model catalog.
- Implement a dedicated validated model-change operation, not arbitrary slash-command submission. Prefer structured CLI control. Any coordinated terminal-command fallback must retain the live-mode acknowledgment, identity and idle/done checks, the barrier for earlier unconfirmed accepted input, durable no-retry tracking, and explicit residual draft/input-race warning. Do not operate while approval/menu/busy state is present.
- Verify each CLI's switching semantics before enabling it. Changing the GUI selection alone must never imply the running model changed.
- Evaluate reuse of T3 Code's components, interaction patterns, and provider integrations with license/version checks before implementing equivalents. Reuse must preserve Harken's same-live-session and terminal-history requirements.
- This expands the earlier Claude-only scope. It does not establish that Codex discovery, transcript access, or safe control is already implemented.

## 3. Proposed behavior, not yet approved

### P1. Context-aware voice pipeline

- Provide relevant project vocabulary to the speech recognizer when supported.
- Use the selected session's context to propose corrections for ambiguous technical terms.
- Preserve the raw transcript separately from any context-assisted rewrite.
- Highlight proposed corrections and allow review before sending.
- Support fast corrections, including spelling a term or replacing a phrase without repeating the full prompt.
- Learn from accepted corrections, with vocabulary scoped appropriately to a project or user.

### P2. Protect intent

- Never silently reinterpret negations, numbers, paths, command flags, or action boundaries.
- Distinguish a faithful transcription from a suggested rewrite.
- Do not automatically submit a voice prompt merely because transcription has completed.
- Do not treat a fluent rewrite as proof that the user's meaning was preserved.

### P3. Session UI

- List available sessions and clearly identify their host, project, and live state where discoverable.
- Render structured conversation messages and tool activity.
- Offer terminal access or a clear fallback for interactions that cannot be represented safely in the GUI.
- Keep the GUI synchronized when the user interacts through the original terminal.

### P4. Read-back defaults

- Start with a read-aloud button on each final assistant response.
- Optionally read new final responses automatically for the selected session.
- Avoid speaking streamed fragments, tool logs, and code blocks by default.
- Provide stop and mute controls.

## 4. Integration questions to resolve

- Windows 11 is the first app target, followed by iPhone. Which additional host operating systems must be supported beyond the current VDI?
- Which desktop implementation best meets the Windows-first requirements while preserving a reusable host protocol for iPhone?
- How will Harken discover sessions and associate each live process or terminal with its transcript?
- What access is available for sessions launched outside Herdr, including plain terminals and other multiplexers?
- What is the input/control interface for an already-running session? Transcript access alone does not establish an interactive control channel.
- What happens after /clear, resume, compaction, terminal disconnect, or process restart?
- How are approvals and interactive questions represented without answering the wrong prompt?
- How should simultaneous terminal and GUI input behave?
- Are multiple hosts and multiple connected clients needed in the first release?
- What authentication and transport protections are required?
- May audio, transcripts, or project context be sent to cloud providers? Which providers are acceptable?
- What may be stored, where, and for how long? Include audio, transcripts, correction history, and credentials.
- Does 'lightweight' primarily mean low CPU/RAM, simple setup, minimal UI, minimal workflow disruption, or all of these?
- Which T3 Code features should be retained, and which made it feel heavyweight?
- Which additional requirements motivated building Harken instead of adopting Ovis?

## 5. Proposed validation before a full build

### Voice feasibility

- Assemble a consented sample set of the user's real technical prompts, with corrected reference text.
- Include acronyms, names, paths, flags, numbers, negations, and mixed technical language.
- Compare raw speech recognition with vocabulary hints and context-assisted correction.
- Measure correction time, editing effort, meaning-changing errors, and latency, not just fluent-looking output.
- Agree on acceptance thresholds after establishing the baseline.

### Same-session feasibility

- Attach to an existing session without starting a second agent.
- Observe terminal-originated messages in Harken and Harken-originated messages in the same session.
- Verify identity and behavior across session lifecycle changes.
- Demonstrate safe behavior for unsupported interactive states and simultaneous input.
- Verify VPN access and, if browser-based, microphone access under the chosen deployment method.

## 6. Not committed for the first release

- A replacement terminal multiplexer or agent runtime.
- A full IDE or a complete T3 Code clone.
- Arbitrary CLI support beyond the initial Claude Code/Codex targets; additional adapters are capability-dependent.
- Hosted relay infrastructure or public internet exposure.
- Fully hands-free operation or automatic voice-prompt submission.
- Any particular speech provider, frontend framework, or session bridge implementation.

## 7. Next requirements pass

Collect the remaining workflow requirements before choosing architecture or estimating implementation effort. Prioritize the user's actual pain points; do not assume that adding dictation and read-aloud to an existing UI is sufficient.
