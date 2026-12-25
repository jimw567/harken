# Harken UI Tour

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

This guide describes the 0.4.0 Beta release candidate. Its screenshots were
regenerated from the matching 0.4.0 browser UI with synthetic fixtures on
December 23, 2026, including the current Settings, PR panel and waiting music.
The published 0.2.3 packages remain unchanged; current behavior requires
matching 0.4.x UI/server/native components. Release preparation does not mean
new installers have been published.

The images use synthetic sessions, conversation text, model labels, and a
generated example image. No real prompts, credentials, internal hostnames,
private QR codes, or live screenshots are used. Phone images are desktop Chromium
at a phone-sized viewport, not iPhone Safari screenshots or evidence of
real-device audio/network validation.

## Desktop Conversation

Numbered, searchable threads stay beside the conversation. Responses support
Markdown, code, links, timestamps, and per-response Read aloud controls. The
composer grows when a draft needs more room. Sidebar status can include a compact
background-shell count: `idle1`, `working2`, `quiet1`, or `blocked1`. No suffix
means no current count is available, not proof that every background job ended.
This is a best-effort Claude CLI footer hint, separate from the unread-response
dot, and never changes input, voice, or music readiness. Hover/accessibility text
explains the number. Codex background-shell counts are not currently available.

Completed Claude answers can have one small, muted status line below the text,
without a box: actual input-context token count, native context percentage, and
estimated cumulative session cost. Model name and cache warm/cold state are not
shown; missing fields are omitted and metadata with no displayed fields creates no line.
Status is excluded from readback. Complete saved response usage supplies the
input count (uncached plus cache reads/writes, excluding output); other metrics
need the optional public native status-line adapter, with exact response matching
and immutable snapshots. No private skill is required and no
existing terminal status line is replaced automatically. See [Response Status](response-status.md).

Code blocks have **Expand** beside Copy. Verified producer-supplied file/line
references open commit-pinned source with highlighting, line numbers, Go to line,
and Copy. The temporary viewer takes the PR panel's space on desktop and fills
the screen on phones. Back restores the conversation or PR panel, keeping the
draft and conversation position. Full supplied files are navigable; partial
ranges are labeled explicitly. Unverified references remain plain text. See
[Code and File Viewer](code-viewer.md) for the optional producer handoff.

![Synthetic desktop conversation with flat numbered threads](images/desktop-conversation.png)

The same live CLI session remains in control. Harken does not start a replacement
agent or copy the conversation into a new runtime. Every server starts with
coordinated sending available and requires an explicit private durable
`--state-dir` outside HOME. There is no read-only server mode. A Connected label
in an illustration represents the synthetic fixture, not a live coding session.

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

Desktop and phones keep the CLI/model picker, microphone, hands-free, and
Send/Stop beside the draft. The phone composer's `+` More menu provides image
selection and links to Settings sections. Settings does not replace the live
session or discard its draft.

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

Threads default to **Auto**, following the current native terminal title delivered
by Herdr. Harken does not generate titles or make additional model calls. Native
CLI title updates follow that CLI's own timing; Harken shows them on its normal
thread refresh. When no live Claude title is available, saved session metadata
is a fallback, not a promise of a continuously updating topic. Codex titles follow
its available native title; Harken does not add a separate title generator.

To keep Claude Code's automatic topic title even after using `/rename` or
`--name`, set `"terminalTitleFromRename": false` in your Claude Code settings.
This supported setting leaves saved names available to `/resume` and the native
session picker. Harken never edits those settings or removes existing names.
See the [Claude Code settings reference](https://code.claude.com/docs/en/settings-reference#terminaltitlefromrename).

For a fixed Harken label, open **Settings > Session > Thread name**, choose
**Pinned**, enter up to 120 UTF-8 bytes of printable text, and select **Save name**.
Choose **Auto** and save to follow the native title again. Preferences are shared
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
one, requiring one-time pairing. Default startup prints only the base URL;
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

Select a configured speech provider in Settings > Voice. The composer microphone
records into your draft and never sends ordinary dictation automatically. Its
Stop control can cancel microphone startup or transcription, and stops the whole
hands-free loop when that mode is enabled.

![Synthetic Voice settings with local provider and page-local auto-read option](images/voice-settings.png)

Hands-free is explicitly enabled and local-provider only. Review your draft, then
say exactly `over and out`. Enable it from the composer on desktop or phones. Say `discard` to clear the draft or `stop listening`
to turn the mode off. No wake phrase is required. Auto-read starts off after
refresh/reconnect; hands-free enables it only temporarily. Capture pauses while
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
selected project's PRs. Desktop app and web layouts split the area after the
sidebar evenly between chat and the resizable data pane. Reset width beside Close
restores that equal split after manual resizing. The entire table fits the pane;
values wrap fully, including Review and My Review statuses. Each PR's actions
occupy their own full-width row below its data. Phones open a
full-screen scrolling project view, in portrait or landscape. Each card shows
all delivered fields and direct action buttons with full labels that wrap as
needed. Your PRs show Show comments, Address comments, and Commit & push; other
PRs show Review, Re-review, Approve, and Post comments. Unknown ownership leaves
ownership-dependent actions disabled until the producer supplies metadata.
Show comments summarizes feedback on your own PR without writes; Address comments
requests focused local source/test edits, not a commit, push, reply, or resolution.
There is no
Details toggle, Actions menu, or pagination. Text wraps without hiding metadata,
and Back stays available while scrolling through long lists. Back returns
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

The 0.4.0 candidate images were generated by `tests/docs-screenshots.cjs`, which serves repository UI
files locally, intercepts every API response, rejects mutations and external
requests, verifies the token field is empty, and captures only synthetic data.
The example pasted image is drawn in memory. PNGs contain no EXIF/comment data.
The screenshots are documentation illustrations, not fabricated production
records, user endorsements, or real-device test results.

To regenerate without overwriting existing images, choose a fresh scratch output
folder and set `SCREENSHOT_DIR` and `DOCS_CAPTURE_REPORT_DIR`. Use Playwright and
Chrome as for the other UI tests. Review the captures before replacing images.
