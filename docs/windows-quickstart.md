# Windows Desktop Quick Start

This guide covers development 0.4.0 and distinguishes the unchanged published
0.2.3 Beta downloads. Development requires matching 0.4.x UI/server/native
components; a published 0.2.3 installer cannot use a 0.4.x server. Harken connects
to existing Herdr-hosted coding sessions on a Linux host. The Windows app owns its SSH tunnel; it does not start Herdr, the coding
agent, or the Harken server. The installer is unsigned. Build success and mocked
IPC tests are not a claim of fully validated Windows microphone, sleep/reconnect,
or WebView keyboard behavior.

## Start the Linux Server

For development 0.4.0, install from this checkout and use a matching source-built
desktop app (see below). Herdr 0.8.0 supports ordinary input while working/running:

```sh
python3 -m pip install .
harken-server --version
harken-server --discover --state-dir /ABSOLUTE/PRIVATE/STATE_DIR
```

Replace the placeholder with a durable, private host-local directory outside
HOME and temporary cleanup, owned by your account with mode `0700`. Every server
startup requires this explicit directory and has coordinated sending available;
there is no read-only server mode. `--discover` authorizes selected-thread access
to supported sessions for this account. Use `--allow-session SESSION_UUID` instead
for narrower access, retaining `--state-dir`. Keep the server terminal running
and protect its printed private URL. Desktop setup needs only the token after
`#token=`. Restart changes it.

For the old published 0.2.3 app only, install the matching old server wheel into
your normal Python environment instead:

```sh
python3 -m pip install --upgrade https://github.com/jimw567/harken/releases/download/v0.2.3/harken_server-0.2.3-py3-none-any.whl
```

## Prepare SSH

Windows OpenSSH Client, a reachable Linux host, and key authentication are
required. Verify the host fingerprint and key access independently before using
Harken. The app enforces existing known_hosts and does not answer password/MFA
prompts, accept unknown host keys, or weaken verification.

Use a real hostname or `user@hostname`, not an SSH config alias. The current app
ignores SSH configuration files: custom identity paths/ports, jump hosts, and
ProxyCommand are not supported. Default identity files and ssh-agent can be used.
VPN may be required. Never paste a private key into Harken or chat.

## Install and Connect

Download the unsigned x64 Windows installer from the
[0.2.3 Beta release](https://github.com/jimw567/harken/releases/tag/v0.2.3), verify
its published SHA-256, and install it only with a 0.2.x server. Windows may
display a trust warning. For development 0.4.0, build from source instead; there
is no published 0.4.0 installer linked here. The following describes the shared
SSH connection flow; current feature descriptions below apply to 0.4.x.

1. Start Harken and enter the SSH hostname or `user@hostname`.
2. Paste the current Harken server token and click Connect.
3. Check Settings > About for client/server versions and protocol compatibility.
4. Select the intended thread and verify its identity before sending.

The SSH hostname is remembered locally. The token is held only in native process
memory and is discarded on disconnect/exit. No separate Termius or editor-owned
forward is needed; the app reserves its own local port and forwards remote
127.0.0.1:4317. Keep the server's remote port at 4317 for this client.

HTTP/health failures trigger conservative tunnel recovery. An SSH exit can
require explicit reconnect because authentication, host-key and transport errors
are not always distinguishable. Recovery does not replay a message.

## Coordinated Sending and State

Coordinated sending is available from server startup; no separate enabling step
or restart is needed. Keep the same required private `--state-dir` across
restarts. It contains sensitive prompts, delivery IDs and screenshot references;
losing it loses durable duplicate protection. After any server restart,
reconnect the app using the new token.

Choose the intended thread and send once. Ordinary text and screenshots forward
directly to the same CLI even while working/running; the native CLI owns when to
process them. Commands, whitelisted skills, and model selection require idle/done
and no earlier unconfirmed accepted input; exact argument-free `/compact` submits
directly without an additional Harken confirmation. Do not type in the terminal
or use another controller concurrently: Herdr has no atomic identity/draft guard. Its immediate bracketed paste and delayed Enter
retain a draft race; Harken's inline spacing is transport-only, not scheduling.

`accepted` / Sent to CLI means transport acknowledgment, not native enqueue,
observation, or execution. Exact first-user evidence may leave buffered inputs
unobserved. Unknown acknowledgment blocks fresh sends for up to 30 seconds;
unconfirmed notifications expire without replay or proof of failure/success.
Duplicate UUIDs never replay even after restart. There are no Harken queue
controls or native queue inspection/cancellation. Legacy SQLite queue/attachment
items remain intact, paused and inert with no automatic resend, migration, or
deletion. GET/POST `/api/queue` return 410; native `queue_action` is removed.
See [CLI-owned handling and migration](queue.md).

## Useful Features

- Settings opens a T3-inspired workspace up to 980 x 720 pixels with a section
  sidebar: General, Appearance, Voice, Session, Connection, Data connectors,
  Shortcuts, and About. It is not a claim of pixel-exact T3 parity. The phone web
  layout uses full-screen Settings with horizontally scrollable sections.
- There is no `+` or More composer menu. Desktop model, image-picker, and
  hands-free controls stay directly in the composer. On the phone web layout,
  use Settings > Session for model/image controls and Settings > Voice for
  hands-free; microphone and Send/Stop stay in the composer.
- Optional project PR snapshots open from the project-data header button:
  a right-side desktop panel or dedicated full-screen phone view. Settings >
  Data connectors holds configuration/help only. Harken only reads externally delivered private-inbox data; see
  [Project Data Connectors](connectors.md).
- Paste a copied screenshot into the composer for a preview; Send uploads it as
  a private host file reference. Agent file-reading/vision support still applies.
- Use dictation or explicitly enable local-provider hands-free mode. Standalone
  commands are `submit message`, `discard`, and `stop listening`; no wake phrase.
  Stop remains available during capture, startup, and transcription. Auto-read
  starts silent after reload and requires page-local opt-in.
- Ctrl+Tab / Ctrl+Shift+Tab cycle recent threads; Alt+Q / Alt+Shift+Q is an
  alternative. Hold the modifier, cycle, and release to select. Ctrl+K or
  Ctrl+Shift+K opens the searchable numbered switcher.
- While working with an empty draft, Send becomes Stop agent. With text or a
  screenshot, use Settings > Session > Stop agent on any client; your draft and
  screenshot stay intact. It requests one Escape after identity and working-state
  checks, with a cooldown and no retry; it does not undo work,
  guarantee cancellation, or promise native queue cancellation.
- HTTP/HTTPS links without embedded credentials open in the system browser.
- Supported slash commands and personal skill configuration are documented in
  [Commands](commands.md). Normal CLI tool permissions still apply.

## Build From Source on Windows

Requires Node.js, Rust, Microsoft C++ Build Tools, and WebView2 as documented by
Tauri. Keep build/cache output on an appropriate local scratch volume.

```powershell
npm ci --ignore-scripts
cargo test --manifest-path src-tauri/Cargo.toml --locked
npm run desktop:dev
```

For an unsigned installer:

```powershell
npm run desktop:build -- --ci
```

The repository's Windows workflow provides repeatable compilation, Rust tests,
and NSIS packaging. The beta-release workflow creates a draft prerelease only
after both the server wheel and Windows build succeed. It does not sign binaries
or prove real-device voice and reconnection behavior.

See [Quick Start](quick-start.md), [Known Limitations](known-limitations.md),
[Voice Platforms](voice-platforms.md), and [Security](../SECURITY.md).
