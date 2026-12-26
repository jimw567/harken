# Working on Harken

These are the shared rules for contributors, coding agents and reviewers.
Harken connects a browser or desktop client to existing terminal sessions.
The native CLI owns execution and permissions. Read [Contributing](CONTRIBUTING.md)
for current scope, test setup and the PR checklist.

Before editing, inspect the working tree and identify the behavior requested.
Preserve unrelated changes. If asked for analysis or review, report findings
without editing. A proposal, backlog item or test failure is not approval.

## User experience

- **UX-01** Keep the composer compact. Do not add permanent rows for occasional actions.
- **UX-02** Change user-facing text, controls, layout, behavior, notices or defaults only on explicit request or maintainer approval. If unclear, propose the change and wait.
- **UX-03** Preserve existing behavior outside that scope. Removing a capability requires explicit approval too.
- **UX-04** Treat hands-free use as a primary path. Preserve listening, transcription, review, deliberate submission, readback and return to readiness across consecutive turns.
- **UX-05** Design for phones and desktop together. Keep the draft readable and Stop reachable on narrow screens.
- **UX-06** Avoid repeated warnings, redundant labels and explanatory footnotes. Keep actionable failures visible.
- **UX-07** Put voice configuration and provider notices in Settings > Voice. Keep live recording time, animated dots, transcription progress and cancellation available with Settings closed.
- **UX-08** Background refresh must not move the conversation, steal focus or reset a selection, even briefly.
- **UX-09** Never silently discard drafts or attachments. Late results must not replace newer input or cross threads.
- **UX-10** Prefer an existing control or menu over a new one. Do not hide required feedback to save space.

## Architecture

- **ARCH-01** Keep dependencies small. Explain why a new dependency is needed and account for packaging and licensing.
- **ARCH-02** Keep code, defaults, docs, fixtures and images organization-neutral. No internal domains, personal paths, real records or private workflows.
- **ARCH-03** Integration-specific interpretation belongs in the producer. Consume the [connector contract](docs/connectors.md), not guesses from prose, colors or URLs.
- **ARCH-04** Report only supported states. Missing evidence is not zero, success or permission to act. Resolve gaps at the source and fail closed on conflicting identity or action evidence.
- **ARCH-05** Keep Harken lightweight. The browser, desktop app and server must not run GitHub commands, call GitHub APIs or handle GitHub access tokens, even for reads. Leave authenticated checks to external producers and execution to the user's CLI.

## Security and privacy

- **SEC-01** No silent cloud fallback. Microphone access is not provider consent. Keep transcription and readback opt-ins separate; invalidate stale consent. See [Privacy](PRIVACY.md).
- **SEC-02** Preserve private transport, authentication, UI revision and session checks, confirmation boundaries and durable receipts. Never replay an uncertain send. See [Security](SECURITY.md) and [submission guards](docs/guarded-submission.md).
- **SEC-03** Use synthetic fixtures. Never expose credentials, pairing material, private prompts, audio or user data in logs, command arguments, screenshots or reviews.
- **SEC-04** Obtain authorization for destructive or external actions. Editing or testing does not authorize a live restart, credential rotation, a real agent request, push, PR action or deployment.

## Regression evidence

- **TEST-01** Assert what users can see, hear or operate. Hidden text or an internal flag alone cannot prove a visible outcome.
- **TEST-02** Add a regression test for each reported defect. Where automation is not feasible, document an exact manual reproducer and the remaining gap.
- **TEST-03** Show the test fail for the original reason before the fix and pass afterward when possible. Explain any missing baseline.
- **TEST-04** Cover relevant intermediate and repeated states: delays, errors, cancellation, late results, preexisting drafts, subsequent phrases and unchanged polls.
- **TEST-05** Run critical mobile flows in Chromium and WebKit at 320, 390 and 430 CSS pixels. Check the affected desktop paths too.
- **TEST-06** Do not weaken assertions, hide failures behind a later command, silently skip a browser or change the product to suit a fixture.
- **TEST-07** Separate synthetic tests from real inference, native builds and physical-device results. Report failures and untested paths.
- **TEST-08** For authorized deployment checks, verify the served bundle, expected providers, authentication and state continuity. Health alone is insufficient.
- **TEST-09** Green CI is not release approval. Validate the exact candidate using the [release checklist](docs/release-validation.md).

## Code review rules

Review the diff against the requested scope and the behavior it replaces.
Report concrete regressions, not stylistic preferences. Prioritize these checks:

- UX-02, UX-03: flag unrequested behavior changes and lost capabilities. If approval is unclear, ask rather than assume.
- UX-04, UX-07, UX-08: check a second hands-free turn with text already present, visible progress with Settings closed, and stable scroll and focus through refreshes.
- ARCH-02, ARCH-03, ARCH-04: flag private data, producer-specific logic in the client and actions inferred from missing or stale evidence.
- ARCH-05: flag GitHub commands, API calls or access token handling in the Harken runtime, including read-only checks.
- SEC-01, SEC-02, SEC-03: check consent, credential handling, session identity, cancellation and duplicate delivery after reconnect or restart.
- TEST-01, TEST-04, TEST-06, TEST-07: challenge tests that check only the final state, skip an engine, or claim real-device coverage from mocks.

For each finding, give the changed file and line, rule ID, trigger, observable
impact and a suggested fix or regression test. Separate confirmed defects from
open questions. State what was not verified. Review only; do not modify the PR.

## Local checks

From the checkout root in the [test environment](CONTRIBUTING.md#local-validation):

```sh
python3 -B -I test_server.py
python3 -B -I -m unittest discover -s tests -p 'test_*.py'
node --check ui/app.js
```

For UI changes run the relevant `tests/ui-*.cjs` suites and the
[cross-engine check](docs/release-validation.md#cross-engine-check).
See [design examples](docs/design-principles.md) for common failure cases.
