# CLI model selection

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Open the model picker using the CLI/model button directly in the composer on
desktop and phones, without opening the phone's `+` More menu. The picker retains its
searchable provider/model interaction on both layouts. A persistent **Last reported
model** summary stays visible above the choices, even when that model is absent
from the configured catalog or a search has no matches. This is recorded session
metadata, not a guarantee of the next response's model. Pending requested or
unconfirmed changes are shown separately. Opening the phone picker does not
automatically focus search or summon the keyboard.

Tapping a configured choice only stages it. Review its name and exact model ID,
then choose **Change model** to send the request, or **Cancel** to discard it.
Closing the picker, switching threads/providers, reconnecting, or changing the
bound project discards the staged choice. Confirmation rechecks the original
connection/thread binding, catalog membership and normal idle/delivery gates.
This deliberate two-step picker behavior applies on desktop as well as phones.
The explicit composer `/model ID` command remains a direct dedicated operation;
`/model` without an ID only opens the picker.

For a warm-cache warning after selection, the optional [structured input
relay](input-relay.md) lets you confirm or cancel the original switch in
Harken. Do not send the model command again.

Harken loads
modelPicker.options from the CLI's user settings, then project settings and local
project settings for the selected session. It reads only model/label/description
entries and replaces no settings.
No private catalog values are committed or sent to an external model-list API.

Only configured entries are shown: no hard-coded provider defaults or invented
catalog. A CLI may add built-in/account-specific choices not exposed in settings;
those cannot currently be enumerated. This is not guaranteed complete parity
with every CLI's /model menu.

In development 0.4.0, click a model only while the session is idle/done, the
connection is compatible and authorized, and no earlier accepted input remains
unconfirmed. Coordinated sending is available from server startup. Ordinary prompts
can be forwarded while working/running, but model changes cannot. A dedicated
operation validates membership in the current catalog and sends the exact
/model MODEL command through the coordinated, durable no-retry path. Arbitrary
/model text remains blocked in general sending. Nothing is scheduled for later
and no new agent starts.

The selection is requested, not immediately confirmed. The CLI may reject a
configured model due to account access, runtime overrides, or provider limits.
The composer initially marks the selection `(requested)`. For Claude, the marker
clears automatically when a fresh transcript read reports a response-model
timestamp after the server-recorded request time, or after the exact observed
native model command's timestamp. The device clock is not used. The composer then
shows the last response's model, even if it differs from the request; the picker
explains a mismatch rather than claiming the switch succeeded. An old matching
response, a command receipt alone, missing timestamps, or another thread's reply
do not clear it. A definite rejection clears the pending marker and leaves its
explanation in the picker. Unknown/expired delivery is marked `(unconfirmed)`,
never success or permission to retry. Saved Codex settings can mark a request
`(confirmed)`; a later recorded turn after the server request timestamp clears
that temporary indication (older servers can use the pre-request turn timestamp
with a confirmed settings receipt). Settled receipts do not re-arm a pending marker.
Request presentation is memory-only, bound to the connection and thread/project,
and reset on disconnect or page reload. It never changes receipt/send gates.
The picker keeps last-response model metadata separate. After the next assistant
response, its model ID is evidence of the model used for that response only.
No prompt is automatically sent to test a change, and uncertain requests are not
replayed. A transport acknowledgment is not proof that buffered CLI input will
use the selected model. Harken cannot inspect, reorder, or confirm a native queue;
inspect the original terminal. Legacy Harken queue/attachment items remain intact,
paused and inert, with no automatic resend, migration, deletion, or Resume.
Managed settings, CLI launch flags, and extra built-in/account-specific choices
are not yet resolved. Model changes retain identity checks, durable deduplication,
and residual terminal-draft races. Avoid terminal typing and other controllers.

Tests use synthetic catalogs and mocked CLI calls; live switching is untested.
Restart the development 0.4.0 server and refresh its matching UI. Native desktop
requires a matching rebuilt 0.4.x client with model_select IPC support. Published
0.2.3 packages are unchanged and incompatible with the 0.4.x API.
