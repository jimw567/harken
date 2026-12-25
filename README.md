# Harken

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

A super lightweight, voice-first orchestrator for AI coding agents.

- **Voice-first interaction:** dictate prompts, hear responses read aloud, or use
  opt-in hands-free mode.
- **Copy and paste screenshots:** copy a screenshot to your clipboard and paste
  it directly into the composer, preview it, and send it with your prompt. Image
  file selection is also available.
- **Your existing terminal sessions:** work with the same live coding-agent
  sessions, with no replacement agent or copied conversation.
- **Fast thread navigation:** switch between numbered, searchable, reorderable
  threads with keyboard shortcuts. Order and numbering stay synchronized across
  clients connected to the same server. A private `thread-map.json` in the state
  directory provides token-free local lookup, not permission to send.
- **Direct CLI input:** send ordinary prompts while the agent is busy; the native
  CLI owns when to process them, not a Harken scheduler.
- **Response status:** a small, plain-text line below completed Claude answers
  shows optional frozen context and native session-cost
  snapshots, with no private skill dependency. See [setup and limits](docs/response-status.md).
- **Read-only code viewer:** expand response snippets or open producer-supplied,
  commit-pinned files at a referenced line, with syntax highlighting and full-file
  navigation. See [setup and limits](docs/code-viewer.md).
- **Build wherever you are:** use a browser or Windows/macOS desktop app, with a
  compact, phone-friendly web interface for building on the go.

## See Harken

Desktop browser view with numbered threads, formatted responses, and a compact
composer:

![Harken desktop browser with synthetic coding sessions](docs/images/desktop-conversation.png)

**Copy, paste, preview, and send screenshots with your prompt:**

![Pasted synthetic screenshot preview in the composer](docs/images/screenshot-paste.png)

All examples use synthetic data, not real sessions. The screenshots were
regenerated from the 0.4.0 Beta candidate browser UI on December 23, 2026. See the
[illustrated guide](docs/ui-tour.md) for phone layouts, thread switching,
connection settings, voice controls, waiting music, and project PR panels.
They are not proof of real-device iPhone or native Windows/macOS behavior.

## Development 0.4.0 and Published Beta

This checkout documents development **0.4.0**, a breaking API change requiring
matching **0.4.x UI, server, and native client** components. The public **0.2.3**
packages linked below remain old and unmodified; installing them does not provide
the architecture described here. No 0.4.0 release download is published here.

**0.4.0 Beta release preparation is draft, not a readiness or publication claim.**
Read the [draft release notes and 0.2.3 migration](docs/releases/0.4.0.md) and
[release preparation gates](docs/releasing.md). Final-main tests and native CI
packaging remain pending; the published 0.2.3 downloads below are unchanged.

Harken presents existing Herdr-hosted coding sessions in a browser or Windows/macOS
client. It does not start a replacement agent. Claude Code supports structured
conversation reads and coordinated control. Codex sessions with a trusted Herdr
conversation binding and `--no-daemon` support structured history/search, receipts,
readback, hands-free, rename, clear, compaction and best-effort Stop. Other Codex sessions use labeled
**live terminal previews** with idle-only Send, screenshot references, PR prompts
and dictation. Verified Codex busy Send follows native steering/buffering; model
switching requires an explicit native catalog and saved settings confirmation.
Phone use requires
a working local SSH forward or a separately configured trusted HTTPS endpoint.
See [Codex capabilities and parity gaps](docs/codex.md).

Start with [Quick Start](docs/quick-start.md) and read
[Known Limitations](docs/known-limitations.md) before starting the server.

## Install the Harken server

The server requires Linux, Python 3.10+, compatible Herdr metadata, and an
existing session. For development 0.4.0 use this source checkout and matching
rebuilt clients; Herdr 0.8.0 supports its working/running prompt path. Install
into your preferred Python environment, then start it explicitly:

```sh
python3 -m pip install .
harken-server --version
harken-server --discover --state-dir /ABSOLUTE/PRIVATE/STATE_DIR
```

Replace the state-directory placeholder with private durable host-local storage
outside HOME and temporary cleanup. Every server startup requires `--state-dir`;
there is no default location or read-only server mode. See the storage guidance
below before starting.

The unchanged **0.2.3 beta** wheel and unsigned Windows installer remain on the
[GitHub release](https://github.com/jimw567/harken/releases/tag/v0.2.3). To install
that old server instead, use the following URL only with matching 0.2.x clients:

```sh
python3 -m pip install --upgrade https://github.com/jimw567/harken/releases/download/v0.2.3/harken_server-0.2.3-py3-none-any.whl
```

Windows runs the desktop client, not the Linux session host. The unsigned
installer may show a Windows trust warning. Read the release notes and verify
published checksums; use only artifacts from this repository's release.

For a source checkout, use a virtual environment and install with `pip install .`.
Pillow is required for validated screenshot support in the current source.
Optional extras are `local-stt` and `qr`. Speech models are separate explicit
downloads; startup never downloads them automatically.

## macOS desktop app

The 0.4.0 release workflow prepares separate native app ZIPs, not a universal
binary or DMG. These are expected asset names, **not available downloads**:

- Apple Silicon (ARM64): `Harken_0.4.0_aarch64.app.zip`.
- Intel (x86_64): `Harken_0.4.0_x86_64.app.zip`. The bundled on-device Whisper
  backend requires AVX2, FMA, F16C, and BMI2. The macOS version alone does not
  establish CPU compatibility. If your Mac lacks these features, use the browser
  client instead of relying on this desktop build.

Once published, choose the architecture shown in About This Mac, verify the
release's `SHA256SUMS.txt`, unzip, and move `Harken.app` to Applications. The app
is ad-hoc signed, not Developer ID signed or notarized; Gatekeeper may block first
launch. If you trust the verified download, follow Apple's standard
[Privacy & Security guidance for an unidentified developer](https://support.apple.com/guide/mac-help/open-a-mac-app-from-an-unknown-developer-mh40616/mac).
Do not disable Gatekeeper or remove quarantine attributes.

Like the Windows client, the Mac app connects over SSH to a separately started
Linux Harken server; it does not run the session host. On-device Whisper dictation
is optional and requires an explicit model download; no models are bundled or
automatically downloaded. See [macOS dictation setup](docs/dictation.md#on-device-dictation-macos-app).

### Build the macOS desktop app

Source builds require Rust 1.92+, Node 22, CMake and Xcode command line tools:

```sh
npm ci --ignore-scripts
GGML_NATIVE=OFF npm run desktop:build -- --bundles app
```

With the default target directory, the app is written to
`src-tauri/target/release/bundle/macos/Harken.app`. The macOS configuration uses
`signingIdentity: "-"` for ad-hoc signing; no Apple credentials, Developer ID or
notarization are configured. The release workflow tests and packages on native
`macos-15` ARM64 and `macos-15-intel` x86_64 runners. Neither CI nor native Mac
runtime validation has been run as part of this local documentation preparation.

## Sending to the Existing CLI

Every server starts with coordinated sending available; there is no separate
sending switch or read-only server mode. An explicit `--state-dir` is required
for all startups, including browsing/search-only use. Choose a durable, private,
host-local directory outside HOME and temporary cleanup:

```sh
harken-server --discover --state-dir /ABSOLUTE/PRIVATE/STATE_DIR
```

Replace the placeholder with a directory owned by your account, mode `0700`.
Keep the same directory across restarts: it holds sensitive prompts, delivery
IDs, screenshots, and the persistent bearer credential in `auth-token`, owned by
your account with mode `0600`. Losing the journal loses durable duplicate
protection. Private file modes are not encryption.

The server binds only to 127.0.0.1:4317. Default startup prints only the base URL,
without a credential. For initial pairing, explicitly add `--show-token` to the
startup command to print a private `/#token=...` URL; `--qr` and `--qr-file` are
also explicit credential-bearing pairing outputs. See the
[remote browser guide](docs/mobile-browser.md) for QR setup. Protect the token,
pairing URL, QR, and saved QR file like a password: they grant access to allowed
conversations and enabled actions.

The server creates a high-entropy random 43-character base64url token with
`secrets.token_urlsafe(32)` when `auth-token` is absent, and normally reuses it.
The first startup of this implementation creates a persistent token; it does
not retain the previous ephemeral token, so pair clients once after upgrading.
Routine restarts with the same state directory do not require a new token;
running clients retain their credential and can reconnect. To revoke that
credential, explicitly start with `--rotate-token`; all clients need the new
token when that server starts. A state-directory lock prevents concurrent
servers from sharing it, and a failed listener bind does not rotate the token.

Browser authentication is tab-only by default (`sessionStorage`). On your private
phone, enable **Settings > Connection > Remember this device** to store the verified
token in origin-scoped `localStorage` and reuse it after reopening the browser.
This grants anyone with access to that browser control of your sessions. **Forget
this device** removes the remembered token and signs out this tab without deleting
drafts or delivery IDs. Browser/private-mode cleanup or a different browser,
home-screen app or server address may still require pairing again. Native desktop
tokens remain in memory only; no OS credential vault is added. Missing credentials
show **Pairing required**, not a false token-rejection claim. After actual rotation,
use Settings > Connection or Update token after an HTTP 401, not a network failure. Harken
verifies the new token with the current server and reloads the same tab,
retaining saved drafts/selection and never replaying prompts. Unsaved screenshot
previews and page-only history do not survive that reload. No unauthenticated API
is added; existing Host/Origin guards and private-network HTTPS requirements
remain unchanged.

Personal skills are blocked by default. To enable selected skills, create a
private (mode `0600`) `config.json` inside `--state-dir`, for example
`{"allowed_skills": ["/pr", "/my-review"]}`, and restart the server. Settings >
Session > Personal skills shows the loaded whitelist. Commands, whitelisted
skills, and model selection require idle/done and no earlier unconfirmed accepted input;
exact argument-free `/compact` submits directly without an additional Harken
confirmation. See [command policy](docs/commands.md)
for the format, limits, and security implications.

Optional project data is **push-to-inbox, not discovery**. An external collector
can land a small normalized PR snapshot in Harken's private data directory;
the **project data header button** reads only the selected project's delivered
snapshot. Desktop uses an equal-width chat/data split by default, with a resizable
right panel and Reset width beside Close; the table fits with wrapping cells.
Phones use a dedicated
full-screen scrolling PR view with every field and ownership-appropriate actions
visible, without collapsed details or pagination. Settings > Data connectors contains setup/help only. No dashboard dependency, GitHub credentials/calls,
collector, or scheduler is added to Harken. Configure with `--connectors-config`; see the self-contained
[connector handoff contract](docs/connectors.md).

**Coordinated control is not atomic safe concurrent control.** Herdr lacks an
atomic expected-session/draft guard. Avoid simultaneous terminal typing, pane
changes, and other controllers while Harken submits. Normal CLI permissions
still apply; Harken does not automatically approve tools.

Ordinary prompts and screenshot prompts are forwarded once directly to the same
CLI even while working/running. The native CLI decides when to process them.
Harken has no prompt scheduler, queue controls, or native queue inspection,
cancellation, reordering, or confirmation. Herdr 0.8.0 writes bracketed-paste text
immediately and schedules Enter 300 ms later, without intentional interruption
or draft clearing. Harken's 500 ms inline transport spacing reduces
rapid text/Enter collisions; it is not lossless delivery or a future-turn scheduler. Terminal
draft/input races remain: avoid concurrent typing and other controllers.

The durable journal records request IDs before dispatch. `accepted`, shown as
**Sent to CLI**, means transport acknowledgment, not natively enqueued, observed,
or executed. Ordinary acknowledged receipt uses distinct exact-text transcript
records assigned in journal order; commands and unknown transport outcomes keep
first-user-only evidence. Combined or differently recorded inputs can stay unobserved.
Unconfirmed notifications expire after 30 seconds without replay; expiry is not
proof of failure or success. An unknown acknowledgment blocks fresh sends for up
to that window. Duplicate UUIDs never replay, even after restart. Stop requests
one Escape with identity checks and cooldown, not native queue cancellation.

Legacy SQLite queue/attachment items are preserved intact, paused and inert,
without automatic resend, migration, or deletion. GET/POST `/api/queue` return
410 Gone and the native `queue_action` bridge is removed. See
[CLI-owned handling and migration](docs/queue.md) and
[delivery reconciliation](docs/reconciliation.md).

## Settings and composer

Settings opens a T3-inspired workspace, up to 980 x 720 pixels on desktop with a
section sidebar. On phones it fills the screen; scroll the section bar
horizontally to reach General, Appearance, Voice, Session, Connection,
Data connectors, Shortcuts, and About. This is not a claim of pixel-exact T3
parity.

Desktop keeps direct model, image-picker, and hands-free controls beside the
input. The phone composer keeps the CLI/model picker, microphone, hands-free,
and Send/Stop, plus a `+` More button for image selection and links to Session,
Voice, and general Settings. Settings > Voice holds provider/readback configuration. Screenshot paste still works directly in
the composer. While working with an empty draft, Send becomes Stop agent. With
text or an image, Send stays available; Settings > Session > Stop agent provides
the secondary action on all clients without discarding the draft.

## Voice and images

- [Dictation](docs/dictation.md): local CPU inference or explicitly selected cloud
  APIs; provider keys remain on the Harken server.
- [Hands-free and read-back](docs/handsfree.md): opt-in voice commands and local
  browser voices. Recognition can change meaning or misrecognize commands.
- [Voice platform support](docs/voice-platforms.md): Windows microphone/playback
  runtime verification and physical iPhone testing remain incomplete.
- [Screenshots](docs/screenshots.md): one validated PNG/JPEG, local preview until
  Send, then a private host file reference. Not native inline image delivery.
- [Remote browser setup](docs/mobile-browser.md): trusted origin, reverse proxy,
  certificate and optional private QR setup; no automatic network exposure.
- [Model selection](docs/model-switching.md): configured CLI catalog, not universal
  account/model discovery; requested changes are not automatically confirmed.
- [Search active conversations](docs/conversation-search.md): keyword/phrase search
  across current authorized session transcripts, with temporary older-exchange
  views that do not change retention or trigger read-back.
- [Keyboard shortcuts and thread ordering](docs/keybindings.md).

Audio, drafts, images, and transcripts can be sensitive. Local inference means
processing on the server host, not necessarily on the microphone device. Cloud
transcription sends selected audio/vocabulary to that provider. Read-back never
silently falls back to a cloud voice. Screenshot files and journal records are
retained privately; no automatic attachment cleanup is implemented.

The conversation view keeps the **latest 20 prompts and their responses at any
age**, plus older exchanges active within **24 hours**. This is display/cache
retention, not transcript or journal deletion. See
[History Retention](docs/history-retention.md) for bounded-read and reload limits.

## Validation and security

```sh
python3 -B -I test_server.py
python3 -B -I -m unittest discover -s tests -p 'test_*.py'
node --check ui/app.js
```

Browser suites under `tests/ui-*.cjs` require Playwright and Chrome; set
PLAYWRIGHT_MODULE and CHROME_BIN when needed. Tests mock agents, microphones,
providers and native IPC. They do not establish real-device reliability.

Markdown is sanitized with vendored marked and DOMPurify. Third-party licenses
and T3 UI adaptation notices are included under `ui/`. Review
[security scope](SECURITY.md) before exposing an endpoint or sharing a token.

## License

Harken is licensed under the [MIT License](LICENSE).
Copyright (c) 2026 Jim Wu.

Third-party components and adaptations retain their respective licenses and
copyright notices. See [third-party notices](ui/THIRD_PARTY_NOTICES) and the
license files under [ui/vendor](ui/vendor).
