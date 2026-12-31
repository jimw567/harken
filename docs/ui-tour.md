# Harken UI Tour

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

This guide describes Harken 0.5.0. Its screenshots were
generated from the 0.4.0 browser UI with synthetic fixtures on
December 23, 2026. The PR screenshots show the earlier layout; the Next Step
column and filters described below are new in 0.5.0. Current behavior requires
matching 0.5.x UI/server/native components.

The images use synthetic sessions, conversation text, model labels, and a
generated example image. No real prompts, credentials, internal hostnames,
private QR codes, or live screenshots are used. Phone images are desktop Chromium
at a phone-sized viewport, not iPhone Safari screenshots or evidence of
real-device audio/network validation.

## Desktop Conversation

Numbered, searchable threads stay beside the conversation. Responses support
Markdown, code, links, timestamps, and per-response Read aloud controls. The
composer grows when a draft needs more room. Sidebar status can include a compact
background-shell count: `idle1`, `done1`, `working2`, `quiet1`, or `blocked1`. No suffix
means no current count is available, not proof that every background job ended.
This is a best-effort Claude CLI footer hint, separate from the unread-response
dot, and never changes input, voice, or music readiness. Hover/accessibility text
explains the number. Codex background-shell counts are not currently available.

With optional native scheduler hooks, an idle/done Claude thread shows `looping`
while its exact owning session last reported pending work. Working/blocked still
take precedence; after execution it returns to looping. Thirty seconds expires
verification, not the label: older/read-failed observations say "Last known
active; current scheduler status is unverified" in hover/accessibility details.
Only an explicit scheduler removal/empty observation or owning-lifetime reset
clears the indication. Unobserved cancellation can therefore remain last-known;
this is not continuous live verification. Unread/readiness stay unchanged. See
[Last-Known Loop Status](loop-status.md) for setup and limits.

Hover over a thread or its project badge to find its Herdr server and pane
(for example, `main:p2`). The pane comes from Herdr, not the sidebar number.
If the pane is unavailable, the tooltip shows just the server for the location.

Project badges keep their original thin solid border, compact shape, background
and colored initials. Sixteen bright colors are allocated without duplicate slots
in private server state, keyed by the final displayed badge abbreviation. The
server resolves the existing basename/word initials once, delivers `project_badge`,
and uses that exact result for allocation and display. For example, multiple
`llama.cpp` paths all display `LC` and share one color/slot; `XM` and `VF` use
different slots. Server name, thread number, title, path count and filters never
repaint a key. Initial new keys are sorted before assignment; later keys take unused
slots. Assignments are shared across clients and survive restart/reload with the
same state directory. Full workspace paths remain in hover/accessibility metadata.

Slots remain reserved when a key disappears. Sixteen previously assigned badge
keys exhaust this palette: additional keys use a neutral capacity fallback, never
a silent repeated color. Legacy path-color rows remain intact; migration merges
equal resolved keys, retaining their lowest original slot, and frees redundant
path slots for other keys. The first eight slot colors remain unchanged. Missing
or invalid metadata stays neutral. Original 1px solid styling is unchanged. The
updated shared allocator requires manual server restart and client reload.

On the unchanged dark badge surface `#303037`, the 16-color palette is
`#ccbb44`, `#ff44ff`, `#00ffff`, `#00aaaa`, `#77ff00`, `#ffffaa`, `#ddaaff`,
`#ff6677`, `#66aa00`, `#11dd99`, `#4499ff`, `#ee77cc`, `#aaeeaa`, `#77cccc`,
`#ff7700`, `#aadd11`. All clear 4.51:1 normal-text contrast. More colors reduce
perceptual separation: all-pairs OKLab distance x100 is at least 9.7 in normal
vision, 5.3 in protan/deutan simulation and 2.1 in tritan simulation. Thus different
hex colors are not necessarily easily distinguishable for every pair or viewer. This bright tiny-text palette
intentionally exceeds the dimmer lightness band used for large dark chart fills,
so it does not pass that full chart-palette validator unchanged. These are measured
tradeoffs, not universal colorblind-safety claims. Initials, full-path accessible
identity, hover text, thread names and project search remain necessary. Browser
forced-colors behavior is preserved. No patterns, thicker edges or shadows added.

Research references: [Colorcet/Glasbey](https://colorcet.holoviz.org/user_guide/Categorical.html),
[Glasbey palette extension](https://glasbey.readthedocs.io/en/latest/extending_palettes.html),
and [color-vision limitations](https://glasbey.readthedocs.io/en/latest/color_vision_deficiency.html).

An observed Harken Review/Re-review action keeps its exact saved prompt across
supported CLI compaction boundaries, including after a fresh reload, when the
original turn and matching private receipt remain within the bounded read window.
A transport wrapper is hidden for display; it grants no action permission.
Manual pasted examples do not become native actions. Review buttons still need
the strict final footer and current mapped ownership/head checks; a footer-less
old review remains without buttons. See [History Retention](history-retention.md).

Completed Claude answers can have one small, muted status line below the text,
without a box: actual input-context token count, native context percentage, and
estimated cumulative session cost. Model name and cache warm/cold state are not
shown; missing fields are omitted and metadata with no displayed fields creates no line.
Status is excluded from readback. Complete saved response usage supplies the
input count (uncached plus cache reads/writes, excluding output); other metrics
need the optional public native status-line adapter, with exact response matching
and immutable snapshots. No private skill is required and no
existing terminal status line is replaced automatically. See [Response Status](response-status.md).

Choose **Files** in the conversation header to browse read-only folders and
ordinary UTF-8 files within the selected project's verified root, including files
not referenced in a response or PR. Project root/Up/Containing folder/Refresh
stay within that project; sensitive or hidden entries and symlinks are excluded,
and binary/oversized files are refused. Working-tree files show a content hash,
not a commit or proof of review. Browsing makes no agent prompts or edits.
Complete `.md` project files have a Source (default) / Preview toggle using only
the loaded text. Links are inert, images show alt text, raw HTML is literal, and
Copy always copies exact source. Preview has smaller safety/render limits and
falls back to Source without fetching resources or additional files.

Code blocks have **Expand** beside Copy. Verified producer-supplied file/line
references open commit-pinned source with highlighting, line numbers, Go to line,
and Copy. The temporary viewer takes the PR panel's space on desktop and fills
the screen on phones. Close restores the conversation or PR panel, keeping the
draft and conversation position. Full supplied files are navigable; partial
ranges are labeled explicitly. Unverified references remain plain text. See
[Code and File Viewer](code-viewer.md) for the optional producer handoff.

![Synthetic desktop conversation with flat numbered threads](images/desktop-conversation.png)

The same live CLI session remains in control. Harken does not start a replacement
agent or copy the conversation into a new runtime. Every server starts with
coordinated sending available and requires an explicit private durable
`--state-dir` outside HOME. There is no read-only server mode. A Connected label
in an illustration represents the synthetic fixture, not a live coding session.

## Closing Windows

Generic dismiss buttons say **Close** in desktop and phone windows. **Esc**
closes only the topmost eligible window or child view, not every layer beneath
it. Closing the temporary code viewer restores its prior conversation/PR view;
closing a picker cancels selection rather than applying the highlighted choice.
Held Esc does not drain a stack of windows. Drafts, images, pending confirmations
and existing cleanup/focus rules remain intact. Destructive/reconciliation choices
and request-level Cancel keep their explicit labels. Native browser confirmation
and file-picker windows retain platform controls. Voice cancellation is the Esc
fallback only when no application window owns it.

## Settings Workspace

Open Settings for a T3-inspired workspace. The phone composer's `+` More button
also links to Settings and secondary input actions.
Desktop uses a section sidebar and a workspace up to 980 x 720 pixels. Phone
Settings fills the screen, with a horizontally scrollable section bar. The
organization is T3-inspired; pixel-exact T3 parity has not been verified.

| Section | Controls and information |
| --- | --- |
| General | Send shortcut and Copy on select |
| Appearance | Conversation width, font, and font size |
| Voice | Provider, vocabulary, consent, transcription results/comparison, auto-read, and readback Stop |
| Session | Auto/pinned thread name, secondary Stop agent, and personal skill policy |
| Connection | Browser token replacement; desktop SSH connection guidance |
| Data connectors | Snapshot configuration status and handoff help only |
| Shortcuts | Keyboard shortcut reference |
| About | UI, native client when present, server, and protocol versions |

**Copy on select** defaults on when this browser/profile has no saved choice.
Existing saved on/off choices remain unchanged; loading the new default does not
rewrite preferences. Settings > General can turn it off. Preferences are local
to the viewing browser/profile, not an OS setting or server-wide migration.
Selecting text entirely inside the conversation attempts to copy it on mouse or
touch release (or keyboard selection); drafts and text outside that view do not.
Clipboard permission/gesture restrictions may block automatic copying.

On iPhone Safari this is best-effort, not guaranteed: native long-press selection
and handle adjustments may not deliver a usable page event/activation, and each
handle release can attempt to copy an intermediate selection. If that is
disruptive, disable Copy on select and use iOS's native **Copy** menu after the
final selection. Safari's asynchronous clipboard path requires HTTPS and transient
user activation; the legacy copy fallback is not a guarantee. These limitations
are based on source/browser contracts, not a physical iPhone validation.

Desktop and phones keep the CLI/model picker, microphone, hands-free, and
Send/Stop beside the draft. The phone composer's `+` More menu provides image
selection and links to Settings sections. Settings does not replace the live
session or discard its draft.

## Reporting a Test Result

End the assistant's test step with a separate final paragraph: `Reply **PASS** or **FAIL**.`
or `Reply PASS or FAIL.` Leave a blank line before it. When the latest step is
current and the thread is ready, tap **PASS** or **FAIL** to send just that word
immediately. This leaves any draft and screenshot in the composer. You can also
reply manually. Quoted examples, code blocks and earlier steps are not controls.

## Copy and Paste Screenshots

1. Copy a screenshot to your clipboard.
2. Focus the composer and press Ctrl+V or Cmd+V.
3. Review the thumbnail and add a prompt.
4. Click Send, or Remove the preview to discard the draft image.

![Generated example image pasted into the composer](images/screenshot-paste.png)

The image stays in the browser until Send. Ordinary prompts and screenshot file
references are forwarded once directly to the same CLI even while working/running;
the native CLI decides when to process them. There is no Harken future-turn
scheduler or queue control. PNG/JPEG, one image, 5 MiB and 16 megapixels maximum. Image file
selection is also available directly in the desktop composer and under
Settings > Session on phones. Clipboard screenshot paste remains in the composer
on both layouts. The CLI receives a private host-file reference, not a native
inline attachment. Agent file/vision support and normal permissions still apply.
See [Screenshot Pasting](screenshots.md).

## Direct Input, Not a Harken Queue

There are no Pause/Resume, Send next, Edit queued, or Continue when disconnected
controls. Harken cannot inspect, cancel, reorder, or confirm native buffered input.
Herdr 0.8.0 immediately writes bracketed-paste text and schedules Enter 300 ms
later. Harken spaces inline transport by 500 ms under lock, not by future turns.
No intentional interruption or draft clearing occurs, but avoid concurrent terminal
typing and other controllers because the terminal draft race remains.

`accepted`, shown as **Sent to CLI**, is only transport acknowledgment, not native
enqueue, observation, or execution. Ordinary receipt needs exact first-user
transcript evidence; several buffered inputs can remain unobserved. Notifications
expire after 30 seconds without replay, and unknown acknowledgment blocks fresh
sends for up to that window. Duplicate UUIDs never replay even after restart.
Commands, whitelisted skills, and model selection require idle/done with no earlier
unconfirmed accepted input; exact argument-free `/compact` submits directly
without an additional Harken confirmation. Legacy SQLite queue/attachment items
stay intact, paused and inert with no automatic resend, migration, or deletion. See [CLI-owned handling](queue.md).

## Automatic and Pinned Thread Names

Threads default to **Auto**. A new temporary Herdr title replaces the native
terminal title. A later native title change takes over even before the temporary
title expires. Clearing or expiring the temporary title restores the current
native title. Status changes and unchanged polls do not affect the choice.

Harken compares title values on thread refresh, not timestamps. A
temporary title already present when a thread is first seen, including after a
server restart, is used until it clears or the native title changes. It may be
outdated if the tool that set it does not clear it. A new session in the same
pane keeps its native title instead. When both change in one refresh, their
order is unknown and the native title wins. When neither
live title is available, Claude sessions can fall back to saved session metadata.
Harken does not generate titles or make additional model calls.

To keep Claude Code's automatic topic title even after using `/rename` or
`--name`, set `"terminalTitleFromRename": false` in your Claude Code settings.
This supported setting leaves saved names available to `/resume` and the native
session picker. Harken never edits those settings or removes existing names.
See the [Claude Code settings reference](https://code.claude.com/docs/en/settings-reference#terminaltitlefromrename).

For a fixed Harken label, open **Settings > Session > Thread name**, choose
**Pinned**, enter up to 120 UTF-8 bytes of printable text, and select **Save name**.
Choose **Auto** and save to follow automatic title changes again. Preferences are shared
through the same server's private state directory and survive Harken restarts;
they do not rename native sessions, send prompts, clear unread state, or change
thread IDs, numbers, order, history, drafts, or routing. A changed session binding
(including an adopted `/clear`) discards the old pin. Concurrent edits require
**Reload name**, not an automatic retry. Older servers omit these controls.

## Find a Thread by Number or Name

Press Ctrl/Cmd+Shift+K, then type a thread number or
search by title/project/server. Desktop also supports Ctrl/Cmd+K.

![Thread switcher with a synthetic numbered match](images/thread-switcher.png)

For recent threads, desktop Ctrl+Tab toggles the last thread; hold Ctrl to cycle,
then release to select. Ctrl+Shift+Tab reverses. Alt+Q / Alt+Shift+Q provide the
same interaction in browser and desktop when the OS delivers the keys. See
[Keyboard Shortcuts](keybindings.md).

## Phone Conversation and Navigation

The phone layout keeps the CLI/model picker, microphone, hands-free, and Send/Stop
beside the draft. The `+` More button opens image selection and links to Session,
Voice, and general Settings. Session holds Stop agent and skill policy; Voice
holds provider/readback configuration. Tap Threads to open the numbered
navigation drawer. On iPhone, an accepted PR-panel action closes the panel and
returns to the conversation without focusing the keyboard. Canceled, rejected,
or unconfirmed actions leave it open. Forwarding a prompt does not mean the PR
action has completed. Desktop and other browser layouts keep their existing panel
behavior.

**Review** shows the review status. **Next Step** shows what the producer
recommends for you, not a button to perform it. Use **All**, **Needs Me**,
**Mine** or **Reviewing** to filter the same snapshot. Drafts have no actions.
Hover or expand **Next Step** for Created, My Review history and other steps.
A dash means no current recommendation was supplied, not that work is done. Keyboard users
can focus the disclosure and press Enter/Space. Explicit timestamps, including
`Last reviewed ... UTC`, display in the viewing device's local timezone in both
tooltips and expanded details. Full timestamp Created/Updated labels do too;
partial date labels stay unchanged because their timezone is unknown. Receipt
candidate timestamps also use device-local time. Stored values and comparisons
are never changed. Raw conversation text and code are not rewritten.
The producer owns round, request,
thread-count and last-review meanings; Harken never derives them from the label.
Opening details sends no action.

A producer-verified approval with no follow-ups is green; an approval with
non-blocking follow-ups is yellow. The short qualifier distinguishes the cases
without color alone. Hover or click/tap/keyboard-open the Review label for the
producer's summary. Missing original evidence stays unclassified, not green;
stale/incomplete snapshots show no approval color. Awaiting re-review keeps its
existing label. An independent yellow left border still marks a Review update.
These are display hints only: approval and merge checks are unchanged.

Recognized review action rows stay on their original retained result through
chat and loop updates. If the result is superseded or its origin cannot be
verified, the row explains that state and its PR actions remain disabled. Snapshot
failures, changed heads, ownership changes and terminal PR state also explain
disabled controls. Temporary snapshot failures retry automatically without
sending an action. **Show newer result** navigates to a newer retained assessment.

Hover over an enabled PR action for the full request and its limits. The
confirmation shows the action, exact PR URL and relevant target details, not
the whole prompt. It opens at the top even if you scrolled through the previous
one. Confirmations appear just above the action button
when room permits. With insufficient space,
they flip below the button or stay within the visible viewport. The dialog
repositions with scrolling/keyboard/viewport changes, and scrolls long consent
text while keeping **Cancel** and **Confirm** reachable, stacking the buttons
when zoom leaves a narrow visible area. Cancel is focused first;
Escape/backdrop dismissal sends nothing. Normal refreshes do not change what was
confirmed, and changed action, thread, connection, head or snapshot context
invalidates consent. Confirmation still forwards only the scoped prompt; it does
not prove the requested external operation completed. Drafts remain unchanged.
Generated requests that authorize edits or external actions stay in conversation
history and out of the composer's Up/Down recall list. Use the current PR
controls for a new request. **Resolve conversations** forwards
no commit hash. The CLI checks each conversation against the live PR when it runs.

![Synthetic phone-width browser conversation](images/mobile-conversation.png)

![Synthetic phone-width browser Threads drawer](images/mobile-threads.png)

Remote browser access supports either SSH forwarding with no certificate or a
direct, trusted HTTPS endpoint on a reachable private LAN/VPN. HTTPS does not
disable token authentication. See [Remote Browser Access](mobile-browser.md).

## Replace a Connection Token

Routine server restarts with the same state directory reuse the persistent
token; running clients retain their credential and can reconnect without a new
one. After explicit `--rotate-token` startup, open Settings > Connection, paste
the new token, and click Reconnect beside the field. The first startup of this
implementation creates a persistent token instead of retaining an old ephemeral
one, requiring one-time pairing. Default startup prints the client URL and socket without credentials;
`--show-token`, `--qr`, and `--qr-file` explicitly provide private pairing output.
See [pairing and reconnecting](mobile-browser.md#private-urls-qr-codes-and-reconnecting).
The password field is intentionally empty in this screenshot; no usable
credential is included.

![Connection settings with empty token field and inline Reconnect button](images/connection-settings.png)

Only a server token rejection offers Update token in the conversation. Connection
loss instead shows a persistent retry notice. Reconnect reloads the same tab:
saved text drafts and selection remain, but unsent image previews and page-only
history are cleared. The native desktop app uses its own SSH connection form.

## Voice Controls

In Settings > Voice, check where dictation and readback run, review privacy
and billing details, and select your providers. The composer microphone
records into your draft and never sends ordinary dictation automatically. Its
Stop control can cancel microphone startup or transcription, and stops the whole
hands-free loop when that mode is enabled.

![Synthetic Voice settings with local provider and page-local auto-read option](images/voice-settings.png)

Hands-free requires a local provider or an explicit opt-in to gateway
transcription. Gateway readback requires a separate opt-in. Review your draft, then
say exactly `over and out`. Enable it from the composer on desktop or phones. Say `discard` to clear the draft, `pause listening` to mute until the next reply, or `stop listening`
to turn the mode off. No wake phrase is required. Auto-read starts off after
a page refresh; hands-free enables it only temporarily. Capture pauses while
transcribing, while the CLI is working, and during readback. Local speech says
**Draft ready** after transcription: add more or say `over and out`.
**Ready for prompt** is spoken after CLI/readback finishes. **Over and out** is
spoken once for **Sent to CLI** after a matching voice-send acknowledgment, not
processing completion; rejected/uncertain sends stay silent. The mic
stays muted until the cue ends; if audio is unavailable,
the visible readiness state is the fallback. The readiness line stays beside the
composer; voice turns are not queued ahead. Real speech can be misrecognized. See [Dictation](dictation.md), [Hands-free](handsfree.md), and
[Voice Platforms](voice-platforms.md).

## Waiting Music and Playlists

Open **Settings > Voice** and scroll to **Waiting music**. Choose songs from this
device, then enable waiting music. Playback follows the selected thread's fresh
working state and yields to microphone use, speech and attention. An explicit
upload stores selected songs in the private server library; choosing a file
alone does not upload it. Named playlists and saved preferences can be restored
on other devices authorized for the same server. Browsers may require a Play tap.

![Synthetic server-library and waiting-music controls](images/waiting-music.png)

The example song is generated silence; capture never starts playback, records
a microphone, uploads a file or contacts a music service. There is no bundled
music catalog or guarantee of playback while a phone is locked. See
[Voice Platforms](voice-platforms.md#waiting-music-and-named-playlists).

## Stop Agent Work

While an agent is working and the composer is empty, Send becomes a square Stop
agent button. With a draft or image, Send remains available; Settings > Session >
Stop agent provides the secondary action on all clients and preserves the draft
and screenshot preview. It requests one Escape in the verified target pane with
a per-session cooldown and no retry. It does not undo work, guarantee cancellation, or promise to cancel
native buffered input; keyboard Escape remains local to voice/dialog controls.
See [Commands](commands.md#stop-agent).

## Project Pull Requests

When a private inbox is configured, use the project-data header button for the
selected project's PRs. An optional multi-repository mapping shows separate
repository sections in the same list, each with its own source freshness and exact
PR links. Counts include all delivered sections; actions and update acknowledgments
remain bound to the selected row's repository, even when PR numbers overlap.
The external producer chooses included repositories/authors, not Harken.
Desktop app and web layouts split the area after the
sidebar evenly between chat and the resizable data pane. Reset width beside Close
restores that equal split after manual resizing. The desktop panel's open/closed
state is one UI-wide preference, not per thread or project, and survives browser
refresh. Switching projects keeps it open but clears old content and reads the
new project's fresh snapshot. Only the boolean is remembered; no PR data or action
context is persisted. Storage denial falls back to in-page behavior. Desktop
restoration waits for a verified connection; phone full-screen views still require
an explicit opening after reload, and accepted iPhone actions return to chat.
The entire table fits the pane;
values wrap fully, including Review and Next Step. Each PR's actions
occupy their own full-width row below its data. Phones open a
full-screen scrolling project view, in portrait or landscape. Each card shows
the same columns and applicable direct action buttons with full labels that wrap as
needed. Your PRs show Show comments, Address comments, Commit & push, Request
re-review, optional conversation cleanup, and Merge last; other
PRs show Review, Re-review, conditional Resolve conflicts, Post comments,
Approve, then Merge. A muted gray mark means
that action was forwarded, not proof the CLI finished it; eligible actions remain
clickable and external actions still require confirmation. Unknown ownership leaves
ownership-dependent actions disabled until the producer supplies metadata.
Merge appears last regardless of authorship. It requires a fresh, complete
OPEN snapshot, matching head and target evidence, no known conflict, and a
current eligible report with supported normal merge authority. Expand the
merge status to see the producer's reasons when available. Its separate popup
names the PR URL, source head and target branch. The PR skill must match both
pins during preparation and submission and verify live permissions, approvals,
required checks and branch policy before one real merge.
It does not bypass protections, queue a merge, enable auto-merge, or notify.
The repository may automatically delete the source branch after a successful
merge; Harken never requests a separate branch deletion.
Harken only forwards the request; a sent mark is not a merge receipt.
New PR summaries end with bold **Status:** and **Next:** labels on separate
paragraphs, keeping the next step visibly below the status. Historical plain-label
completions remain compatible; display normalization never changes raw history.
Recognized review actions stay with their saved result while you discuss other
topics. Newer work on the same PR supersedes older controls, and posting/approval
attempts retire the earlier action context instead of inviting duplicate writes.
Each result still needs a fresh exact-head/ownership/session check and separate
external-write confirmation. An interleaved old result whose originating request
cannot be verified may hide valid metadata, but its actions stay disabled.
Button titles and assistive technology explain why without adding a banner.
Show comments summarizes feedback on your own PR without writes; Address comments
requests focused local source/test edits, not a commit, push, reply, or resolution.
When supplied by the producer, **Recently merged PRs (last 3 days)** appears
below its repository's active work. It includes only PRs previously delivered
through that exact project's panel, not all repository merges. Entries show link,
title, author, base and merge time; they have no action buttons or update marks
and do not increase the open-PR count. Entries expire after 72 hours even when
cached data is shown. Missing legacy history creates no inferred list.
There is no Actions menu or pagination. Text wraps without clipping,
and Close stays available while scrolling through long lists. Close returns
to the conversation with its draft intact. Settings > Data connectors is setup
and handoff help only. Refreshing reads delivered data, never starts a collector
or contacts a forge. No dashboard is inserted in the
conversation. See [Project Data Connectors](connectors.md).

![Synthetic desktop project PR panel with direct action buttons](images/project-prs.png)

![Synthetic phone-width project PR panel](images/mobile-project-prs.png)

The example PRs, authors, statuses and `forge.example` links are synthetic.
Buttons forward prompts to the selected CLI; the pictured status and a successful
forward do not establish that a review, push or approval has completed. External
writes require their own confirmation and the CLI's available skills/tools.

## Screenshot Provenance

The 0.4.0 images were generated by `tests/docs-screenshots.cjs`, which serves repository UI
files locally, intercepts every API response, rejects mutations and external
requests, verifies the token field is empty, and captures only synthetic data.
The example pasted image is drawn in memory. PNGs contain no EXIF/comment data.
The screenshots are documentation illustrations, not fabricated production
records, user endorsements, or real-device test results.

To regenerate without overwriting existing images, choose a fresh scratch output
folder and set `SCREENSHOT_DIR` and `DOCS_CAPTURE_REPORT_DIR`. Use Playwright and
Chrome as for the other UI tests. Review the captures before replacing images.
