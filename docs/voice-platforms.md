# Voice Platforms

**Hands-free. Automate. Relax. Keep Execution Nimble.**

Voice input targets the Harken composer draft, not arbitrary operating-system
text fields. Browser and Windows desktop use the same capture, local hands-free
loop, voice commands and local-voice readback implementation. Ordinary dictation
only fills a draft. Hands-free voice commands require separate explicit opt-in
and a configured local transcription provider. In development 0.4.0, an explicit
`over and out` forwards ordinary text once to the same CLI only while idle/done
and after the preceding voice turn finishes. Capture pauses during transcription,
CLI work, and readback. Local speech says "Draft ready" after transcription,
"Ready for prompt" after work/readback, and "Over and out" once after a matching
accepted/observed voice-send receipt. The standalone voice `discard` command
clears the draft and says "Discarded", followed by "Ready for prompt" only after
transcription/recorder teardown and the normal same-thread capture gates permit
listening again. A CLI work/block pause defers readiness; Stop, thread changes,
and disconnect cancel it. Expired send notifications do not trigger this cue.
No tones or cloud speech are used; missing local voices or blocked audio gets a
visible fallback.
Auto-read starts with new saved assistant prose on the next transcript poll, even
while the CLI works. Later blocks follow current playback in order; growing
messages contribute only appended text. This is not token streaming, and early
speech completion never permits microphone capture before CLI-turn completion.

While hands-free is on, 30 seconds without speech during a freshly verified
working/running state triggers a short local announcement: "Harken status: the
CLI still reports working." It repeats no more than once a minute. A blocked
state instead says to check the terminal, once per continuous blocked period.
These are Harken status cues, not agent responses or proof of progress/completion;
they never enter conversation history, send input, or release the microphone's
turn-completion gate. Actual response playback takes priority and resets the
silence interval. Cues require a successful poll with a listing request started
less than 10 seconds earlier; failed/stalled polls do not assert continued work.
Stopping hands-free, switching threads, hiding the page, disconnecting or losing
capability invalidates pending status cues. No background audio guarantee is made
for suspended browsers/phones. Missing/blocked local speech gets a visible
fallback without a rapid retry loop or cloud fallback.

## Waiting Music and Named Playlists

In Settings > Voice, use **Choose waiting music** to select one or more songs
from Files (for example, On My iPhone > Music), then tap **Enable waiting music**
while a connected thread is selected. Use the file picker's Select option, where
available, for multiple files. **Add songs** appends another selection without
replacing the current track; **Choose waiting music** replaces the playlist and
turns playback off until enabled again. Canceling selection leaves it unchanged.

Harken plays songs in the order returned by Files and repeats the playlist while
the selected CLI reports working/running. **Previous song**, **Next song**, and
the **Playlist** selector change tracks without bypassing speech/microphone/status
checks. Use **Stop music**, **Clear playlist**, or the volume slider at any time.
An unsupported track pauses with an error; select another track instead of an
automatic skip/retry loop. MP3 and AAC/M4A are usual iPhone choices; actual codec
support is browser/device-dependent. A playlist can hold up to 50 files, 256 MiB
each and 1 GiB total. An invalid selection leaves the existing playlist intact.

Local file selection is not an upload. **Upload songs to server** explicitly
copies the selected local songs to the private authenticated Harken library.
Server tracks, active playlist, selected track, volume and enabled preference
persist in the private state directory and can be restored by other authorized
devices. No music is sent to the coding agent or a streaming service. A server
restart with the new backend is required before upload/persistence is available;
old backends retain local-only playback. Upload failures never automatically retry.
Upload bodies are received outside the shared session-control journal lock;
declared-size temporary reservations count against quota, then publication
revalidates the current library/settings under a short transaction. Native music
transfers release the connection mutex during network I/O and reject results
from a changed connection instead of blocking polling or reconnecting/retrying.

Use **New playlist**, enter a **Playlist name**, add songs using **Add library
song** (or choose local files and explicitly upload them first), then **Save
playlist**. Select a saved list in **Saved playlists** to load it. Loading stops
music until explicitly enabled; it never carries microphone capture or a pending
send. **Remove selected song** changes the current list only. Save updates that
named list; a new list leaves existing names untouched. Empty lists are allowed.
Up to 20 named lists are stored, each with up to 50 unique library tracks and a
case-insensitively unique name of at most 120 UTF-8 bytes. Edits use a revision
check: conflicting device updates require reloading, never silent overwrite.

**Clear playlist**, removing songs from a list, and creating a new list never
delete uploaded audio. The library retains its 50-song/1 GiB limit; no automatic
file cleanup is performed. File ownership/modes remain private (0700 directory,
0600 songs). Anyone authorized for this server can access its shared songs and
settings. Server audio downloads use bearer headers and bounded reads, then a
page-local blob URL; tokens never appear in media URLs. Only the current track
has a blob URL, revoked when replaced/cleared. Safari may still require a Play
tap after reload. Harken does not browse VLC's library or control VLC; use Files
to select an accessible copy. No music is bundled or fetched from music services.

Music pauses for response speech, spoken cues, microphone startup/capture,
transcription, recording playback, or other audio activity. It can resume on a
fresh successful poll if the CLI is still working. Idle/done, blocked/unknown,
stale status and hidden pages pause playback. Switching threads preserves the
playlist, current song position, volume and enabled preference for this page.
Playback pauses during navigation, then resumes only after a successful fresh
status check started after that switch reports the selected thread working.
An idle, blocked or unknown destination stays paused. Old-thread status reads or
late play completions cannot authorize playback on the destination. This does
not carry hands-free capture, drafts or pending sends across threads.

Explicit **Stop music**, losing the connection or an unrequested session/endpoint
identity change still turns the opt-in off; navigation never reverses Stop and
reconnect does not resume it. A pause/watchdog never starts music from an old status sample.
Enabled music replaces periodic spoken working reminders, but not attention
warnings. Music is not evidence of task progress or successful delivery.

Playback needs an explicit tap. Enabling music while hands-free is already
listening activates the selected media element muted within that tap, then pauses
it; audible playback still waits for a fresh working state and a paused microphone.
This addresses losing the initial playback gesture when the first attempt would
otherwise be deferred until a later poll. It does not guarantee browser autoplay
permission: later audible playback or a new playlist track can still be blocked.
Harken shows **Tap to retry music** instead of repeatedly attempting playback.
Playback failures include the browser's error name/message (or media decode code)
in the local status, so permission failures are distinguishable from unsupported
files. **Test song (5 seconds)** plays the current local track without requiring
a working CLI, then stops; it does not enable automatic waiting music. Stop
hands-free, recording and readback first. The test yields if capture or speech
starts, and stops on navigation, hidden pages or disconnect. If the test reports
playing but is silent, check device volume, Bluetooth/AirPlay output and the file
in Files/VLC. No server can determine the iPhone's physical audio output.
The existing media CSP permits blob audio without new network origins or weakened
permissions. iPhone Files selection, actual media decoding, audio focus, lock-screen
and suspended-browser behavior still need physical-device testing. Harken pauses
when hidden; it does not promise background/locked-screen playback.

There is no Harken
scheduler or queue, and voice cannot send screenshots, commands, skills, model
changes, or agent Stop. Matching 0.4.x components are required; published 0.2.3
packages retain their old behavior.

| Capability | Localhost browser | Native Windows Tauri | iPhone native |
| --- | --- | --- | --- |
| Provider discovery | Authenticated same-origin GET | Fixed allowlisted get_json IPC | No client exists |
| Composer transcription | MediaRecorder/getUserMedia, authenticated POST | Same capture APIs, fixed dictation_transcribe IPC | Not implemented |
| Hands-free | Local provider plus WebAudio required | Same feature checks; no blanket desktop gate | Not implemented |
| Read aloud / auto-read | Speech synthesis with a localService voice | Same API; requires an installed/exposed local voice | Not implemented |
| Validation | Mocked browser regression | Mocked Tauri IPC; Windows compile check only | None |
| Actual Windows microphone / playback | Not tested here | Runtime-unverified candidate, not a validated release claim | Not applicable |

Capture requires a secure context and explicit microphone permission. Missing
MediaRecorder/getUserMedia or WebAudio is reported rather than silently pretending
to listen. Missing local speech voices is reported rather than using cloud TTS.
Hands-free normally reuses one granted stream per active mode and disables its
tracks while paused; the OS/browser microphone-use indicator may remain visible.
On iPhone only, before audible waiting music starts with capture already paused,
Harken fully releases that retained browser stream to reduce capture-session
routing/ducking effects. Normal ready-state capture reacquires it after music
pauses; Safari still controls permission and physical output level. Other browser
and native microphone reuse is unchanged. Late audio-level callbacks are ignored
unless the same hands-free thread has an active, ready recording, so ambient
levels cannot restart draft/cue activity during CLI work or readback. This does
not claim to distinguish speech from all ambient sound while actively listening,
or guarantee a hardware-volume fix without an iPhone check.
Stopping, switching threads, disconnecting, closing the page, or losing the
input device releases it. Manual dictation still releases each clip's stream.
On iPhone/iPad, enabling hands-free or Auto-read speaks a short local "Read aloud
enabled" confirmation in the enabling gesture to activate Safari speech synthesis
before later readiness/delivery announcements and poll-driven response playback.
Mocked gesture-gate regression covers the call ordering, not actual
Safari audio delivery. Browser rejection/permissions remain authoritative.
Browser/OS permission retention is not bypassed or guaranteed. Windows privacy
settings, device availability, WebView2 version and installed voices still need
manual validation on a Windows machine.

Tauri 2.13.1 documents on_permission_request and PermissionResponse::Default
as delegating to the platform. Wry 0.58.2's WebView2 implementation leaves default
permission requests to WebView2's permission UI. Harken preserves that default:
no auto-grant handler, unrelated web-resource hook or security bypass is added.
The existing CSP and local-content IPC scope are unchanged. User denial must be
honored; an OS-level microphone denial cannot be fixed by frontend feature checks.

The native bridge only posts to the connected Harken server's /api/dictation with
its in-memory bearer token. It caps base64 audio at the encoded 10 MiB limit and
serialized JSON at 14 MiB, validates bounded fields, uses a 110-second timeout,
and never reconnects/retries a transcription. The Harken server remains authoritative
for decoded audio, provider and vocabulary validation. Provider credentials stay
on the Harken server host; they are never sent to the WebView. Delete/Stop discards
late results but cannot cancel a native request already processing remotely.
No audio, real microphone, paid provider or Windows runtime was used in tests.
