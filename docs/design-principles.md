# Harken design principles

Use these examples with the [shared development and review rules](../AGENTS.md).
They explain tradeoffs, not permission to change the interface.

## Keep Harken lightweight

Harken connects people to their existing CLI sessions. The browser, desktop app
and server must not run GitHub commands, call GitHub APIs or request, store or
forward GitHub access tokens. This includes read-only checks. The external
producer and the user's CLI use their own credentials. See ARCH-05.

For example, the producer checks merge permission and exports a readiness
report. Harken checks that the report is current and matches the PR. If the
report is missing or stale, disable Merge rather than querying GitHub. After
confirmation, Harken forwards the request to the CLI, which must recheck live
permissions and branch rules before merging. A forwarded request is not proof
of a merge.

## Make room without hiding activity

A person dictating a second sentence needs to see both the first sentence and
whether the microphone is recording. At narrow widths, keep the clock ticking,
the dots visible and Stop reachable. Do not solve crowding by hiding them or
adding a permanent empty row. Check the transition from an empty draft to a
short one, a multiline draft and a subsequent recording. See UX-01, UX-05,
UX-07 and UX-10.

With Settings closed, the user still needs to see that transcription is running
and be able to cancel. Provider details belong in Settings > Voice. An optional
spoken cue failing does not justify a repeated banner when the visual state is
clear. An actual recording failure is different: show what failed and what the
user can do. See UX-06 and [hands-free behavior](handsfree.md).

## Follow a full interaction

A successful server response does not prove a successful interaction. After
Stop, hold the response long enough to inspect progress, cancel, then deliver
the stale result. The existing draft should survive and nothing should be sent.
On the success path check the draft, edit it, submit deliberately, observe one
response, interrupt readback and verify listening recovers without echo.
Use synthetic media and transport in CI. See UX-04, UX-09 and TEST-01 through
TEST-07.

A scroll position can be correct before and after a refresh but move in
between. Sample a visible paragraph, the composer and focus across actual
polls, both at the bottom and while reading older messages. Distinguish a
user-initiated resize from movement on an unchanged poll. See UX-08 and the
[mobile checks](release-validation.md#cross-engine-check).

## Show only what the evidence supports

A provider in a list is not proof it can recognize speech. An authenticated
health response is not proof the intended UI is being served. A transport
acknowledgment is not proof the CLI executed a request. Check each claim at its
own boundary and do not retry an uncertain operation. See ARCH-04, SEC-02,
TEST-08 and [submission evidence](guarded-submission.md#acknowledgment-evidence-and-persistence).

A missing review count is not zero. If a connector cannot distinguish missing
from empty, fix the producer or its contract. Do not infer approval from colors,
parse private ticket formats in the public UI or offer a write action without
verified identity and current evidence. Test missing, stale and conflicting
inputs with fictional data. See ARCH-02 through ARCH-04 and the
[connector contract](connectors.md).
