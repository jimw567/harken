# Delivery Acknowledgment and Reconciliation

**Hands-free. Automate. Relax. Keep Execution Nimble.**

Development 0.4.0 forwards ordinary prompts once directly to the same live CLI,
including while working/running. The CLI owns when to process them. Harken's
journal state `accepted`, displayed as **Sent to CLI**, is only Herdr transport
acknowledgment: it is not proof of native queue insertion, transcript observation,
execution, or completion. Harken cannot inspect or confirm the native queue.

## Conservative Transcript Evidence

Observation requires exact text after the saved pre-dispatch offset. For
acknowledged ordinary forwards (`accepted`), reconcile older requests first,
skip transcript UUIDs already claimed by another request in the same session,
and scan past unrelated input. This supports buffered prompts with shared or
different baselines without reusing an earlier receipt. Expired acknowledged
forwards can reserve delayed matching UUIDs without changing their `discarded`
state or reviving a notification. If their baseline is unavailable, one exact
candidate after the newer baseline is conservatively reserved per older send;
a distinct next candidate can establish the newer receipt. Expiry alone never
donates an older send's record. Expired unknown transport outcomes do not gain
this acknowledged-forward reservation behavior. Commands and unknown
transport outcomes still require the first eligible user record; they cannot
skip interleaved input. Commands also have exact-envelope rules; see
[Commands](commands.md).

Multiple inputs may be buffered, combined, or recorded differently by the CLI.
Substrings, assistant activity, and working/idle changes never prove receipt.
**Observed** means matching saved transcript evidence only, not native queue
acceptance, execution, completion, or proof of origin. Identity and transcript
replacement/truncation checks still fail closed.

## Thirty-Second Notification Policy

Unconfirmed delivery notifications expire after 30 seconds. An unknown
acknowledgment blocks fresh sends for up to that window; expiry releases that
pending gate without retrying the old input. Commands, whitelisted skills, and
model changes remain blocked while an earlier accepted input is unconfirmed,
as well as whenever the session is not idle/done.

Expiry is not proof of failure, success, native queue removal, or cancellation.
There is no Resolve delivery dialog, Confirm received action, manual bypass, or
automatic replay. Check the original terminal before deciding to send related
work again. A new UUID represents a new action and could duplicate work already
accepted by the CLI.

Request UUIDs and payload digests remain in the durable private journal even
after a notification expires. A duplicate UUID never dispatches again, including
after restart or an unknown outcome. Reconnect does not resend prompts. Keep the
same state directory and journal intact; deleting it defeats duplicate protection.

Legacy Harken queue/attachment items remain preserved, paused and inert, with no
automatic resend, migration, or deletion. There is no Harken scheduler to resume.
See [CLI-owned handling and migration](queue.md). Stop agent sends one Escape
without retry and does not promise to cancel anything already buffered by the CLI.

This remains coordinated control, not atomic safe concurrent control. Herdr
0.8.0 writes bracketed-paste text immediately and schedules Enter 300 ms later;
500 ms inline transport spacing reduces rapid text/Enter collisions. The pacing
wait releases Harken's journal/interrupt locks, then rechecks under the dispatch
lock; an in-flight Herdr call itself remains serialized. This does not guarantee
lossless delivery or serialize terminal typing and other controllers.
No intentional draft clearing or interrupt is part of ordinary submission.
Pending input after Stop remains under CLI control. If the native CLI restores
queued input into its composer, Herdr can insert the next send into that draft;
Harken cannot inspect or safely clear it. Check the original terminal after an
interrupt before sending related input. Avoid concurrent terminal input and pane
changes.
