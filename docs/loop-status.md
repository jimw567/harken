# Last-Known Loop Status

Harken shows **looping** when an operationally idle/done Claude session last
reported pending native scheduled work. Working and blocked take precedence.
While a loop executes the thread shows working, then returns to looping while
waiting. This is display state, not a scheduler or permission to send a prompt.

## Observation Versus Current Verification

The native `Stop` hook can supply `session_crons`, covering `CronCreate`,
`ScheduleWakeup` and `/loop`. An explicit valid empty array is removal evidence;
a missing or malformed array is unknown, never zero. The adapter stores only a
bounded task count, observation/source/process identity and ordering metadata.
No task prompts, IDs, schedules or transcript contents are stored. A pending
one-shot reminder counts too; the short label does not prove recurring work.

**Thirty seconds expires verification, not the looping label.** A fresh ordered
observation can say verified. When it ages, a tool runs, a turn is interrupted,
or a read fails, last-known pending work remains visible with the explanation
"Last known active; current scheduler status is unverified." An unknown scheduler
response must not turn a sleeping five-minute loop into done/idle/quiet. Independent
UI timing downgrades verification even if listings fail, reorder preserves DOM,
or the page resumes from the background.

A later authoritative scheduler array replaces the prior count, including zero.
Native SessionStart/SessionEnd or a verified owning-session/process/source
replacement clears the earlier indication. Exact UUID, server/pane/terminal,
main PID, Linux boot identity and process start ticks are checked. Start ticks
only order events within one boot. Rebooting the host resets the old observation
and its pending invalidations, even if a PID and start tick repeat. This differs
from restarting just the backend: private hook state preserves last-known work
for the same binding across server restarts and temporary read failures.

There is no verified continuously live scheduler-query interface in this adapter.
An idle keyboard cancellation is not proven to emit every required hook, so an
unobserved cancellation may leave **last-known, unverified** looping until a later
valid scheduler observation or lifecycle reset. This is deliberately disclosed,
not presented as live certainty. Ordinary tool events or CronDelete text alone
never prove that every scheduled task ended. No model polling, CronList prompt,
paid heartbeat, historical-command scraping or background-shell inference is used.
No next-run time is calculated from an expression or assumed interval.

Herdr operational status, send/model/command guards, quiet recency, unread dots
and voice readiness remain unchanged. Missing support on another provider adds
no loop indication. Unknown state without any earlier observation remains unknown.

## Explicit Hook Setup

Setup is opt-in. Installing Harken does not edit native settings. Preserve all
existing hooks, permissions, status-line commands and integrations. Do not modify
a managed Herdr hook or restart a coding session as a setup side effect.

After installing matching code, add this observational command to native hooks,
substituting the actual executable and absolute private state path:

```sh
/path/to/python -B -I /path/to/harken/loop_status.py --state-dir /private/harken-state
```

The installed entry point is `harken-loop-hook --state-dir <state-dir>`. The state
root must already be user-owned `0700`, outside HOME, with no symlink ancestors.
Capture creates bounded `0700` subdirectories and atomic `0600` files under
`loop-status`. It uses no network or external commands. Capture errors emit no
stdout and exit zero, never blocking native work or granting display certainty.

Add separate command-hook entries for:

- `Stop`: capture the explicit scheduler array.
- `SessionStart`, `SessionEnd`: clear earlier owning-lifetime scheduler state.
- `UserPromptSubmit`, `Interrupt`, `StopFailure`: invalidate current verification,
  preserving last-known work.
- `PreToolUse` with `*`: invalidate verification during native work.
- `PostToolUse` and `PostToolUseFailure`, matched on
  `CronCreate|CronDelete|ScheduleWakeup`: invalidate verification until another
  authoritative Stop observation, not inferred removal.

Use a small timeout such as three seconds. No prompt/agent hooks, blocking
decisions, model calls or scheduler mutations. `SubagentStop` is ignored because
its registry is not an independent main-turn observation. Ordering/contention
fences keep old Stops from reviving cleared or replaced owning lifetimes.

Review setup through native `/hooks`; verify actual capture before claiming it
is active. Never manufacture snapshots or copy another session's file. For older
records without a boot identity, the hook checks that the private file timestamp
falls between the current boot and now. Future-dated or pre-boot records cannot
supply counts or block new observations. Other legacy counts can migrate only
as unverified history. If a hook cannot read the boot identity, it records an
invalidation, not a count. Even identical owner details can recur after reboot,
so the hook never borrows the previous snapshot's boot identity. It honors the
invalidation despite wall-clock changes unless the event's start ticks exceed
host uptime. If the boot is ambiguous, this can delay verification.
Restoring access alone does not restore verification; a later valid Stop is
required. After SessionEnd, a newer SessionStart must precede that Stop.
The Harken backend must be manually restarted for module updates, with its same
state/token/configuration, then the UI reloaded. No restart is automatic.

## API and Tests

Authorized listings expose only:

```json
{"loop_status":{"pending":true,"count":1,"observed_at":"2026-12-23T12:00:00+00:00","verified":false}}
```

`count` is 0-50 and `pending` exactly equals `count > 0`. `verified` distinguishes
a fresh current observation from last-known work. An authoritative zero clears
pending even if that observation is old. No private PID, start ticks, socket,
transcript path, scheduler prompt or task ID reaches clients. The existing
listing path requests bounded asynchronous passive samples; no extra browser
polls or independent scheduler are introduced.

Synthetic tests cover multi-cycle sleeping, tool/read/freshness uncertainty,
verified removal, lifecycle reset, process replacement/reuse, backend cache/state,
ordering/contention and browser/native-mock continuity. They do not prove every
platform's cancellation hook or physical mobile/native-webview behavior.

Sources: [native Stop input](https://code.claude.com/docs/en/hooks#stop-input) and
[session scheduling](https://code.claude.com/docs/en/scheduled-tasks).
