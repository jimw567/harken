# CLI-Owned Prompt Handling

**Hands-free. Automate. Relax. Keep Execution Nimble.**

This describes development 0.4.0, not the published 0.2.3 packages. Harken no
longer has a future-turn prompt scheduler or an active queue API/UI. Ordinary
prompts, including prompts with screenshots, are forwarded once directly to the
same CLI whether it is idle/done or working/running. The native CLI decides when
and how to process the input. Sending while working is not a Harken guarantee
of a separate future turn, steering, or interruption.

## What Harken Does Not Control

There are no Pause, Resume, Send next, Edit queued, or Continue when disconnected
controls. Harken cannot inspect, cancel, reorder, or confirm a native CLI queue.
There is no server worker that waits for a turn to finish and drains Harken work.
Closing the browser does not recall input already forwarded; the CLI can continue
processing it independently. Stop agent requests one Escape, not queue cancellation.

Commands, explicitly whitelisted skills, and model selection remain idle/done-only.
They are also blocked while an earlier accepted input remains unconfirmed. They
are never scheduled for later by Harken. Exact argument-free `/compact` submits
directly without an additional Harken confirmation. Approval/blocked/unknown
states and changed or unverified identities remain unsupported for sending.

## Transport and Receipt Are Different

Herdr 0.8.0 supports the working/running path: it writes text immediately using
bracketed paste and schedules Enter 300 ms later. This does not intentionally
interrupt work or clear a terminal draft, but the terminal draft/input race
remains. Avoid concurrent terminal typing, pane changes, and other controllers.
Harken spaces inline prompt transport by 500 ms, releasing its locks during the
wait and rechecking before dispatch, to reduce rapid text/Enter collisions.
It does not guarantee lossless delivery.
That is transport spacing, not a future-turn scheduler or native queue acknowledgment.

The internal journal state `accepted` means transport
acknowledgment only. It does not mean natively enqueued, observed, or executed.
Acknowledged ordinary receipts use distinct exact-text transcript records after
the saved offsets, assigned in journal order while skipping mismatches and
already claimed UUIDs. Commands and unknown transport outcomes still require
first-eligible-user evidence. Combined input may stay unobserved. Unconfirmed notifications
expire after 30 seconds without replay or a claim of failure/success.

Each ordinary prompt sent from the current browser tab also has its own local
conversation entry, including when the CLI is busy. A later send or receipt
notification expiry does not remove that entry. Routine receipt status does not
add a footnote, toast, or extra row; the CLI owns processing. Actual send or
connection problems remain visible. The tab keeps these display-only
entries per endpoint and thread across reloads and switches; it never dispatches
from them. A matching transcript user entry replaces the duplicate local display
without changing the journal's receipt decision. Other tabs/devices do not gain
these local entries until the original CLI writes the prompt to its transcript.

### Best-Effort Prompt/Response Pairing

The sending tab matches local entries against exact displayed user text after
its saved transcript baseline, including a whole-record CLI paste wrapper.
Known receipt UUIDs take precedence. Repeated identical prompts require distinct
transcript records for the entire matching group; partial, overlapping, missing
baseline, or combined-text matches remain unpaired rather than guessing.
Timestamped records older than the local send are excluded from text matching.

Once matched, the original transcript position replaces the local echo.
Following assistant updates are associated with their transcript prompt as
background metadata only. Consecutive transcript user messages can form a shared
group, not invented one-prompt/one-response pairs. A recorded command breaks
grouping. There are no matching footnotes, reply-link rows, or repeated prompt
previews. Pairing does not prove which instruction was executed, alter receipt
state, infer completion, or trigger read-aloud or resending. It is local to the
sending tab; unmatched prompts remain visible. The working indicator and actual
send-problem status stay within one visual line on phones, with overflow clipped
rather than wrapping or widening the page.

An unknown acknowledgment blocks fresh sends for up to 30 seconds; inspect the
original terminal rather than submitting the same work again. Duplicate request
UUIDs never dispatch again, including after restart. Keep the private persistent
SQLite journal intact. See [delivery reconciliation](reconciliation.md).

## Upgrade From 0.2.x

Existing SQLite queue items, their attachment references, and screenshot files
are preserved intact, paused and inert. Development 0.4.0 never automatically
resends, migrates into the native CLI queue, or deletes that work. There is no
Resume or drain operation. Review any outstanding work and the original terminal
before deciding whether to create a new explicit prompt; a new UUID is new work,
not a safe retry of an uncertain old item.

Authenticated GET and POST `/api/queue` are retired with HTTP 410 Gone. The native
`queue_action` bridge is removed. Use matching 0.4.x UI/server/native components;
0.2.x queue clients are incompatible. The public 0.2.3 release remains unchanged
and still has its old behavior. See [version compatibility](version-compatibility.md).
