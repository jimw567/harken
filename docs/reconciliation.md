# Delivery Acknowledgment and Reconciliation

Development 0.3.0 forwards ordinary prompts once directly to the same live CLI,
including while working/running. The CLI owns when to process them. Harken's
journal state `accepted`, displayed as **Sent to CLI**, is only Herdr transport
acknowledgment: it is not proof of native queue insertion, transcript observation,
execution, or completion. Harken cannot inspect or confirm the native queue.

## Conservative Transcript Evidence

For ordinary prompts, observation still requires exact text in the first
eligible user transcript record after the saved pre-dispatch offset. Substrings,
assistant activity, working/idle changes, and later matching turns are not a
substitute. Harken does not search later records to manufacture receipt evidence.
Commands have their own exact-envelope rules; see [Commands](commands.md).

Multiple inputs may be buffered by the CLI before a transcript update. They can
be combined or recorded differently. For shared-baseline buffered forwards, an
earlier receipt is never reused: even matching text can remain `accepted` rather
than observed under this deliberately conservative matcher. **Observed** means only
matching saved transcript evidence, never proof the work completed. Identity and
transcript replacement/truncation checks still fail closed.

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
500 ms inline transport spacing under Harken's lock reduces rapid text/Enter
collisions, but does not guarantee lossless delivery or serialize terminal typing
and other controllers.
No intentional draft clearing or interrupt is part of ordinary submission.
Avoid concurrent terminal input and pane changes. This documentation update did
not run tests, inspect live session transcripts, or reconcile any live request.
