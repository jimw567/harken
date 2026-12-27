# Security scope

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Harken is a developer preview, not a multi-tenant service or a security boundary
against other processes running as the same operating-system user.

## Deployment

- Keep the Harken server on its private Unix socket. Use SSH forwarding from a
  trusted client or a same-account VPN-reachable HTTPS proxy with a trusted
  certificate. Read [transport migration](#transport-migration) before upgrading.
- Protect the persistent bearer token, pairing URL, and QR. Possession authorizes
  reading allowed sessions and coordinated control under the CLI account, including
  prompt submission, interruption, and PR-action requests. Every server startup
  enables these actions; there is no read-only mode or `--enable-send` switch.
  Restarting does not revoke a leaked credential. If a token, pairing URL, or QR
  is shared with anyone not authorized to control these sessions, stop the server
  and restart with `--rotate-token`; all clients must pair with the new token.
  Never rely on a routine restart for revocation. Default
  startup prints the socket and client URL without credentials; `--show-token`, `--qr`,
  and `--qr-file` are explicit credential-bearing pairing outputs.
- Keep the required private durable host-local `--state-dir` outside HOME and
  temporary cleanup, owned by the server account with mode `0700`. Its
  `auth-token` is owned by the same account with mode `0600`, generated with
  `secrets.token_urlsafe(32)` as a high-entropy random 43-character base64url token.
  Normal startup reuses it. Only a missing token file triggers automatic creation;
  older ephemeral tokens are not imported. Follow the migration steps below when
  upgrading from TCP. Explicit `--rotate-token` startup invalidates the old
  token when the new server starts; all clients need the new credential. A
  state-directory lock prevents concurrent servers sharing it, and a failed
  listener bind does not rotate the token.
- Running clients retain their credential across routine server restarts and
  can reconnect without a new token. Browser authentication defaults to
  tab-session `sessionStorage`. Explicit **Remember this device** stores only a
  token verified against this same origin in `localStorage`, allowing new tabs
  and later browser sessions to reconnect. It is not encrypted or an OS vault:
  anyone with browser-profile access or same-origin script execution can obtain
  the bearer token and control allowed sessions. Use it only on a private trusted
  device, never a shared browser. **Forget this device** removes both this tab's
  token and the remembered grant, not server authorization, other already-open
  tabs, drafts or receipt IDs. Server rotation is still required to revoke a
  leaked credential everywhere. Clearing browser data/private mode or changing
  browser/home-screen app/origin can require pairing again. Native desktop
  tokens remain in process memory only. No unauthenticated API, relaxed
  Host/Origin checks or private-network HTTPS exception is added.
- The server validates Host independently and requires exact configured browser
  POST origins. Do not add permissive CORS, arbitrary forwarded-header trust,
  unauthenticated tunnels, or disabled TLS verification.
- Each user needs a separate OS account, server process and private state
  directory. Use a trusted personal client: its local forwarding port must not
  be accessible for substitution by untrusted accounts or processes.
- Preserve WebView/browser microphone prompts and OS privacy settings. Never
  automatically grant permissions or load untrusted pages into privileged IPC.

Music uploads have a 180-second total monotonic body deadline as well as bounded
socket reads. Incremental bytes do not renew the deadline. A timed-out upload
closes its connection, releases the upload slot and removes only its temporary
reservation; saved tracks remain intact and no retry is automatic.

## Transport migration

The Linux server no longer binds TCP. It uses `/run/user/<uid>/harken-4317.sock`
(mode `0600`) in the login account's private runtime directory (mode `0700`).
The root-owned `/run` and `/run/user` parents must not be writable by other
users. Missing runtime directories, unsafe paths and occupied sockets fail
closed. Have the administrator provision a normal login runtime directory
if necessary. Do not change directory permissions or put durable state there.

1. Disconnect old desktop clients. Disable old TCP forwards and remove the old
   proxy upstream **before** stopping the old server. Never leave a client or
   proxy targeting a vacant TCP port. Keep the trusted HTTPS origin unchanged;
   pause proxy traffic during cutover rather than redirecting to another site.
2. Install the matching server, browser assets and desktop build. Start normally
   with the same private state directory and public origin. This preserves the
   persistent token, history and duplicate-delivery journal. Reload the same
   browser tab to retain a tab-only grant. Do not clear site data. Rotation is
   not required by the transport change. If exposure is suspected, revoke the
   token as described above. Use `--show-token` privately only if needed.
3. On Windows or macOS, enter the same server token as in the browser, not
   the URL. Use the SSH account running Harken. The app first runs the fixed
   `/usr/bin/id -u` command over host-key-verified SSH without forwarding or
   sending the token. Failed or ambiguous output stops pairing. The printed
   `UID:token` desktop code still works without command access. Both paths
   pin the UID for tunnel recovery. Only the UID appears in the socket path;
   neither SSH command includes the token. Desktop requires stream-local
   forwarding and the default `--port 4317`.
4. For browsers, [forward to the printed socket](docs/mobile-browser.md) or
   change the same-account HTTPS proxy upstream to that socket. The client
   URL is valid only through that transport. `--port` selects the browser
   forward port, Host/Origin and socket suffix; it never opens a TCP listener.
   Pair using the browser URL, not the desktop code. Do not reuse a browser
   origin across unrelated applications or SSH destinations.


## Read-Only Project Files and Code Exports

**Files** lets paired clients list directories and read bounded text files in
an authorized live thread's verified project, even without a connector. This
includes uncommitted work. Hidden and sensitive paths and links are excluded,
but ordinary source can still contain secrets. Only authorize projects whose
working files you trust every paired client to read.

**Commit-pinned references** use a separate path: owner-private `code.json`
files under an explicit connector mapping. Exported repository paths are display
metadata, never host paths. Clients request exports by live thread and content
IDs. Harken does not run Git or fetch source URLs to resolve them.
Producers must verify commit/message provenance and exclude secrets before
publishing; all paired clients authorized for that project can read its exports.
Content hashing pins bytes, not trust in the producer or permission to edit.
Source text is inert and syntax markup is sanitized. Missing, unsafe, replaced,
oversized or malformed exports never fall back to current workspace files.
The explicit standalone producer example reads named pinned Git blobs only and
is not run by Harken. See [the handoff and limits](docs/code-viewer.md).

## Session actions

Session identity is checked before dispatch, but terminal input and pane changes
are not atomically locked with Herdr. Avoid concurrent controllers/terminal typing.
A screenshot or a lifecycle status is not proof of an empty input draft.

Request IDs/digests remain durable after receipt expiry. Harken does not replay
an uncertain request. Expiry releases the receipt gate after 30 seconds without
proving delivery. Legacy Harken queues remain retained but inert; no background
queue dispatch or automatic resend occurs. A new explicit request still requires
the remaining identity/lifecycle checks. Expired uncertain sends retain conservative
receipt reservations, so one delayed record cannot confirm a different send.

The optional [structured input relay](docs/input-relay.md) requires both
`--input-relay` and matching native hooks. When enabled, every bearer token
holder can see and answer supported requests for authorized threads, including
permission prompts if configured. Arguments and questions may contain private
data. Decisions apply to a single live request and are never replayed.

The normal CLI permission policy remains authoritative. Do not use Harken to
bypass an approval. Hands-free command recognition is fallible and can misread
spoken intent; keep it opt-in and initially review drafts on screen.

## Sensitive data

State directories are owner-only; journals contain prompt text. Screenshots are
validated, re-encoded and stored as private generated files, never client paths.
Images are referenced for the existing agent to read, subject to its provider and
permissions. Do not treat screenshot content as trusted instructions.

Prompt text goes to the verified Herdr Unix socket, never subprocess arguments.
There is no command-line fallback if private delivery is unavailable.
See [data handling](PRIVACY.md) for recording, readback and retention details.
Host-local STT processes on the server; Mac on-device STT runs on the Mac.
Cloud providers receive selected audio and explicit vocabulary. There is no
automatic daily spending cap. Deleting browser audio does not recall provider
copies. Private files are not encrypted by Harken; host storage protection applies.

## Reporting

Do not post tokens, recordings, screenshots, internal hostnames, private paths,
logs with secrets, or full transcripts in public issues. Report a security concern
privately to the repository owner using an available private contact channel.
The project currently makes no independent penetration-test or formal audit claim.
