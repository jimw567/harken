# Hands-free browser MVP

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Open Settings > Voice and select a configured local transcription provider.
Click Start hands-free in the composer on desktop or phones. The phone composer
keeps the CLI/model picker, microphone, hands-free, and Send/Stop directly visible;
the `+` More button opens secondary actions and Settings links. Browser microphone permission
requires the explicit Start hands-free click. For that active hands-free session,
Harken retains the granted stream and reuses it between phrases instead of
requesting access again each time. While transcription, CLI work, readback, or
a spoken status announcement is in progress, its audio tracks are disabled (muted) and no
MediaRecorder runs. The browser/OS may still show a microphone-use indicator
because the stream remains granted. Stop hands-free, thread selection changes,
page closure, and capture errors release the stream. A
[lost connection](#lost-connection) only pauses it. A disconnected
or revoked device stops the mode; restarting requires an explicit click.
Ordinary one-shot dictation still releases its stream after each clip. Permission
persistence remains browser-controlled; this does not bypass permission prompts.
OpenAI and Deepgram remain manual-only. To use a hands-free capable gateway,
select it in Settings > Voice and check **Allow paid transcription** before
starting hands-free. Each phrase, including voice commands and any enabled
vocabulary hints, goes to that provider and incurs a charge until you stop.
Settings > Voice shows the active providers and charges for dictation and
readback. The composer keeps the listening indicator and Stop controls.
No cloud provider is selected automatically, even if local transcription is
unavailable. Changing providers or revoking consent stops
capture and clears audio, results and hints. Paid services and provider changes
always require a fresh opt-in, including after a server restart or reconnect. On-device Mac
transcription stays on the Mac; the local server provider sends audio only to
the Harken server host.
No transcript rewriting or additional model service is used.

### Screen keep-awake

Enabling hands-free also requests a local browser Screen Wake Lock while Harken
is visible, including pauses for transcription, CLI work, and response readback.
The composer shows whether the screen is kept awake or may lock. Stop, a thread
change, page exit, and capture failure release the lock. Backgrounding
Harken releases it; returning requests it again only if the same hands-free
session is still on. An OS revocation is not retried on a timer or every poll.

This does not change iPhone Settings > Display & Brightness > Auto-Lock, unlock
the phone, prevent a manual side-button lock, or enable background listening.
The API needs a secure context and browser support; Safari added support in 16.4,
with Home Screen web-app limitations on older iOS versions. Battery-saving mode,
low battery, browser policy, or device management may deny or revoke it. If the
status says the screen may lock, keep Harken foreground and use the device's
Auto-Lock setting if your device policy permits. No silent video/audio workaround
or device configuration change is used.

Utterances append to the selected draft. Review the visible draft before saying
exactly `over and out` as a separate utterance. That command uses the existing
direct-Send readiness safeguards plus a voice-only idle/done gate. Hands-free
never captures or sends the next voice message while the CLI is working/running,
blocked, unverified, or an earlier voice turn is still waiting. Typed/manual
Send retains its existing busy-send behavior; no Harken scheduler or voice queue
is added. Slash commands,
whitelisted skills, screenshots, and markup-leading drafts cannot be voice-sent.

See [Enable Follow-up Actions](follow-up-actions.md) for a test prompt and
copyable Claude Code and Codex instructions. Harken bolds the final label.
Readback includes the label and plain-text instruction, not the button.
**Your turn:** means you need to act on your device. **Authorization required:**
means the agent needs explicit permission. Saying `Proceed` for either sends
nothing. [Restart Harken Server](follow-up-actions.md#restart-harken-server)
and [Raise PR](follow-up-actions.md#raise-pr) require separate confirmation.
Neither has a spoken shortcut.

Only **Next:** can offer **Proceed**, for example `Next: Run the local tests.`
On iPhone, the button sits directly below the suggestion. On desktop, you can
also hover over **Proceed** to read it.

Tap **Proceed** or say `Proceed` or `Proceed.` alone in hands-free mode. This
sends only `Proceed with the suggested next step in your preceding response.`
It leaves the draft and screenshots untouched. `Next`, `Please proceed` and
`How should we proceed?` remain dictation. Ordinary dictation never submits.
The action requires a verified current final answer, an idle or done session
and no outstanding submission. It does not replace dedicated PR controls or
any required authorization. No prompt is sent merely because a suggestion appears.

Exactly `discard` clears the draft and says **"Discarded"** before listening
resumes. Exactly `stop listening` turns hands-free off, releases the microphone
and screen wake lock, and says **"Stopped listening"** without restarting capture.
The draft is preserved when stopping. Exactly `pause listening` or
`pause the listening` keeps hands-free
on, mutes the microphone and says **"Paused until the next reply"**. Use it when
there is nothing to do but wait. When a new reply arrives and the CLI is idle,
Harken reads it, announces readiness and listens again. Tap the hands-free button
to resume sooner. If Harken sees no running work, it says **"Paused. A reply may
not come. Listening resumes in 10 minutes."** This does not mean that nothing is
running: it only sees the current turn, background shells and loops of Claude
sessions. If no reply comes within 10 minutes, or within a minute after the work
it saw has ended, Harken says **"No reply yet"** and listens again.
The fixed mishearings `ask listening`, `paws listening` and `pose listening`,
with or without `the`, also pause when spoken on their own.
The screen stays awake during the pause. Confirmations use local speech only, with
visible fallback when speech is unavailable. These acknowledgments apply only
to exact standalone commands, never words mentioned inside a longer prompt.
No wake phrase is required. Case, horizontal spacing, and trailing sentence
punctuation are ignored. No fuzzy matching, embedded commands, or partial
phrases: `send it`, `submit`, `Hey Harken, over and out`, and
`Okay Buddy, over and out` do not submit. Hands-free must already be enabled.
The retired `submit message`, its known misrecognition `summit message`, and
explicit near-misses `over n out`, `over & out`, and `over and doubt` are ignored
as standalone utterances with a visible NOT SENT notice. They neither send nor
enter the draft. With a draft waiting, Harken also says **"Not sent. Say over and
out again."** Four fixed mishearings of the send command that nobody
would dictate alone, `oberand out`, `o-brand out`, `o brand out` and
`over and now`, do send when spoken on their own. There are no other send aliases; other ordinary speech still
appends verbatim. A longer prompt mentioning both `discard` and `stop listening`
stays ordinary draft text and does not open Voice settings. Control-only sequences
such as `over and out. over and out.` still pause hands-free with the draft
unchanged.
Recognition accuracy of the new phrase has not been measured. Recognition errors remain
possible, including accidental recognition of a command; this is not guaranteed
intent detection. There is no voice approval, model change, clear, or compact.
Escape stops listening without interrupting the agent. Selection changes cancel it.
The microphone control becomes **Stop hands-free** whenever this mode is active,
including between clips, during microphone startup, and while transcribing.
Its square pulses only while recording; it stays steady while paused/transcribing.
That control stops voice capture/the hands-free mode, not CLI work. The separate
Stop readback control stops playback, and Stop agent is the empty composer's
remote-work action. Clicking Stop hands-free or toggling hands-free off cancels
the loop, preserves the draft,
and invalidates late recording/transcription callbacks; it never restarts the
microphone or submits a late recognized command. A pending browser microphone
permission prompt may still need to be dismissed; any stream returned afterward
is stopped without recording. A native transcription already processing cannot
be recalled, but its result is ignored. The control reports cancellation until
that operation settles. In ordinary dictation mode, Stop recording transcribes
once; Cancel microphone startup / Cancel transcription discard the pending action.

Level-based VAD calibrates briefly, requires at least 300ms of detected voice and
about 1500ms of silence, with a 30-second capture limit. Silence-only clips are
not transcribed. Noise, soft speech, and microphone processing can confuse this
simple detector. Missing WebAudio fails closed for hands-free, not manual dictation.
States indicate listening, transcribing, draft ready, speaking, waiting for the
CLI, or stopped. Recording ends and tracks mute before transcription; no next
recording starts during that request. Local speech replaces the tones, alongside
an unchanged persistent composer status line:

- **"Draft ready"** after transcription. Review the draft, add more text, or say
  `over and out` as a separate utterance to send it.
- **"Ready for prompt"** after CLI work and readback finish, when there is no
  unsent draft. Speak the next prompt.
- **"You can say proceed."** right after either phrase, when the latest answer
  offers **Proceed**. It is spoken once per suggestion, or again after you
  restart hands-free. If the button appears later, Harken adds the hint after a
  short silence.
- **"Over and out"** after the send command receives a matching
  `accepted`/`observed` transport acknowledgment. It means the draft was forwarded,
  not that the CLI started or finished processing it. Rejected, uncertain, or
  merely submitted receipts stay silent. Each exact voice-send request can be
  announced once; later receipt polls do not replay it. Stop, thread or connection
  changes invalidate late acknowledgments. Typed sends and PR actions do not
  trigger this voice-command acknowledgment. The send command remains
  `over and out`.

The microphone stays muted throughout every cue. An unsent draft survives a
CLI/readback pause and returns to Draft ready, not the new-prompt state. VAD
silence updates keep this distinction visible. A successful send command does
not emit a draft-ready cue; only the separate spoken delivery confirmation can acknowledge it.
After sending, transport acceptance alone does not reopen the mic: the client waits for a fresh post-send
idle/done listing
after seeing work or a changed assistant transcript, then confirms status again
after reading output. A listing begun before that send cannot complete its turn. If that completion evidence
is missed, listening stays paused rather than assuming a turn finished; inspect
the CLI or explicitly restart hands-free. An acknowledgment already received
for the tracked turn survives another client's later send replacing the latest
receipt; its completion still requires fresh idle/output evidence. If a peer
replaces the receipt before acknowledgment, hands-free stops with a visible
notice rather than waiting indefinitely or assuming delivery. Typed slash/skill
commands stop hands-free explicitly because commands such as `/rename` need not
produce assistant output; restart the mode when ready. Nothing is resent automatically.

The mic also mutes when a poll observes external CLI work, and any in-progress
clip is discarded rather than queued. A late browser permission grant is retained
muted only if the same hands-free session is still active; a canceled session's
late grant is stopped without recording. Spoken readiness signals when listening
can resume after work/readback, not merely that input transport was acknowledged.
Announcements always use local speech: the selected installed macOS system
voice in the desktop app, or an exposed local browser voice. They never use
response readback's optional voice gateway, downloaded assets, or tones. The microphone stays muted
until speech ends. Response readback takes priority and cancels an overlapping
announcement. Stop, thread change, disconnect and Delete cancel owned speech and
ignore late callbacks without restarting capture.
If a local cue is unavailable, blocked, or stalls, the existing on-screen status
remains the indicator. There is no extra warning or retry on each poll. Cue
timeouts let listening resume when otherwise ready. Stop/Escape remains
available while paused. Actual cue playback and browser/device audio policy remain
unverified by synthetic tests; three-second polling can delay CLI change detection.

Assistant messages have Read aloud buttons. Code (including inline code) is omitted;
tool logs and hidden thinking are not included. Stop readback cancels speech.
Local response readback uses installed macOS system voices in the desktop app,
or browser voices explicitly marked localService. The optional configured voice
gateway is available only through an explicit Voice-settings choice, which warns
that response text is sent to that service; local speech remains the default and
fallback. Missing local voices get a visible notice, never silent cloud fallback. Blocked playback
also shows a visible notice and waits for a direct Read aloud gesture rather
than retrying every poll. That tap resumes a paused speech engine and retries
without marking the failed attempt as spoken or suppressing it for two minutes.
Playback reports Starting read-aloud until the browser emits its start event,
then Speaking. If no start arrives within five seconds, Harken cancels the queued
utterance, ignores late callbacks, and shows a persistent, wrapping composer
notice rather than claiming audio is playing. Missing-voice and playback-error
notices also remain until a later action or successful playback updates them.
Speech pauses/discards active capture, then unmutes the retained stream only
for the same active listening epoch and thread.

Auto-read starts off on every page load and after a token change. With a local
voice, it stays on through a brief [lost connection](#lost-connection). It requires
an explicit choice in the current page; older browser-wide saved settings,
other tabs, restored checkbox values, and one-off Read aloud actions do not
enable automatic playback. It is not persisted to localStorage or sessionStorage.
Starting hands-free enables playback temporarily, restoring the previous
page-local choice when hands-free stops. On iPhone/iPad, the enabling tap also
speaks a short local "Read aloud enabled" confirmation before opening the mic.
Safari requires a speech-synthesis call inside a user gesture. The Auto-read
checkbox's enabling gesture does the same. This opt-in confirmation activates
the engine used by later readiness/delivery announcements and response readback;
it never reads historical conversation. Browser rejection is
still honored and actual physical-device behavior needs validation. Changing Auto-read explicitly while
hands-free is active updates that choice. Turning auto-read off cancels any
active automatic speech and clears pending playback.

Enabling auto-read uses the already observed transcript as its baseline at the
gesture, not the next poll, so a fast first reply is not silently skipped. It
never backfills that observed history. New assistant prose starts reading as soon
as it appears in a transcript poll, including while the CLI reports working or
running; it does not wait for the entire turn to finish. Additional blocks wait
behind current playback in transcript order and start as soon as it ends. If the
same message grows, only the newly appended readable text is spoken; rewritten
(non-prefix) text may be read again. Unchanged polls and the final idle transition
do not replay it. This is saved-message readback with the existing polling delay,
not token streaming or proof that a progress update is a final answer. Code/tool
content remains excluded. Completing early readback does not reopen the mic:
normal CLI-turn completion and hands-free readiness checks still apply.

Browser and native Tauri share capture logic with separate authenticated
transports; actual Windows microphone/playback remains runtime-unverified.
No background or iOS reliability guarantee: permissions, audio policies, tab suspension and browser
speech engines can prevent listening/readback. Use headphones to reduce echo.
Stopping cancels pending capture/transcription continuations, not CLI input.
`accepted` / **Sent to CLI** is transport acknowledgment, not native enqueue,
observation, or execution. Acknowledged ordinary receipts use distinct exact-text
records in journal order; combined input can remain unobserved. Unconfirmed notifications expire
after 30 seconds without replay, and unknown acknowledgment blocks fresh sends
for up to that window. Duplicate UUIDs never replay, even after restart. Harken
cannot inspect, cancel, reorder, or confirm the native CLI queue. Already forwarded
prompts cannot be recalled; the separate Stop agent action requests one Escape
with identity checks/cooldown and no native queue cancellation promise. Avoid
concurrent terminal typing or other controllers. Matching 0.5.x UI/server/native
components are required. No real microphone, provider or paid call is used by
the synthetic browser tests.

## Lost connection

A lost connection or a server restart pauses hands-free instead of ending it:

- Harken says **"Connection lost"** and mutes the microphone. A reply that is
  being read aloud finishes first.
- When the connection is back, Harken says **"Reconnected."**, reads any reply
  you missed, then says **"Ready for prompt"** or **"Draft ready"** and listens
  again. If you can say proceed, it says so again.
- If a phrase was cut off, Harken adds **"Please repeat what you said."** It
  never adds or sends a cut-off phrase, and never repeats a send.

Hands-free ends, and Harken says why, when:

- the connection is lost for more than five minutes
- the server rejects the sign-in, or the server was updated and the page needs a reload
- the session ended, or the local transcription service is no longer available
- the desktop app needs you to reconnect
- transcription or readback uses a paid service, which needs a fresh opt-in
- a paid transcription was interrupted or got no complete answer in time, which also
  needs a fresh opt-in. Turning hands-free off yourself keeps the opt-in
- your last message was not confirmed within about 30 seconds. Harken checks this once it
  can reach the server, so during an outage it can take longer. It never sends the message
  again, so check the CLI first. A reply being read aloud finishes before the warning.

A locked phone or a closed page cannot continue by itself. Announcements need a
local voice; without one, the on-screen status still shows the state.

## Gateway read-back voice

Readback starts local. To send text to a configured gateway, select the named
paid cloud option under **Read-back voice** in Settings > Voice, then check
**Allow paid readback**. This separate permission covers sample text, Read aloud,
auto-read and hands-free reply playback. It never authorizes microphone uploads,
and microphone consent never authorizes gateway readback. Switch back to local
or uncheck the box to revoke permission. Reloading, reconnecting or restarting
the server requires a new opt-in. Saved voice names are not permission.

Each call is paid gateway usage. Harken skips code blocks and tool output and
reads up to about 6000 characters in chunks. The first sentence or two goes
first; later chunks can be requested while audio plays. Stopping playback cannot
recall text already sent. If a gateway call or playback fails, Harken reports
the failure and tries the local voice for the remaining text.

## Choosing the read-back voice

Voice settings has a "Voice" picker next to "Read-back voice". With the local engine it lists this
device's voices (in the macOS app, every voice the system has, including Enhanced and Premium ones, which the web view cannot see; see below); with the gateway engine it lists the voices the server host allows
(`voice` and `voices` in `state-dir/config.json`, see `docs/dictation.md`). The choice is remembered per
engine on this device. Local voices are ranked, not listed alphabetically: downloaded Premium, Enhanced and Siri
voices first, then well-known natural voices such as Samantha, and novelty and robotic voices (Albert, Bad News,
Zarvox and the like) last, so the default sounds natural. On macOS, more natural voices can be downloaded in System
Settings > Accessibility > Spoken Content > System Voice > Manage Voices; they appear in the picker after the app is
restarted. "Play sample" speaks a short test sentence in the selected voice; with the
gateway engine that is one gateway call (the sample sentence is sent to the gateway), and it is disabled
while hands-free is on because the microphone would hear it.

### Enhanced and Premium voices on macOS

The macOS app asks the system for its installed voices and speaks with the system `say` tool, so voices you download
in System Settings > Accessibility > Spoken Content > System Voice > Manage Voices (for example "Nathan (Enhanced)")
appear in the picker, ranked first. The list is refreshed when you open Voice settings, so a voice downloaded while the
app is running shows up without a restart. The reply text goes to `say` on standard input; it never leaves the Mac and
is not written to disk. If the system voice fails, Harken falls back to the web view's basic voice. Other platforms
have no native bridge: they use the web view's own list (Windows' WebView2 already lists the installed Windows
voices).
