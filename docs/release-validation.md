# Release Validation

This is a checklist, not a statement that a build passed. Record the commit,
artifact hashes, served UI revision, browser or device version, test result and
sanitized failure details together. Never attach tokens, real conversations,
voice clips or private configuration. Changing a candidate invalidates earlier
results for the changed build. Keep a missing result marked **not run**.

## What Must Stay Working

The examples below name files under `tests/`. They are starting points for
investigation, not a subset to run instead of full discovery. For each reported
regression, add a test for the observed behavior. Show it fail on the old build
and pass on the fix when possible; otherwise record why and how the test was
challenged. Extend this table when a new workflow ships.

| User action | Observable result to protect | Automated examples | Still check separately |
| --- | --- | --- | --- |
| Pair, disconnect, reconnect | Private sessions require authorization; a normal restart preserves access and history; a stale UI cannot submit | `test_private_listener.py`, `ui-token.cjs`, `ui-remember-device.cjs`, `ui-bundle-compatibility.cjs` | Actual HTTPS route and desktop SSH pairing |
| Read a conversation during refresh | No jump even for a single frame at the bottom or while reading older text; no idle space above the composer | `ui-mobile-voice-flow.cjs`, `ui-thread-scroll.cjs` | Safari browser chrome, keyboard and touch scrolling |
| Dictate with Settings closed | Stop and time limit both show progress while waiting. Cancel clears it, preserves the draft and ignores late text. No implicit send | `ui-mobile-voice-flow.cjs`, `ui-dictation.cjs`, `ui-recording-limit.cjs` | Real mic permissions, stop timing and recognition |
| Edit and send dictated text | Exactly one edited prompt reaches the intended thread. Response, readback and next readiness appear in order | `ui-mobile-voice-flow.cjs`, `ui-send.cjs`, `ui-voice-turns.cjs` | Spoken output, echo and actual delivery |
| Use hands-free and readback | Capture pauses during readback; explicit voice command, stop, recovery and visual readiness work without repeated optional-cue warnings | `ui-handsfree.cjs`, `ui-voice-reconnect.cjs`, `ui-voice-stop.cjs`, `ui-work-status.cjs`, `ui-ios-readback.cjs` | Real silence, noise, interruptions and blocked audio |
| Choose a voice provider | No silent paid fallback; dictation and readback require separate consent. Expected local model survives restart | `test_dictation.py`, `ui-gateway-readback.cjs`, `test_local_voice_check.py` | Run the speech checks below; no paid calls in CI |
| Switch, name and monitor threads | Preserve order, selection, unread state, names and work across updates. Distinguish a backend restart from a host reboot for loop state | `ui-thread-order.cjs`, `ui-sidebar-focus.cjs`, `ui-thread-names.cjs`, `ui-thread-activity.cjs`, `ui-loop-status.cjs`, `test_loop_status.py`, `ui-work-status.cjs` | Two clients sharing state and real idle transitions |
| Search and revisit history | Correct conversation, selection and result survive navigation; retention and compaction respect boundaries | `ui-search.cjs`, `ui-history.cjs`, `ui-retention.cjs`, `ui-compaction-origins.cjs` | Large real histories and mobile back navigation |
| Compose, attach, send, stop | Draft and attachments stay on the correct thread; rejected or ambiguous sends do not replay; stop targets the intended work | `ui-screenshots.cjs`, `ui-send-rejections.cjs`, `test_submission.py`, `ui-agent-stop.cjs`, `ui-queue.cjs` | Real agent busy state, permissions and reconnect |
| Use shortcuts, commands, models and relay | Actions render once, commands respect capabilities, model changes settle on the intended thread | `ui-command-events.cjs`, `ui-skills.cjs`, `ui-model-settlement.cjs`, `ui-input-relay.cjs`, `ui-codex-structured.cjs` | Installed CLI versions and hook integration |
| Read output, files and code | Links, formatted content, copy, status and read-only source display use the correct context. Unrelated directory activity does not block file access | `ui-display-text.cjs`, `ui-copy-selection.cjs`, `ui-response-status.cjs`, `ui-code-viewer.cjs`, `ui-project-files.cjs`, `test_code_viewer.py` | Real selection handles, clipboard and producer data |
| Review project and PR updates | Refresh and reload agree on valid actions in long conversations. Check ownership, review history and mobile return position. Scroll, cancel, then confirm a different PR with its identity visible. Check conflicting resolution evidence, no commit hash in a resolution request and exclusion of authorizations from composer recall | `ui-connector-updates.cjs`, `ui-project-prs.cjs`, `ui-pr-confirmation.cjs`, `ui-review-history.cjs`, `ui-iphone-pr-return.cjs`, `ui-merge-pr.cjs`, `ui-resolve-comments.cjs`, `test_connectors.py`, `test_review_origins.py`, `ui-review-completion.cjs` | Authorized producer integration; do not mutate real PRs for a smoke test |
| Adjust settings, audio and panels | Preferences, keyboard focus and layout persist; music yields to voice | `ui-settings.cjs`, `ui-panel-persistence.cjs`, `ui-mobile-focus.cjs`, `ui-server-music.cjs`, `ui-music-handsfree.cjs` | Device audio routing, orientation and power management |
| Use native desktop | Pairing, version compatibility, native voice events and stop races respect the same boundaries | `ui-versions.cjs`, `ui-native-voice.cjs`, `ui-native-stop-race.cjs` | Install and exercise each shipping build on its actual platform |

### Desktop Pairing on Windows and macOS

Run `cargo test --locked --manifest-path src-tauri/Cargo.toml pairing_lifecycle`
with the desktop build prerequisites. These tests simulate SSH and serve synthetic
HTTP responses on loopback. They do not replace the following checks on each
installed Windows and macOS build. Use disposable accounts and synthetic threads;
never capture tokens in test evidence.

1. On a verified SSH host running the matching server, enter the server account
   and the bare browser token. Connect, check Settings > About and confirm the
   expected threads. Check that the password field cleared.
2. Interrupt only the test client's tunnel during a read. Restore connectivity
   and allow the retry interval to pass. Verify the original account's threads
   return without entering credentials again. Check the test SSH log for one
   UID lookup across the initial connection and recovery, not a second lookup.
3. Disconnect. Repeat with the printed `UID:token` code. Both inputs must reach
   the same server. The explicit code must not run a UID lookup.
4. On the command-enabled account, try a well-formed but incorrect synthetic
   token. Verify that lookup succeeds but the app reports token rejection,
   clears the field and cannot read threads until successfully paired again.
5. On a forwarding-only account that denies remote commands, check that bare-token
   pairing fails visibly without restoring the old connection. The explicit
   desktop code must still work when forwarding is allowed. Disconnect and pair
   with a different account; verify only that account's threads are available.

## Cross-Engine Check

Use the pinned Playwright installation from [release checks](../.github/workflows/release-checks.yml)
with both browser binaries installed. Set `PLAYWRIGHT_MODULE` to the absolute
Playwright module directory when it is not on Node's module path. Run from the
checkout root, without a browser executable override:

```sh
set -eu
unset CHROME_BIN
HARKEN_BROWSER=chromium node tests/ui-proceed.cjs
HARKEN_BROWSER=webkit node tests/ui-proceed.cjs
HARKEN_BROWSER=chromium node tests/ui-restart-action.cjs
HARKEN_BROWSER=chromium node tests/ui-sidebar-focus.cjs
HARKEN_BROWSER=webkit node tests/ui-restart-action.cjs
HARKEN_BROWSER=webkit node tests/ui-sidebar-focus.cjs
HARKEN_BROWSER=chromium node tests/ui-raise-pr.cjs
HARKEN_BROWSER=webkit node tests/ui-raise-pr.cjs
HARKEN_BROWSER=chromium node tests/ui-silent-turn.cjs
HARKEN_BROWSER=webkit node tests/ui-silent-turn.cjs
HARKEN_BROWSER=chromium node tests/ui-thread-window.cjs
HARKEN_BROWSER=webkit node tests/ui-thread-window.cjs
HARKEN_BROWSER=chromium node tests/ui-voice-reconnect.cjs
HARKEN_BROWSER=webkit node tests/ui-voice-reconnect.cjs
HARKEN_BROWSER=chromium node tests/ui-mobile-voice-flow.cjs
HARKEN_BROWSER=webkit node tests/ui-mobile-voice-flow.cjs
HARKEN_BROWSER=chromium node tests/ui-recording-limit.cjs
HARKEN_BROWSER=webkit node tests/ui-recording-limit.cjs
HARKEN_BROWSER=chromium node tests/ui-pr-next-step.cjs
HARKEN_BROWSER=webkit node tests/ui-pr-next-step.cjs
HARKEN_BROWSER=chromium node tests/ui-pr-revalidation.cjs
HARKEN_BROWSER=webkit node tests/ui-pr-revalidation.cjs
HARKEN_BROWSER=chromium node tests/ui-pr-prompts.cjs
HARKEN_BROWSER=webkit node tests/ui-pr-prompts.cjs
HARKEN_BROWSER=chromium node tests/ui-pr-confirmation.cjs
HARKEN_BROWSER=webkit node tests/ui-pr-confirmation.cjs
HARKEN_BROWSER=chromium node tests/ui-composer-arrows.cjs
HARKEN_BROWSER=webkit node tests/ui-composer-arrows.cjs
HARKEN_BROWSER=chromium node tests/ui-prompt-tint.cjs
HARKEN_BROWSER=webkit node tests/ui-prompt-tint.cjs
node tests/ui-iphone-send.cjs  # runs both engines
```

Require a PASS for each suite at all three widths (320, 390 and 430 CSS pixels)
in both engines. `ui-voice-reconnect.cjs` runs its two main cases at all three
widths and its other cases at 390. Check stalled audio startup, cancellation, late resumption and
interruption independently of the normal voice flow. Also run the default
recording-limit suite for desktop and simulated native coverage.

During active recording, verify that the timer advances and the animated dots remain
visible after each phrase, even with a draft in the composer. The application
polls on its normal interval; the transport, clip-limit clock, microphone and
speech responses are controlled fixtures. The suite samples frames during polls,
not just the final scroll position. Playwright WebKit is not iPhone Safari.

On a physical iPhone in Safari, use a disposable test thread. Type `Go ahead`
and wait for a gray inline prediction such as `and` (not a keyboard bar
suggestion). Tap Send without accepting it. Verify that only the typed words
were sent, the field looks empty immediately and the keyboard stays open.
Without refocusing, check that inline predictions appear on the next draft.
Repeat using Return with the Enter shortcut enabled. An absent prediction
before submission does not count as a successful clear.

## Local Whisper and Restart Check

For a candidate with local dictation, use a trusted reviewed checkout, Python
3.11+, `espeak-ng` and a trusted preinstalled faster-whisper model. Set `MODEL_LABEL`
to the expected display label from the approved configuration **before** testing,
not whatever the restarted server returns. This checks the advertised model
family and actual recognition of one sentence, not the identity of model weights
or general transcription accuracy.

```sh
# Offline: set HARKEN_WHISPER_MODEL_DIR to the existing absolute model directory.
python3 -I -B scripts/check_local_voice.py offline --expect-model "$MODEL_LABEL"
```

The offline check runs the checkout's local code on generated English speech;
it does not test a running process. For an authorized deployment, preserve the
existing state, token and launch configuration. Record expected capabilities
before the separately authorized restart. Afterward, from the trusted candidate
checkout on the server host, as the server owner, run:

```sh
python3 -I -B scripts/check_local_voice.py running --expect-model "$MODEL_LABEL" < "$STATE_DIR/auth-token"
```

Use `--port` for a nondefault private socket suffix. Do not put the token on the
command line, in logs or in CI. This check never starts or restarts the service.
It checks anonymous rejection, authenticated health, server version, the frozen
bundle and every UI asset against the candidate. It then requires the expected
local, no-cost provider and submits one generated clip to local dictation only.
It checks the returned words and route, never sends a prompt and never retries.
A missing model, wrong served UI, busy provider or incorrect transcript blocks
sign-off. Verify HTTPS separately; the probe uses the private socket only. Also
compare enabled integrations, history, bindings and relay availability with the
pre-restart baseline. CI uses a disposable listener and simulated recognition;
it does not establish deployment readiness.

## Physical Phone Sign-Off Before Announcement

On the same candidate, reload iPhone Safari through the intended HTTPS route.
Record each result separately. Stop on failure; retest the fix on the phone.

1. Reconnect without unexpected pairing. Check the intended thread and history.
2. Leave the conversation still for at least 15 seconds at the bottom and again
   on an older paragraph. Watch for even a brief jump.
3. Confirm local Whisper in Settings > Voice, then close Settings. Record a known
   sentence, stop, watch for visible progress, and check the editable words.
   Nothing should be sent. Use a longer clip if processing finishes too quickly
   to observe; do not count an unobserved waiting state as verified.
4. Cancel a pending transcription over an existing draft. Wait for the late
   response. Confirm no insertion, send or lingering progress. Check automatic
   stop separately at the recording limit.
5. Edit a harmless draft and send once to an approved test thread. Check one
   correct delivery, response, audible readback and readiness for the next turn.
6. Exercise hands-free capture and the explicit submission phrase. Verify no
   self-recording during readback and no repeated warnings if cues are blocked.

Do not use an earlier phone pass or a green browser run as a substitute. Return
to [human ship review](releasing.md#human-ship-review) before any publication.
