# Install the server wheel

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Distribution name and command: `harken-server`. Wheel filenames use underscores
because the Python wheel standard normalizes distribution names.

Requires Python 3.10+ on a POSIX/Linux host, with Herdr installed and available
on PATH. Installing the wheel does not install/start Herdr or launch an agent.
The wheel includes the browser UI and third-party notices. No speech models,
audio, credentials or journals are bundled.

## Development 0.4.0 Versus Published 0.2.3

If upgrading from TCP, follow [transport migration](../SECURITY.md#transport-migration)
before stopping the old server.

The URLs below still install the old, unmodified public 0.2.3 packages. They do
not provide development 0.4.0, and no 0.4.0 release asset is implied. For current
development use `python3 -m pip install .` from this checkout, restart the server,
refresh its UI, and rebuild a matching 0.4.x desktop client if used. The 0.4.x API
is incompatible with 0.2.x UI/server/native components. Use Herdr 0.9.5 or a
compatible private prompt socket. See [compatibility](version-compatibility.md).

## Full URL installation (Published 0.2.3)

pip can install a wheel directly from a publicly downloadable HTTPS URL:

```sh
python3 -m pip install 'https://github.com/jimw567/harken/releases/download/v0.2.3/harken_server-0.2.3-py3-none-any.whl'
```

The URL targets the 0.2.3 beta wheel. For GitHub Releases, use the wheel asset's
browser download URL, not a release HTML page or an Actions artifact ZIP. Optional speech dependencies can use a direct reference:

```sh
python3 -m pip install 'harken-server[local-stt] @ https://github.com/jimw567/harken/releases/download/v0.2.3/harken_server-0.2.3-py3-none-any.whl'
```

Use a virtual environment appropriate to your host. A separate model download
and HARKEN_WHISPER_MODEL_DIR are required for local STT; see dictation.md.

## Run

```sh
harken-server --version
harken-server --discover --state-dir /ABSOLUTE/PRIVATE/STATE_DIR
```

These startup instructions apply to development 0.4.0 installed from this
checkout. Replace the placeholder with a durable, private host-local directory
outside HOME and temporary cleanup, owned by your account with mode `0700`.
Every startup requires explicit `--state-dir`, including browsing/search-only
use; there is no silent directory choice, read-only server mode, or automatic
service startup. Coordinated sending is always available, subject to session,
identity, compatibility, and delivery checks. Keep the same state directory
across restarts: losing the journal loses durable duplicate protection.

Default startup prints the client URL and private socket without credentials.
Use [the new forward](../SECURITY.md#transport-migration) before opening the URL.
For initial pairing, add `--show-token` for a private browser URL and desktop
`UID:token` code (default port). `--qr` and `--qr-file` are also explicit
credential-bearing pairing outputs. Protect the token, URL, and QR like a
password; see [remote browser setup](mobile-browser.md).

An absent state-dir `auth-token` is created with a high-entropy random
43-character base64url token from `secrets.token_urlsafe(32)`, owned by the server
account with mode `0600`. Normal startup reuses it. Running clients retain their
credential and can reconnect after routine restarts with the same state directory.
Older ephemeral tokens are not imported. Keep the same private state directory
and browser origin when migrating from TCP to retain existing grants.
Explicit startup with `--rotate-token` invalidates the old token when the new
server starts, so all clients must pair with the new token. Add `--show-token` or
a QR option for explicit pairing output. A state-directory lock prevents
concurrent servers using the same directory; a failed listener bind does not
rotate the token.

Browser tokens default to tab-session `sessionStorage`. Explicit **Remember this
device** in Settings > Connection saves a same-origin verified token in
`localStorage` for later sessions; use only on private trusted devices. **Forget
this device** removes remembered/current-tab grants without deleting drafts or
receipt IDs. Browser data clearing/private mode or a separate browser/app/origin
may still require pairing; retain a private QR/password-manager fallback. Native
desktop tokens remain in memory only; no OS vault is added. There is no new unauthenticated
API; Host/Origin guards and private-network HTTPS requirements are unchanged.

## Build

```sh
python3 -m pip install build
python3 -m build --wheel
```

Builds should run in a scratch staging directory if the checkout must stay free
of generated output. Current development output:
`dist/harken_server-0.4.0-py3-none-any.whl` (use the actual checkout version).
Publishing a release asset is a separate explicit action; no PyPI upload occurs.

Validation includes an isolated wheel installation with bundled UI/license
checks, package imports, --version/--help, and launching the installed CLI against
synthetic Herdr metadata to check token authentication and HTTP assets. The release
workflow also installs its freshly built wheel in a clean environment. A draft
release's asset URLs do not become generally downloadable until it is published.
