# Contextual Action Buttons

Look below the latest answer, not in the composer. The agent chooses one
ending based on who can act. Harken bolds the label and preserves it in
readback. Only **Next:** can offer **Proceed**.

| Example ending | What to do |
| --- | --- |
| **Next:** Run the local tests. | Click or say **Proceed** to ask the agent to start. |
| **Your turn:** Reload the page. | Do this on your device. There is no button. |
| **Authorization required:** Reply restart to restart the service. | Give explicit permission if you agree. Proceed is not permission. |
| [Exact Harken restart request](#restart-harken-server) | Choose **Restart Harken Server**, then **Confirm** or **Cancel**. |
| [Scoped PR publication request](#raise-pr) | Choose **Raise PR**, check both branches, then **Confirm** or **Cancel**. |
| `Reply PASS or FAIL.` | Choose **PASS** or **FAIL** to send just that result. |
| Verified PR workflow result | Use the eligible PR controls, such as **Approve** or **Commit & push**. |

Harken reads the saved answer, not your agent's instructions or private memory.
It checks the label and turn, not whether the agent has access to your device
or tools. Use a matching server and client with the new controls. Proceed,
Restart Harken Server and Raise PR require 0.5.0 or later. For Codex, use a
[structured conversation](codex.md), not a terminal preview.

## Try it in one conversation

Send this prompt in Harken. It does not require a configuration change:

```text
Name one benefit of a unit test in one sentence. Leave a blank line, then end
with this exact line, without quotes or a code block:
Next: Give one short example of a unit test.
```

Once the agent finishes, look for an answer like this:

> A unit test can catch a regression before it reaches users.
>
> **Next:** Give one short example of a unit test.
>
> [Proceed]

On iPhone, **Proceed** appears directly below the **Next:** suggestion.
On desktop, hovering over the button also shows the suggestion. Click or tap
**Proceed** to ask for the example. Harken sends only this message to the same thread:

```text
Proceed with the suggested next step in your preceding response.
```

Your draft and screenshots stay in the composer. Nothing is sent automatically.

## Make it the default

On the machine running the CLI, choose **one** location per agent. Append the
instructions below to the existing file, or create it if missing. Use the
personal location unless you want to share the convention with a project.

| Agent | All your projects (default paths) | One project (repository root) |
| --- | --- | --- |
| Claude Code | `~/.claude/CLAUDE.md` | `CLAUDE.md` |
| Codex | `~/.codex/AGENTS.md` | `AGENTS.md` |

If you use a custom `CODEX_HOME`, use its `AGENTS.md` instead. If an active
`AGENTS.override.md` takes precedence, put the instructions there instead.

Copy this block for either agent:

```markdown
## Follow-up recommendations

When one concrete follow-up is needed, leave a blank line and end with one
short, standalone line before any automatic status line. State the action and
scope in plain text so it is clear when read aloud. Choose exactly one prefix:

- `Next: ` only for work you can start on Proceed without separate permission.
- `Your turn: ` for something I must do myself, such as refreshing my browser.
- `Authorization required: ` if you can act but need my explicit permission.
  Say exactly what to authorize and how to reply.

Name only the first unmet step. Do not use a list, quote, heading or code block
for the ending. Omit it when finished, when I must choose between alternatives,
or when a specialized response format takes precedence.

"Proceed" or "Proceed with the suggested next step in your preceding response."
refers only to the immediately preceding answer's `Next: ` recommendation.
Never fall back to an older answer, guess, bypass permission checks or treat
Proceed as separate authorization.
```

Start a new CLI session to load the instructions and select its thread in
Harken. Changing these instructions alone does not require a Harken restart.

## Restart Harken Server

This action is for maintaining Harken itself. Select a CLI thread whose working
project is the **exact directory containing the running server's `server.py`**.
A different checkout, a subdirectory or a thread merely named Harken will not
qualify. The first upgrade still needs your normal manual activation and a
client reload. An older server cannot offer its own upgrade button.

If your CLI already has a safe way to restart this backend, add the following
optional convention to its project instructions. No Harken plugin is needed.

```text
Only when the next step is permission to restart this Harken backend with
unchanged settings, leave a blank line and end with this exact plain line:
Authorization required: Reply rhs to restart the Harken backend with its existing settings.

Treat a direct user reply of rhs to that offer as a request for one such
restart. Never act on the offer itself, a quoted example or Proceed. Check
the intended changes first. Stop if the target or scope is uncertain.
```

Choose **Restart Harken Server** to read the fixed request. **Cancel** has
focus and sends nothing. **Confirm** asks the same CLI to restart only the
existing backend once, preserve authentication, state and native sessions,
and verify continuity. Clients may briefly disconnect. **Sent to CLI** does
not mean the server restarted. Wait for the CLI's verification before reloading.
Harken neither runs a launcher nor interprets `rhs` as a shell command.

## Raise PR

This button is for a prepared change, before a PR exists. It does not require
an existing PR in the project panel. If your CLI has a `/pr raise` workflow,
ask it to use the following convention only when it needs your permission to
commit, push and open that specific PR. Replace the sample endpoints with the
actual source and target. End the answer with these two plain paragraphs,
without the code fences:

```text
PR scope: forge.example/dev/sample:feature/work -> forge.example/team/sample:main

Authorization required: Reply "raise PR" to commit, push and raise the prepared PR against the specified fork using the PR skill.
```

Use `host/owner/repo:branch` on each side of ` -> `. Both endpoints must be
on the same host and must differ. Use simple Git branch names with only ASCII
letters, digits, underscores, dots, hyphens and slashes. The authorization line
alone, a quoted example, multiple scopes or an answer containing fenced code
will not offer the button. Harken does not infer missing details from links.

Choose **Raise PR** and check the source and target. **Cancel** sends nothing.
**Confirm** sends only `raise PR` to the same CLI for that answer, not your
composer draft or attachments. There is no spoken shortcut. The CLI must
recheck the prepared change, destination and permissions and use its normal
`/pr raise` workflow. If anything changed or is unclear, it must stop. Harken
neither verifies a fork relationship nor publishes the PR. A delivery receipt
is not evidence of publication. Do not retry uncertain delivery.

## Test results and PR actions

- For a manual test, ask the agent to end its instructions with a separate
  paragraph containing exactly `Reply PASS or FAIL.` or `Reply **PASS** or **FAIL**.`
  Once you have tested, choose the result. This reports your answer; it does not
  run a test or independently verify the outcome.
- For PR actions, configure the [PR connector](connectors.md) and a compatible
  CLI workflow. Start from an eligible PR in the project panel. A verified
  review or fix result can offer follow-ups in the conversation. A URL, verdict
  or `Next:` line alone is not enough. The original request, completion data,
  current PR snapshot and action-specific checks determine what is available.
  Hover for the full prompt. A write requires separate confirmation.

## Use your voice

With [hands-free mode](handsfree.md) on, Harken says **"You can say proceed."**
when the button is available. Wait for listening to resume, then say **Proceed**
by itself for an eligible **Next:**. Readback includes the follow-up label and plain-text instruction, not the button. Saying **Proceed**
for a user step or a permission request sends nothing and leaves your draft
alone. `Next`, `Please proceed` and `How should we proceed?` are draft text.
Ordinary dictation never activates the button.

## If Proceed is missing or disabled

- Check the final paragraph. Use one `Next:` line with an action after the
  colon, separated from preceding prose by a blank line. Do not add a sign-off
  below it. Quoted examples and fenced code do not count.
- Wait for the CLI to finish and for Harken to verify the session. A pending
  input request, an outstanding send or a lost connection can block the action.
- Check the latest answer. Older, superseded or already used recommendations
  are not actionable. Dedicated PR controls take precedence.
- If delivery is uncertain, check the original terminal rather than repeating
  the request. See [submission safeguards](guarded-submission.md#proceed).

## Developer checks

From the checkout root, use the [test environment](../CONTRIBUTING.md#local-validation)
and [cross-engine setup](release-validation.md#cross-engine-check). These tests
use synthetic transcripts and mock the CLI. They never restart a service or publish a PR.

```sh
set -eu
python3 -B -I -m unittest discover -s tests -p 'test_*.py' -k test_restart -k test_raise_pr
unset CHROME_BIN
for engine in chromium webkit; do
  HARKEN_BROWSER=$engine node tests/ui-raise-pr.cjs
  HARKEN_BROWSER=$engine node tests/ui-restart-action.cjs
  HARKEN_BROWSER=$engine node tests/ui-proceed.cjs
done
```

When adding a button, define the exact trigger, scope, consent and fixed prompt
first. For a one-use follow-up, start with `follow_up_id` and `SubmissionJournal.send`
in `server.py`. Recheck the current turn under the dispatch lock and retain the
receipt even if the transcript has not caught up. In `ui/app.js`, see
`followUpInstruction` for Markdown and identity checks, `resultButtons` for
fresh session checks and draft preservation, and `confirmThreadAction` for
explicit consent. Never turn arbitrary answer text into an executable command.

Use `tests/action-fixture.cjs` to exercise the visible button, cancellation,
thread changes, a newer answer during confirmation, uncertain delivery and
repeat polls on mobile and desktop. Keep spoken activation separate. For PR
workflows, test the [connector contract](connectors.md), not just a sample
answer, with `tests/ui-pr-prompts.cjs` and `tests/ui-pr-revalidation.cjs`.
