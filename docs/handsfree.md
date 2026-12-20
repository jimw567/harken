# Hands-free browser MVP

Open Settings > Voice and select a configured local transcription provider.
Click Start hands-free in the composer on desktop or phones. The phone composer
keeps the CLI/model picker, microphone, hands-free, and Send/Stop directly visible;
the `+` More button opens secondary actions and Settings links. Browser microphone permission
requires the explicit Start hands-free click. For that active hands-free session,
Harken retains the granted stream and reuses it between phrases instead of
requesting access again each time. While transcription, CLI work, readback, or
a readiness tone is in progress, its audio tracks are disabled (muted) and no
MediaRecorder runs. The browser/OS may still show a microphone-use indicator
because the stream remains granted. Stop hands-free, thread selection changes,
disconnect, page closure, and capture errors release the stream. A disconnected
or revoked device stops the mode; restarting requires an explicit click.
Ordinary one-shot dictation still releases its stream after each clip. Permission
persistence remains browser-controlled; this does not bypass permission prompts.
Cloud providers remain available for manual dictation only: a continuous loop could
otherwise make repeated paid calls. Local audio still travels to the Harken server host.
No transcript rewriting or additional model service is used.

Utterances append to the selected draft. Review the visible draft before saying
exactly `over and out` as a separate utterance. That command uses the existing
direct-Send readiness safeguards plus a voice-only idle/done gate. Hands-free
never captures or sends the next voice message while the CLI is working/running,
blocked, unverified, or an earlier voice turn is still waiting. Typed/manual
Send retains its existing busy-send behavior; no Harken scheduler or voice queue
is added. Slash commands,
whitelisted skills, screenshots, and markup-leading drafts cannot be voice-sent.
Exactly `discard` clears the draft; exactly `stop listening` turns hands-free off.
No wake phrase is required. Case, horizontal spacing, and trailing sentence
punctuation are ignored. No fuzzy matching, embedded commands, or partial
phrases: `send it`, `submit`, `Hey Harken, over and out`, and
`Okay Buddy, over and out` do not submit. Hands-free must already be enabled.
The retired `submit message`, its known misrecognition `summit message`, and
explicit near-misses `over n out`, `over & out`, and `over and doubt` are ignored
as standalone utterances with a visible NOT SENT notice. They neither send nor
enter the draft. There are no fuzzy send aliases; other ordinary speech still
appends verbatim. Repeated/ambiguous control speech pauses hands-free with the
draft unchanged.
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
recording starts during that request. Readiness uses local tone cues and a
persistent composer status line, not spoken announcements:

- **Draft ready**: one high chirp after transcription. Review the draft, add
  more text, or say `over and out` as a separate utterance to send it.
- **Ready for voice prompt**: a rising two-note chime after CLI work and readback
  finish, when there is no unsent draft. Speak the next prompt.
- **Sent to CLI**: a falling two-note chime after `over and out` receives a
  matching `accepted`/`observed` transport acknowledgment. It means the draft was
  forwarded, not that the CLI started or finished processing it. Rejected,
  uncertain, or merely submitted receipts stay silent. Each exact voice-send
  request can chime once; later receipt polls do not replay it. Stop, thread or
  connection changes invalidate late acknowledgments. Typed sends and PR actions
  do not trigger this voice-command acknowledgment chime.

The microphone stays muted throughout every cue. An unsent draft survives a
CLI/readback pause and returns to Draft ready, not the new-prompt state. VAD
silence updates keep this distinction visible. A successful send command does
not emit a draft-ready cue; only the separate delivery chime can acknowledge it.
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
late grant is stopped without recording. Tone readiness signals when listening
can resume after work/readback, not merely that input transport was acknowledged.
Cues are synthesized locally with WebAudio and need no speech voice, downloaded
asset, or external service. Draft ready uses a 1040 Hz chirp; prompt ready uses
520 Hz then 780 Hz over 0.30 seconds. Sent to CLI uses a distinct falling
880 Hz then 660 Hz chime over 0.30 seconds. The microphone stays muted until the tone
ends. Response readback takes priority and cancels an overlapping cue, but keeps
the WebAudio context activated by the original hands-free tap for later chimes.
Canceling a tone must not recreate its playback context outside a user gesture.
Stop, thread change, disconnect and Delete release that context, cancel owned
tones and ignore late callbacks.
Blocked or stalled audio has a bounded timeout and visible fallback, and permits
listening when otherwise ready without retrying every poll. A blocked delivery
chime explicitly says Sent to CLI and Do not resend; check device volume/output
and stop/start hands-free to reactivate audio. Keep Stop/Escape
available while paused. Actual cue playback and browser/device audio policy remain
unverified by synthetic tests; three-second polling can delay CLI change detection.

Assistant messages have Read aloud buttons. Code (including inline code) is omitted;
tool logs and hidden thinking are not included. Stop readback cancels speech.
Only browser voices explicitly marked localService are used, with no cloud fallback.
If none are available, a visible composer notice explains how to enable/download
a local device voice; remote-only voices are not silently used. Blocked playback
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

Auto-read starts off on every page load, including token reconnects. It requires
an explicit choice in the current page; older browser-wide saved settings,
other tabs, restored checkbox values, and one-off Read aloud actions do not
enable automatic playback. It is not persisted to localStorage or sessionStorage.
Starting hands-free enables playback temporarily, restoring the previous
page-local choice when hands-free stops. On iPhone/iPad, the enabling tap also
speaks a short local "Read aloud enabled" confirmation before opening the mic.
Safari requires a speech-synthesis call inside a user gesture; WebAudio chimes
alone do not activate that separate engine. The Auto-read checkbox's enabling
gesture does the same. This opt-in confirmation is separate from the unchanged
readiness tones and never reads historical conversation. Browser rejection is
still honored and actual physical-device behavior needs validation. Changing Auto-read explicitly while
hands-free is active updates that choice. Turning auto-read off cancels any
active automatic speech and clears pending playback.

Enabling auto-read uses the already observed transcript as its baseline at the
gesture, not the next poll, so a fast first reply is not silently skipped. It
never backfills that observed history, and reads new/updated assistant message
IDs only while the session reports
idle/done. Transcripts often have progress snippets without a final marker:
idle is not proof that a snippet is a definitive final answer. Updated IDs can
be read again when their visible prose changes.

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
concurrent terminal typing or other controllers. Matching 0.4.x UI/server/native
components are required; the published 0.2.3 packages remain unchanged. No real microphone, provider or paid call is used by
the synthetic browser tests.
