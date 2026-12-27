# Remote browser access (desktop and mobile)

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Harken uses the same browser UI and bearer-token authentication on desktop and
mobile. Current development 0.4.0 requires matching 0.4.x components; published
0.2.3 packages remain unchanged. See [compatibility](version-compatibility.md).
Choose either path below; HTTPS is optional, not a replacement for SSH.
Both routes end at the Linux user's private Unix socket. See [migration](../SECURITY.md#transport-migration).
Use the exact socket path printed at startup, replacing example UID 1000 below.

| Path | Browser address | What you manage |
| --- | --- | --- |
| SSH local forwarding | `http://127.0.0.1:4317` | An SSH connection on the browsing device; no certificate needed |
| Direct private-network HTTPS | `https://harken.example.com:8443` | Reachable DNS, trusted issued certificate, reverse proxy, and network policy |

All hostnames and non-loopback addresses below are documentation placeholders.
Replace them with your own approved configuration. Harken does not install or
start a proxy, obtain certificates, change DNS/firewalls, or manage VPN access.

On phones, the composer is tap-to-type in portrait and landscape. Switching
threads, returning from Settings/search, and refreshing results do not focus it
automatically, so the on-screen keyboard does not cover results while browsing.
Drafts are preserved; tap the composer when ready to type.

## Option 1: SSH forwarding to the private socket

Start the server on the session host:

```sh
harken-server --discover --state-dir /ABSOLUTE/PRIVATE/STATE_DIR
```

Replace the placeholder with a durable, private host-local directory outside
HOME and temporary cleanup, owned by your account with mode `0700`. Every server
startup requires explicit `--state-dir` and has coordinated sending available;
there is no read-only server mode. Reuse the same directory across restarts to
preserve sensitive delivery records and durable duplicate protection.

Use the exact socket path printed by Harken in both examples below. `1000` is
an example Linux user ID, not a default. On the trusted computer where the
browser runs, keep a local forward open:

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:4317:/run/user/1000/harken-4317.sock USER@HOST
```

Default startup prints the socket and client URL without a credential. For
initial pairing, add `--show-token` to the startup command and privately open the
printed `http://127.0.0.1:4317/#token=...` URL through the forward. Do not add
`--public-origin` for this path. HTTP is confined to loopback; SSH protects the
network hop. No TLS certificate is required. Browser microphone permission is
still required; loopback is treated as a potentially trustworthy context by
supporting browsers.

On a phone use an SSH app that supports remote Unix sockets, or use option 2.
Keep the forward connected. The phone's `127.0.0.1` is the phone, not the server.
Harken does not create or keep the tunnel alive, and iOS can suspend the SSH app.
Do not forward the backend port onto a network interface.

## Option 2: Direct corporate/private LAN or VPN HTTPS

This path lets desktop browsers and iPhone Safari open the same HTTPS URL
without a local SSH forward. Keep it reachable only on your approved private
LAN or VPN; do not expose it to the public Internet by default.

### DNS and certificate trust

Arrange DNS and routing so the browsing device can reach the chosen proxy
hostname and port. The example origin is `https://harken.example.com:8443`.
Use an issued certificate whose subject alternative names include your actual
hostname, with its complete intermediate chain and matching private key.
A publicly trusted certificate or an organization-issued certificate can work,
but the browser/device must trust its issuing CA.

Do not assume corporate CA trust is automatically installed on personal or
managed phones. Follow your device administrator's enrollment/trust procedure.
For a manually installed CA profile on iOS, full trust may also need enabling
under Settings > General > About > Certificate Trust Settings; management
policies can control or prohibit this. Distribute only CA certificates, never
CA private keys. Do not bypass TLS warnings or disable certificate checking.
An untrusted HTTPS certificate is not a supported microphone setup.

Keep the issued full chain, private key, and proxy configuration host-local,
owned by the account running the proxy, outside HOME and temporary directories.
For example, use `/scratch/$USER/harken-tls` with directory mode `0700` and
file mode `0600`, including `fullchain.pem` and `privkey.pem`. This is an example
storage location, not automatic provisioning; ensure your host's storage and
renewal policy keep the files available. Never put keys, tokens, or private
certificate resources in this repository.

### Start Harken with the exact browser origin

```sh
harken-server --discover --state-dir /ABSOLUTE/PRIVATE/STATE_DIR --public-origin https://harken.example.com:8443
```

The backend still listens only on the private Unix socket; `--public-origin` declares
which HTTPS browser origin is trusted and used in the printed base URL and any
explicit pairing output. Add `--show-token` for an initial private fragment-token
pairing URL, or use the explicit QR outputs below. `--public-origin` does not
enable TLS or start a network listener. The bearer token is still required for
every API request. Coordinated sending is available on every
server startup; HTTPS does not bypass session, identity, compatibility, or
delivery checks. The same explicit private durable `--state-dir` is required
for SSH and HTTPS access.

Only an HTTPS origin is accepted: no trailing slash, path, query, fragment,
userinfo, wildcard, percent escapes, or whitespace. Hosts are normalized to
lowercase and port 443 is omitted. Use the printed normalized URL. Nondefault
ports such as `8443` must match exactly in the browser, proxy, and server option.
Forwarded headers never determine authentication trust.

### Example user-managed Caddy proxy

Run the proxy as the same OS user on the same host as Harken. Do not relax
socket or directory permissions for a separate proxy account. This is a configuration template,
not a deployed service. `192.0.2.10` is an RFC 5737 documentation address:
replace it with the host's actual approved LAN/VPN interface address, and
replace the example hostname. Bind only that interface, not `0.0.0.0`.
Permit the intended private network/VPN clients through the normal firewall
policy; a fixed phone IP is not required. Keep backend port 4317 off the network.

The following uses an already-issued certificate, with no automatic issuance,
redirect listener, administration endpoint, or persisted runtime configuration.
`{$USER}` is Caddy's environment substitution; set it to the account owning the
files, or replace the paths explicitly for an administrator-managed service.

```caddyfile
{
    admin off
    auto_https off
    persist_config off
    servers {
        strict_sni_host on
        protocols h1 h2
    }
}

https://harken.example.com:8443 {
    bind 192.0.2.10
    tls /scratch/{$USER}/harken-tls/fullchain.pem /scratch/{$USER}/harken-tls/privkey.pem
    reverse_proxy unix//run/user/1000/harken-4317.sock {
        header_up Host 127.0.0.1:4317
    }
}
```

The upstream Host is deliberately fixed to `127.0.0.1:4317`. Preserve the
browser's original `Origin` and `Authorization` headers; Caddy does so by default.
Use the same rules with other proxies. Do not rewrite Origin to loopback, strip
the bearer token, add permissive CORS, or derive trust from forwarded headers.
TLS terminates at the proxy; the HTTP hop uses the private socket.

No access logging is enabled in this example. Do not add credential/header
logging, URL-fragment capture, or debug logging that reveals tokens or
conversation data. Proxy startup, certificate renewal/reload, service lifecycle,
and firewall deployment remain user- or administrator-managed, not built into
Harken. Validate the configuration and certificate trust before opening the
server's private HTTPS URL on a device.

## Private URLs, QR codes, and reconnecting

The server keeps its random bearer credential in `auth-token` inside the required
private state directory. The file is owned by the server account with mode
`0600`; the directory remains mode `0700`, durable, host-local, and outside HOME
and temporary cleanup. An absent file is initialized with a high-entropy random
43-character base64url token from `secrets.token_urlsafe(32)`. Normal startup
reuses it. A state-directory lock prevents concurrent servers using the same
directory, and a failed listener bind does not rotate the credential.

Default startup prints the client URL and socket without credentials. Explicitly add
`--show-token` at startup when you need a private pairing URL containing
`/#token=...`, never an HTTP query. Open it privately; do not paste it into shared
chat, logs, or screenshots. The UI removes the fragment and defaults to keeping
the token in origin-scoped `sessionStorage` for this tab. Closing the tab/browser
may lose it.

### Remember sign-in on your phone

1. Open the private pairing URL/QR in the browser or home-screen app you will use.
2. Open **Settings > Connection** and enable **Remember this device**.
3. Wait for the confirmation that this browser will remember sign-in. Harken
   verifies the current token with this same server before saving it.

When reconnecting through the token field, check Remember this device before
Reconnect to save the newly verified token too. Persistence is off by default:
opening a pairing link alone never opts you in. A different link token must pass
same-origin `verifyBrowserToken()` before Harken clears the previous remembered
grant. An old/rejected link, network failure or malformed health response leaves
that grant unchanged. A verified replacement stays tab-only until fresh opt-in;
late verification never erases another tab's newer Remember/Forget decision.

This stores a bearer credential in this origin's `localStorage`, not an encrypted
vault. Anyone using this browser profile or able to execute same-origin scripts
can obtain the token and control the allowed sessions. Use only on your private
trusted phone. Unchecking removes the remembered grant while leaving this tab
signed in. **Forget this device** removes both remembered and current-tab grants
and signs out; it preserves drafts and receipt IDs, sends no prompt and does not
rotate/revoke the server token. Other already-open signed-in tabs remain signed
in until closed/forgotten; rotate on the server to revoke a leaked credential.

Use the same browser/home-screen app and exact HTTPS address each time. Safari,
other browsers and home-screen web apps can have separate storage. Private mode,
clearing site data, device policies or browser eviction can still lose a grant.
Moving between SSH/HTTPS origins requires pairing again. Keep the original
private QR or your own password manager as a fallback. Native desktop
authentication remains in process memory only; no OS credential vault is added.

For a scannable terminal QR, install the optional `harken-server[qr]` extra
using your normal package installation process and add `--qr` to either server
command. `--qr-file PATH` explicitly writes a pairing QR file. These are
credential-bearing outputs even without `--show-token`; protect QR files and
screenshots like passwords. QR generation is local and encodes the exact private
fragment-token URL. No QR website or external service receives it. A missing
optional dependency fails before the listener starts. Without `--public-origin`,
start the phone's local SSH forward on the same port before scanning: the QR
points to the phone's loopback address. Camera decoding depends on terminal font,
contrast, and size; explicit `--show-token` output provides the URL fallback.

Startup creates a persistent credential only if absent; it does not import old
ephemeral tokens. When [migrating from TCP](../SECURITY.md#transport-migration),
keep the same private state directory and HTTPS origin. Reload the same tab
without clearing browser storage to keep its grant.
Thereafter a routine restart with the same state directory reuses the token:
running clients retain their credential and can reconnect without a new token.
This does not guarantee continuous connectivity through iOS suspension or a
failed SSH/VPN connection.

To revoke a token, explicitly add `--rotate-token` on startup. The old token
becomes invalid when the new server starts; all clients need the new credential.
Combine it with `--show-token`, `--qr`, or `--qr-file` for explicit pairing output.
For example, for a user-managed private HTTPS deployment:

```sh
harken-server --discover --state-dir /ABSOLUTE/PRIVATE/STATE_DIR --public-origin https://harken.example.com:8443 --rotate-token --show-token
```

After rotation, to reuse an existing browser tab:

1. Open Settings > Connection.
2. Paste only the new token into **New Harken server token**, not the full URL.
3. Click **Reconnect**, beside the field in the compact connection row.

On HTTP 401, the main conversation distinguishes **Pairing required** (no token
saved in this browser, with a **Pair this device** button) from a nonempty saved
token rejected by the server (with **Update token**). Missing browser storage does
not mean the server generated a new token. Network failures and timeouts instead show a persistent
`Connection lost - retrying...` notice above the conversation, even with the
phone sidebar closed, and retry without changing the token. HTTP server errors
show a distinct request-failure notice. Settings > Connection remains available.

The password field clears after submission or closing Settings. Harken checks
the candidate against `/api/health` on the existing origin only, without URL
tokens or redirects. A rejected token leaves the saved token untouched. A valid
token replaces this tab's saved token and reloads the same tab, rechecking
version compatibility. Saved drafts, selection, and pending request IDs remain;
no prompt is retried. Development 0.4.0 has no Harken scheduler or queue UI;
legacy queue/attachment items remain intact, paused and inert. Local screenshot previews and page-only
conversation history are lost on reload. The native desktop client continues
to use its existing SSH connection form.

## Sanitized browser screenshots

These 0.4.0 screenshots use synthetic conversation and settings fixtures at
phone-width and desktop layouts. They contain no real session content or usable
credentials. They illustrate the UI, not real iPhone Safari, microphone,
certificate, VPN, or native desktop runtime validation.

![Synthetic phone-width browser conversation](images/mobile-conversation.png)

Synthetic phone-width browser fixture: conversation and composer.

![Synthetic phone-width browser thread navigation](images/mobile-threads.png)

Synthetic phone-width browser fixture: Threads navigation.

![Synthetic browser Connection settings](images/connection-settings.png)

Synthetic browser fixture: Settings > Connection token field and Reconnect row.

![Synthetic browser Voice settings](images/voice-settings.png)

Synthetic browser fixture: Settings > Voice; not evidence of device audio capture.

## Security and iOS behavior

Persistent authentication adds no unauthenticated API or token-retrieval route.
All API routes require the same bearer token; there is no query-token auth and
no wildcard CORS. Host and Origin guards remain unchanged. POST Origin must exactly equal the configured HTTPS origin or
the actual loopback HTTP origin/port (`localhost` or `127.0.0.1`). Wrong and null
origins are denied. Browser fetch metadata with a missing Origin is denied;
authenticated native clients without Origin/fetch metadata remain supported.
Host is allowlisted independently, never reflected into the Origin policy.

Safari microphone access requires a trusted secure context and explicit user
permission. Permissions-Policy allows only this origin's microphone and disables
camera and geolocation. There is no WebSocket dependency: the UI polls. Local
speech-to-text runs on the Harken server host, not the iPhone. The selected
provider determines whether audio is sent to an external STT service.

Keep Safari in the foreground while recording. iOS can suspend background tabs,
lock-screen capture, timers, audio, hands-free loops, and SSH/VPN apps;
uninterrupted background listening or tunnel connectivity is not promised.
Stop recording before switching apps. Enabling hands-free requests a Screen Wake
Lock while the page is visible and shows whether keep-awake is active. It remains
requested during transcription, CLI work, and readback; Stop/thread change/
disconnect/page exit release it. Backgrounding releases it, and returning requests
it again only while hands-free remains enabled. Unsupported/blocked/revoked locks
show a screen-may-lock notice without disabling hands-free or retrying every poll.
This does not change iPhone Auto-Lock settings or override manual lock, battery
policy, device management, or browser rejection. Keep-awake is not background
execution. The mobile Threads button opens navigation; selecting a thread or
Close threads closes it. Desktop sidebar resizing remains available.

No live network endpoint, real iPhone microphone capture, or certificate
installation is part of the repository's automated tests. Validate your own
DNS/routing, trusted HTTPS, microphone permission, and foreground/background
behavior on the intended device after deployment.
