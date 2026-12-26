Use the [shared Harken rules](../AGENTS.md) for changes and reviews. Read
[Contributing](../CONTRIBUTING.md) for validation and current release scope.
Change user-facing behavior only on explicit request or maintainer approval.
The following excerpt is for review tasks only.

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
