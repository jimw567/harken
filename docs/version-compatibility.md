# Version Compatibility

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

This checkout is development **0.4.0**, a breaking API change. The desktop/native
client, bundled web UI, and server must all be from the **0.4.x** release line
and report protocol version 1. Patch differences within that line may be
compatible, for example 0.4.0 and 0.4.1. Components from older release lines are
incompatible with 0.4.x even if they also report protocol 1. Settings > About shows each
component's exact identity.

The public **0.2.3** wheel and Windows installer remain old and unmodified. The
existing [published release](https://github.com/jimw567/harken/releases/tag/v0.2.3)
and download URLs still refer to 0.2.3, not development 0.4.0. No 0.4.0 release
asset is implied. To use the development architecture, install/build from the
current checkout and rebuild the native client; refreshing an old desktop UI
alone cannot update its compiled bridge.

## Private Socket Migration

Early development builds labeled 0.4.0 used a different SSH destination and
pairing format. They also lack the server-instance check required for cloud
voice requests. Version numbers alone cannot identify those builds. Replace
both ends together, including any browser forwards or proxy upstreams, and
follow the [transport migration](../SECURITY.md#transport-migration). For
prompt delivery, use Herdr 0.9.5 or a compatible [private socket API](integration-findings.md).
Older observations about working/running input do not establish socket compatibility.

## Required State and Always-Available Coordinated Sending

Every server startup requires an explicit `--state-dir` pointing to private
durable host-local storage outside HOME and temporary cleanup, owned by the
server account with mode `0700`. There is no implicit state directory, separate
sending switch, or read-only server mode. This startup/API change requires the
0.4.x release line across UI/server/native components. Reuse the same state
directory and journal across restarts; losing it loses durable duplicate
protection. Session authorization, identity checks, client compatibility, and
durable at-most-once dispatch safeguards remain mandatory.

## Breaking Queue Removal

Development 0.4.0 forwards ordinary prompts and screenshot references once to the
same CLI even while working/running. The native CLI owns input handling. The
Harken scheduler/UI is gone: authenticated GET/POST `/api/queue` return HTTP
410 Gone, and native `queue_action` is removed. There is no compatibility shim
that resends old queue work. Existing SQLite queue/attachment items stay intact,
paused and inert without automatic resend, migration, or deletion. Preserve the
private state directory and durable request UUIDs. See [migration](queue.md).

Versions must be valid X.Y.Z SemVer strings (optional valid prerelease/build
suffixes are accepted). Missing, malformed, or unknown legacy versions and
missing or mismatched protocols are rejected, not treated as compatible.
Incompatible components block sending and other mutations. Install a UI, client,
and server from the same major.minor line with the same supported protocol;
restart the server and reload/reconnect clients after upgrades. Reconnection
never replays input.

Patch releases must preserve API compatibility. Breaking API changes require
a minor-version bump (or major-version bump); protocol changes must also be
reflected in the explicit protocol version. Release metadata consistency checks
still require exact versions across components packaged from one release.
