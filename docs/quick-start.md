# Quick Start

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Harken is a browser or desktop window into existing terminal coding sessions. It does not start an agent. These instructions distinguish development 0.4.0 from the unchanged published 0.2.3 beta. Development 0.4.0 is a breaking API requiring matching 0.4.x UI/server/native components. Every server starts with coordinated sending available and requires an explicit private durable `--state-dir`; there is no read-only server mode. Use a trusted Linux session host.

## Install and Start

If upgrading from TCP, follow [transport migration](../SECURITY.md#transport-migration)
before stopping the old server.

Requirements: Linux, Python 3.10 or newer, Herdr 0.9.5 or a compatible [private prompt socket](integration-findings.md), and an existing supported session. For development 0.4.0, install from this source checkout:

```sh
python -m pip install .
harken-server --version
harken-server --allow-session SESSION_UUID --state-dir /ABSOLUTE/PRIVATE/STATE_DIR
```

Replace the state-directory placeholder with a durable, private host-local
directory outside HOME and temporary cleanup, owned by your account with mode
`0700`. It is required even if you only intend to read conversations. Keep the
same directory across restarts; losing it loses durable duplicate protection.

Refresh the bundled UI and rebuild a matching 0.4.x native client if using
desktop. There is no 0.4.0 release download implied here. The following URL
installs only the old, unchanged published 0.2.3 wheel:

```sh
python -m pip install --upgrade https://github.com/jimw567/harken/releases/download/v0.2.3/harken_server-0.2.3-py3-none-any.whl
```

The old Windows 0.2.3 installer remains on the same
[release page](https://github.com/jimw567/harken/releases/tag/v0.2.3) and requires
a 0.2.x server, not this development server.

Harken lists only Claude sessions that Herdr reports with a session ID, which needs the Herdr Claude integration. Run `herdr integration install claude` once, then restart or resume existing Claude sessions. The server prints a warning at startup if the integration is missing.

Replace `SESSION_UUID` with the exact session identifier from `herdr --session main agent list`. Repeat `--allow-session` for more sessions. Alternatively, replace `--allow-session SESSION_UUID` with `--discover` to explicitly authorize discovery and selected-thread access to supported sessions for your account; keep the required `--state-dir`.

Default startup prints the private socket path and client URL without a credential.
Use the updated desktop client or set up one of the transports below **before**
opening the browser URL. Add `--show-token` privately at startup for the browser
`/#token=...` URL and desktop `UID:token` code. On Windows and macOS, enter
just the token after `#token=` or use the full desktop code. See
[migration](../SECURITY.md#transport-migration). `--qr` and `--qr-file` are also
explicit credential-bearing pairing outputs; see [QR setup](mobile-browser.md).
Anyone holding the token can access allowed conversations and enabled actions.
Do not share it, log it, or include it in screenshots.

The server stores a high-entropy random 43-character base64url token from
`secrets.token_urlsafe(32)` in state-dir `auth-token`, owned by your account with
mode `0600`. Normal startup reuses it, so running clients retain their credential
and can reconnect after routine restarts with the same state directory. Older
ephemeral tokens are not imported. Transport migration reuses an existing
persistent token with the same private state directory. A state-directory
lock prevents concurrent servers sharing it; a failed listener bind does not
rotate the token.

To revoke the token, explicitly start with `--rotate-token`. When the new server
starts, all clients need the new token; combine with `--show-token` or a QR option
for explicit pairing output. In an existing browser tab, use Settings >
Connection, paste only the new token, and click Reconnect. Missing credentials
show Pair this device; an actually rejected saved token shows Update token.
Connection failures show a retry notice without requesting a new token. Sign out
with Forget this device on shared devices; closing a remembered tab is not logout.

On the trusted browser device, use OpenSSH with the exact socket path printed
by your server (replace 1000 below with the remote account UID):

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:4317:/run/user/1000/harken-4317.sock USER@HOST
```

Open the explicit pairing URL through that forward. Use a trusted browser/device.
The token defaults to origin-scoped tab-session `sessionStorage`. On your private
phone, enable **Settings > Connection > Remember this device** to save the verified
token in `localStorage` for later tabs/browser sessions. This grants browser users
access to your coding sessions; do not enable it on shared devices. **Forget this
device** signs out this tab and removes persistence, preserving drafts/receipt IDs.
Private mode, cleared site data, or a different browser/home-screen app/origin may
still require pairing. Keep your private QR/password-manager copy as a fallback.
Native desktop tokens remain in memory only; no OS credential vault is added.

For direct browser access without an SSH forward, use an optional trusted HTTPS
reverse proxy and the exact `--public-origin` on an approved private LAN/VPN.
Both routes keep token authentication; forwarding requires no certificate.
Persistent authentication adds no unauthenticated API or change to Host/Origin
guards. Follow the
[remote browser guide](mobile-browser.md) for certificate, proxy, and phone setup.

## Browser Controls

![Connection settings with an empty token field and Reconnect button](images/connection-settings.png)

Synthetic 0.4.0 browser fixture. Use Settings > Connection after explicit token
rotation, not every routine restart. The pictured password field is empty; no
real credential is shown.
See the [illustrated UI tour](ui-tour.md) for desktop, phone, screenshot-paste,
thread-switcher, and voice examples.

## Coordinated Sending and State

Coordinated sending is available whenever the server is running; no additional
startup switch or restart is needed to enable it. Requests still require
session authorization, client compatibility, identity, and delivery checks.
The required private state directory contains sensitive prompts, delivery
records, and screenshots. File permissions are not encryption.

Select the intended session and verify its identity. Click Send once. Development
0.4.0 forwards ordinary text and screenshot references directly to the same CLI,
even while working/running; the native CLI owns when to process them. Commands,
whitelisted skills, and model selection remain idle/done-only with no earlier
unconfirmed accepted input; exact argument-free `/compact` submits directly
without an additional Harken confirmation. Do not type in the terminal or use
other controllers concurrently: Herdr's immediate bracketed paste
and delayed Enter retain a terminal draft race despite inline transport spacing.

`accepted` / **Sent to CLI** is transport acknowledgment, not native enqueue,
observation, or execution. Acknowledged ordinary receipts use distinct exact-text
records in journal order; combined input may remain unobserved. Unknown acknowledgment blocks fresh sends for up to
30 seconds; unconfirmed notifications expire without replay or proof of failure
or success. Duplicate UUIDs never dispatch again, even after restart. Inspect the
terminal before deciding to repeat related work.

There is no Harken scheduler, queue UI, or native queue inspection/cancellation.
Stop requests one Escape with identity checks/cooldown and no retry, not native
queue cancellation. Legacy SQLite queue/attachment items stay intact, paused and
inert without automatic resend, migration, or deletion. GET/POST `/api/queue`
return 410 Gone; native `queue_action` is removed. See [migration](queue.md).

Voice and screenshots are optional. Review provider setup and privacy before enabling voice; hosted transcription sends audio to the configured provider. Screenshots stay in the composer until Send and then become private host files referenced by the CLI, not native inline attachments.

See [Known Limitations](known-limitations.md), [Queues](queue.md), [Dictation](dictation.md), and [Screenshots](screenshots.md). Release checks cover synthetic API/media/agent fixtures and a clean-wheel installation smoke test. They do not replace real-device microphone, iPhone, or live CLI validation. Start with a small, informed beta group.
