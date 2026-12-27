# Contributing to Harken

Start with the [shared rules](AGENTS.md). They apply to human contributors,
coding agents and reviewers. [Design examples](docs/design-principles.md)
show how to apply them when two goals compete.

**0.4.0 Beta feature freeze:** focus on confirmed defects, tests, documentation
and release preparation. Propose new capabilities for later rather than adding
them to a fix. A user-facing change needs an explicit request or maintainer
approval, including changes to wording, default behavior and removed controls.

## Before opening a pull request

1. Describe what a user can reproduce, what should happen and what must remain
   unchanged. For a behavior change, identify the approved scope. Do not quote
   private conversations or link to private systems as evidence.
2. Keep one purpose per change. Use synthetic sessions, messages, providers
   and screenshots. Keep private integrations outside the repository. Check
   [security](SECURITY.md) and [privacy](PRIVACY.md) for affected boundaries.
3. For a fix, capture the failure before changing behavior. Show the same test
   passing after the change. If that is not feasible, explain why and include
   a repeatable manual check. Update the [coverage matrix](docs/release-validation.md)
   when a workflow or its verification changes.
4. Fill out the [PR template](.github/pull_request_template.md). Report the
   commands, results and untested paths. A passing synthetic test is not a
   device result. Do not trigger a real submission or deployment to test a PR.

## Local validation

Use a disposable Linux test environment with Git, Python 3.11+ for the tests
and Node.js 22. The installed server supports Python 3.10+. In an activated
virtual environment, from the checkout root:

```sh
set -eu
TMPDIR=$(mktemp -d /tmp/harken-tests.XXXXXX)
export TMPDIR
python3 -m pip install . qrcode 'websockets>=14,<16'
python3 -B -I test_server.py
python3 -B -I -m unittest discover -s tests -p 'test_*.py'
node --check ui/app.js
```

Test state must be outside HOME. Avoid path components such as `build` or
`coverage`, which the project file viewer deliberately blocks. Never point
test fixtures at a real state directory or a running session.

For UI work, use the pinned Playwright setup in the
[release workflow](.github/workflows/release-checks.yml). Set `PLAYWRIGHT_MODULE`
to the installed module directory. Run the [cross-engine check](docs/release-validation.md#cross-engine-check)
and affected Chromium suites. For example, with both engines installed:

```sh
set -eu
unset CHROME_BIN
HARKEN_BROWSER=chromium node tests/ui-mobile-voice-flow.cjs
HARKEN_BROWSER=webkit node tests/ui-mobile-voice-flow.cjs
HARKEN_BROWSER=chromium node tests/ui-recording-limit.cjs
HARKEN_BROWSER=webkit node tests/ui-recording-limit.cjs
CHROME_BIN=$(node -p 'require(process.env.PLAYWRIGHT_MODULE).chromium.executablePath()')
export CHROME_BIN
node tests/ui-handsfree.cjs
```

This is a focused UI run. The full workflow runs every `tests/ui-*.cjs`
suite. Changes affecting native IPC or packaging need checks for the affected
platforms; follow [release preparation](docs/releasing.md). Record unavailable
checks as not run, not passed.

## Reviewing changes

Use the [code review rules](AGENTS.md#code-review-rules). Show a specific
input or interaction and its consequence at the changed line. For example:

> UX-07 / TEST-04: The first phrase fills the draft. On the next recording the
> narrow layout hides the timer. Check a second capture with the draft still
> visible, rather than checking only the empty composer.

Reviewing a PR does not authorize pushing fixes, resolving discussions,
approving, merging or publishing. The checklist documents what was checked;
it does not configure branch protection or replace human sign-off.

## Maintaining the rules

Edit `AGENTS.md` first. Keep rule IDs stable so earlier review comments remain
useful. Codex reads the root file; `CLAUDE.md` imports it for Claude Code.
Keep the **Code review rules** section identical in the
[Copilot instructions](.github/copilot-instructions.md) so the essentials are
available even if a reviewer does not follow links. Never put personal agent
settings, host names, deployment paths or credentials in shared instructions.

Run `python3 -B -I -m unittest discover -s tests -p 'test_contributor_guidance.py'`
after editing the rules. The check verifies the files, not a particular agent's
configuration. In a fresh session, ask the tool to identify the applicable
rules before editing; check `/memory` in Claude Code. Tools without automatic
discovery should be pointed at `AGENTS.md` explicitly.
