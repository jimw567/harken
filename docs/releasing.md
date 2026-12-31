# Release Preparation

This guide describes the existing workflows, not authorization to tag, upload,
publish, install, or restart anything. Those remain separate maintainer actions.

## Current Candidate: 0.5.0 Beta

**Draft preparation only.** 0.5.0 is not published and readiness has not been
established. See the [draft release notes](releases/0.5.0.md). The latest
published release is [0.4.0 Beta](https://github.com/jimw567/harken/releases/tag/v0.4.0).

Consolidate the proposed changes on one development branch. Test a fixed source
snapshot, including new files intended for distribution. Check the committed tree
against that snapshot before review. Do not use unmerged changes, screenshots or
results from a different checkout as evidence for the final release. Validate
and tag only the exact reviewed revision on main.
The packaged version is already `0.5.0`; no further version bump is needed.

| Gate | Current documentation status |
| --- | --- |
| Final main revision and scoped release diff | Must be confirmed after preparation changes land |
| Full Python, JavaScript and all synthetic browser suites on that revision | Required release-checks CI; local results are not final validation |
| Clean installed-wheel and source snapshot checks | Pending on the final revision |
| Native Rust checks and Windows installer build | Required CI; a local cross-compile does not verify installation or native behavior |
| Native Apple Silicon and Intel macOS app ZIPs | Both matrix jobs required; native CI and device smoke checks pending |
| Release screenshots and UI tour | PR captures predate the 0.5.0 layout and must be regenerated; not device validation |
| Draft assets, checksums, notes and human publication review | Pending; no draft or published release is claimed |

Do not turn a previous branch's tests, a source inspection, a screenshot, or an
Actions artifact into a claim that the final release candidate passed. Record
actual commands, revision, environment, results and known untested paths when
validation is performed. A mock/synthetic pass must remain labeled as such.

## 0.4.0 Preparation Evidence (Historical): December 23, 2026

This section and the next are records for 0.4.0. They do not validate 0.5.0.

These checks used main revision `7f7f2c621dffa3db3ce1aa20be3bed203c00e913`
plus the prior local release documentation/capture changes, not the unmerged
feature branch. They predate the new release-checks/macOS CI changes and do not
validate them, a later main revision or a published package.

- Python 3.12.13 on Linux: `unittest discover -s tests -p 'test_*.py'` ran 355
  tests with one skip and no failures; `test_server.py` ran 27 tests, all passing.
- The screenshot generator produced ten inspected PNGs from the real bundled UI
  with synthetic GET fixtures. It blocked external requests and mutations,
  checked empty credential fields and overflow, and did not activate microphone,
  speech, music playback, a native agent or a live integration. PNG dimensions
  and absence of metadata were checked. JavaScript syntax checks passed.
- A local wheel built with `python -m build --wheel --no-isolation` and was staged
  in an isolated installation without changing the active environment. Its 11
  runtime modules and ten bundled UI/license assets matched source byte-for-byte;
  installed CLI version/help and synthetic authenticated HTTP health, thread
  listing and static UI checks passed. This is not a Windows/macOS build or the
  final release asset; README edits or a rebuilt wheel change its bytes.
- Node 26.15.1, Playwright and Chrome ran 18 targeted browser/mocked-native
  suites successfully: versions, Settings, token replacement/remembering,
  project PRs/actions/updates/mobile layout, Codex preview/structured mode,
  thread activity/order, history/search, hands-free, iOS readback, server music
  and music/voice coordination. These were synthetic fixtures, not physical
  devices or live coding sessions; this was not every UI suite in the repository.
- Rust tooling and a Mac were unavailable locally; native Rust/Windows/macOS and
  physical-device validation were not run. The new native CI must still run.
  Final ship evidence must be reconciled with the exact reviewed main/tag
  revision before declaring readiness.

## 0.4.0 Mac Packaging Checks (Historical): December 23, 2026

The local release branch adds the two Mac CI jobs, five-asset staging helper,
release-checks gate, and shared cross-platform `base64` dependency. The latter
was previously macOS-only even though common music IPC uses it on Windows too;
the existing lockfile already contains the same dependency/version.

- On Linux/Python 3.12.13, the updated full Python suite ran 361 tests with one
  skip and no failures; `test_server.py` passed all 27 tests. This includes six
  offline release-contract tests for exact assets/checksums, missing/extra/empty/
  symlink refusal, version guards and native workflow wiring.
- All workflow YAML parsed, Bash run blocks passed `bash -n`, and the release
  dependency graph and native runner/architecture matrix were checked locally.
  This is not actionlint, GitHub workflow execution, or native compilation.
- The updated server wheel built and passed an isolated installed synthetic HTTP
  smoke. A bounded read-only pipeline review identified a missing `websockets`
  dependency in the clean test environment; it was added so the redirect/key-leak
  regression runs in CI. No other verified defects were reported.
- All 58 local `tests/ui-*.cjs` suites completed successfully, using Node
  26.15.1, the existing Playwright 1.66.0 installation and system Chrome. These
  synthetic results do not claim the new CI's Node 22 / Playwright 1.58.2
  environment was exercised. That exact clean environment remains a CI gate.
- Native Rust tests, Mac signatures/ZIPs and the Windows installer remain
  unverified until the native CI jobs actually succeed. Physical-device behavior
  is still unverified; do not substitute these local checks for native evidence.

## Version and Compatibility Contract

Keep the exact release identity synchronized across:

- `pyproject.toml` project version and package `__init__.py`.
- `server.py` health metadata and CLI `--version` output.
- `ui/app.js` bundled UI identity.
- `package.json` and both root version entries in `package-lock.json`.
- `src-tauri/Cargo.toml`, the `harken` package in `src-tauri/Cargo.lock`, and
  `src-tauri/tauri.conf.json`.

`tests/test_versions.py` checks those identities and the explicit protocol
constants. UI, server and native clients require the same major.minor line and
protocol 1; valid patch differences may be compatible at runtime. Packaging one
release requires exact version equality, not merely runtime compatibility.
0.4.x clients are incompatible with 0.5.x even though both report protocol 1.
Missing/malformed versions or unknown/mismatched protocols are not compatible.
See [version compatibility](version-compatibility.md).

The beta release workflow only accepts numeric tags matching `v0.N.N` and the
Python project version exactly. For this candidate that means `v0.5.0`, not
`v0.5.0-beta` or a changed package version. The human release title supplies
"Beta" and the workflow marks the draft as a prerelease. Tag validation does
not independently prove main ancestry or equality across every version source;
maintainers must verify those before tagging.

## Validation Before Tagging

Run validation against the final reviewed source, in a disposable build area
with cache/build output outside HOME. Use a neutral temporary path (as in the
workflow): names such as `coverage`, `build` and `private` trigger the real
project-file safety policy even on synthetic fixtures. These are instructions,
not results:

```sh
python3 -B -I test_server.py
python3 -B -I -m unittest discover -s tests -p 'test_*.py'
node --check ui/app.js
```

Use a suitable Python environment; the full test suite uses `tomllib` and needs
Python 3.11+, while the installed server declares Python 3.10+. Browser suites
under `tests/ui-*.cjs` require Playwright `1.58.2` and Chromium. Run **every**
matching suite for the final candidate and run the suites that
support `HARKEN_BROWSER` in WebKit as well. Follow the [coverage matrix and candidate checklist](release-validation.md)
for the engine commands, local speech check and physical phone test. Screenshot
generation is a separate documentation step, not a substitute for tests.

In addition to version, authentication, private-state, attachment and command
coverage, check the breaking migration paths: absent/invalid state directory,
retired `--enable-send`/queue behavior, inert legacy queue records, durable
no-replay receipts, persistent token/re-pair/rotation, Codex capability failures,
connector freshness/ownership/action acknowledgments, voice command changes,
music navigation and shared activity. Do not use real credentials or production
sessions as synthetic fixtures.

Use the packaging workflows below on the exact candidate when authorized. Also
review a clean installed wheel outside the source checkout: runtime imports,
bundled UI/assets/licenses, `--version`/`--help`, and synthetic authenticated HTTP
behavior. The server wheel is named `harken-server`, requires Linux/Python 3.10+,
and includes the browser UI. Its required Pillow dependency supports screenshot
validation. Optional QR, local-STT and voice-gateway extras do not bundle speech
models. Herdr, agents, credentials, journals, songs and models must not enter the
package. Check the source archive as well as the wheel/installer for private or
unexpected generated content. No PyPI publication is configured.

## What the Workflows Actually Gate

The release workflow requires release-checks, wheel, Windows and **both** macOS
matrix jobs. These are configured gates, not completed validation results.

### Release Candidate Checks

[`.github/workflows/release-checks.yml`](../.github/workflows/release-checks.yml)
runs for every PR to main and is also manual/callable. A trigger is not a
branch protection rule; verify required checks separately. The independent
[`workflow-lint.yml`](../.github/workflows/workflow-lint.yml) check uses pinned
`actionlint` to check syntax and expression scopes on workflow changes, even if
a release job cannot start. Run `actionlint -shellcheck= -pyflakes=` from the
repository root for the same check locally.

On Ubuntu 24.04 with Node 22, release-checks installs the project, QR support
and `websockets` in an isolated environment, runs `test_server.py` and full
Python test discovery, and installs Playwright `1.58.2` with Chromium and WebKit.
The runner is pinned because that Playwright version does not support Ubuntu
26.04. Test fixtures use a private directory under `/tmp`: the hosted runner's
`RUNNER_TEMP` is under `HOME`, where Harken rejects state directories. It syntax-checks
`ui/app.js` and every `tests/ui-*.cjs` file. The mobile voice flow and recording
limit tests each run explicitly in Chromium and WebKit at 320, 390 and 430 CSS
pixels. The action and layout suites that support `HARKEN_BROWSER` also run in
WebKit. All other UI suites run in Chromium, including the default recording
limit cases. A missing browser, missing width result or failed assertion fails the job.
These tests do not exercise a real model,
microphone, native audio path, live agent or physical device.

### Server Wheel

[`.github/workflows/server-wheel.yml`](../.github/workflows/server-wheel.yml)
is callable by another workflow or by manual dispatch; ordinary main pushes do
not trigger it. On Ubuntu it:

1. Creates a temporary virtual environment, installs the build frontend and
   builds a wheel.
2. Installs the wheel, changes out of the source checkout, runs the installed
   CLI's `--version` and `--help`, and verifies packaged `ui/index.html` and
   `ui/app.js` resources exist.
3. Archives tracked HEAD as `harken-source.tar.gz` with a `harken/` prefix.
4. Uploads wheel/source as the `harken-server-wheel` Actions artifact, retained
   for 14 days; missing files fail upload.

It does **not** run the complete Python/browser suites, exercise a live agent,
launch an authenticated HTTP smoke session, or compare all release identities.
Those require separate candidate evidence. An Actions artifact is not a release
download, and a source archive contains tracked HEAD, not uncommitted changes.

### Windows Desktop

[`.github/workflows/windows-desktop.yml`](../.github/workflows/windows-desktop.yml)
is also manual/callable, not main-push CI. It uses `windows-2022`, Node 22 and
Rust stable, with a 45-minute job timeout and temporary Cargo/npm build paths.
Its gates are:

1. `npm ci --ignore-scripts`.
2. `npm run check:ui` (JavaScript syntax).
3. `cargo test --manifest-path src-tauri/Cargo.toml --locked`.
4. `npm run desktop:build -- --ci` to produce an **unsigned** NSIS installer.
5. Upload matching NSIS `.exe` files as `harken-windows-unsigned`, retained for
   14 days; missing files fail upload.

A successful build does not prove installer launch, actual WebView shortcuts,
SSH connection/reconnect, microphone capture, readback or audio-device behavior.
Keep unavailable local native checks **pending CI**, and record real Windows
runtime smoke results separately. Do not claim signing or trust-warning removal.

### Tag-Triggered Draft Prerelease

[`.github/workflows/beta-release.yml`](../.github/workflows/beta-release.yml)
triggers on pushed `v0.*` tags. Release-checks must succeed before wheel, Windows
and native macOS packaging; the draft job requires all of them, including both
Mac architectures. It then:

1. Downloads and merges the workflow artifacts.
2. Uses [`scripts/release_assets.py`](../scripts/release_assets.py) to check the
   strict numeric tag against `pyproject.toml` and require the **exact** five-file
   payload set. Missing or extra entries, symlinks, non-regular files and empty
   files are refused; the staging directory must also be real, not a symlink.
3. Renames `harken-source.tar.gz` and creates `SHA256SUMS.txt` covering the wheel,
   Windows installer, both Mac ZIPs and renamed source archive.
4. Requires `docs/releases/<version>.md`.
5. Creates a **draft prerelease**, or uses an existing draft. A published release
   is refused rather than overwritten.
6. Uploads the staged assets. It does not publish the draft.

For 0.5.0, the expected names are a workflow contract, **not existing files or
promised download URLs**:

```text
harken_server-0.5.0-py3-none-any.whl
Harken_0.5.0_x64-setup.exe
Harken_0.5.0_aarch64.app.zip
Harken_0.5.0_x86_64.app.zip
harken-0.5.0-source.tar.gz
SHA256SUMS.txt
```

The manifest contains five payload hashes; it does not hash itself. No release
assets have been built or published as part of this preparation. Main ancestry and
real-device reliability are not automatically checked. A green release workflow
is required evidence, not the entire ship decision.

Reruns do not use overwrite flags for assets and may fail if filenames already
exist. When reusing a draft, the workflow does not refresh its title/body from
the notes file. Inspect existing draft metadata/assets and resolve discrepancies
through an explicitly authorized maintainer action; do not silently replace
published assets, move a release tag, or infer a failed upload was successful.

### macOS Desktop

[`.github/workflows/macos-desktop.yml`](../.github/workflows/macos-desktop.yml)
supports manual/callable runs and scoped pull-request builds targeting `main`.
It uses two native runners, not cross-compilation:

| Runner | Rust target | App ZIP suffix |
| --- | --- | --- |
| `macos-15` ARM64 | `aarch64-apple-darwin` | `_aarch64.app.zip` |
| `macos-15-intel` x86_64 | `x86_64-apple-darwin` | `_x86_64.app.zip` |

Each job uses Node 22, Rust stable, temporary Cargo/npm paths and
`GGML_NATIVE=OFF` so distributed binaries do not specialize for the CI CPU. It:

1. Verifies runner architecture and toolchain, installs the locked npm CLI, and
   checks UI syntax.
2. Runs `cargo test --manifest-path src-tauri/Cargo.toml --locked --target <target>`.
   Manual microphone tests remain ignored; CI does not exercise real recording.
3. Builds with `npm run desktop:build -- --ci --target <target> --bundles app`.
   `src-tauri/tauri.macos.conf.json` sets `signingIdentity: "-"` for ad-hoc signing
   and the macOS 10.15 deployment floor needed by the bundled Whisper backend.
   That floor is not a claim of testing on macOS 10.15. The app keeps Hardened
   Runtime enabled and grants the audio-input entitlement for native dictation.
   No Developer ID, notarization or Apple credentials are used.
4. Before ZIP creation, checks the bundle plist versions, `com.harken.desktop`
   identifier, nonempty microphone usage description, executable architecture
   and strict/deep `codesign --verify`. After extracting the ZIP, it rechecks the
   signature, executable permission and signed audio-input entitlement before
   upload. This does not test actual microphone access.
5. Uploads `harken-macos-aarch64` and `harken-macos-x86_64` Actions artifacts for
   14 days; missing ZIPs fail upload. These are not published release downloads.

See the README's [Mac installation and source build steps](../README.md#macos-desktop-app).
The app remains a remote Linux-server client. Optional on-device Whisper requires
an explicit model download; models are not bundled. Ad-hoc signing is not trusted
publisher identity or notarization. Use Apple's standard
[Privacy & Security guidance](https://support.apple.com/guide/mac-help/open-a-mac-app-from-an-unknown-developer-mh40616/mac)
for a verified download, never disabling Gatekeeper or removing quarantine.
Native CI and actual dictation, readback, permissions and SSH smoke checks remain
pending. A Windows cross-compile on Linux cannot validate either Mac package.

## Human Ship Review

Only after the exact candidate passes its required validation should a maintainer
separately authorize tagging and draft creation. Before any publication:

- Reconcile the tested revision, reviewed main revision, tag target, workflow
  source revision and archived source; account for all preparation changes.
- Inspect the complete asset list and download the actual staged files through
  an authorized release check. Verify all five `SHA256SUMS.txt` entries against
  wheel, Windows installer, both Mac ZIPs and source. Checksums detect corruption;
  they are not code signing.
- Verify wheel/native versions, embedded UI identity, license notices and the
  compatibility block against old clients. Check the installed candidate, not
  merely source metadata.
- Review draft title/body and migration notes. State required private state,
  always-available sending, token changes, queue retirement, capability gates,
  unsigned Windows installer and ad-hoc signed, non-notarized macOS apps clearly.
- Keep live Codex busy-send/identity edge cases, physical iPhone audio/autoplay,
  locked/background behavior, and actual Windows/macOS voice validation labeled
  unverified unless evidence exists. If deferring a device check, explicitly
  accept and disclose that limitation; do not relabel it as passed.
- Confirm screenshots use synthetic data and depict the released main UI. Do not
  imply they establish physical-device behavior or show unmerged features.
- Remove/update draft-only readiness language only when supported by real
  results. Add download links only after the actual release/assets exist and are
  accessible. Never point older links at a new release.

Publishing is a separate explicit action after review. Draft prerelease creation,
artifact upload, a green Sent to CLI marker, and writing these docs are not
publication or a readiness verdict. Keep service startup/restarts manual and
explicit; preserving a private state directory and token is part of deployment,
not a workflow side effect.
