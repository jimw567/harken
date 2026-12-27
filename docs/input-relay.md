# Structured CLI input

When a supported hook pauses, the thread shows **Waiting for input**. Select
it to review the request above the composer. Choose an answer or decline it.
**Use terminal** releases the hook without a decision so the CLI can run its
normal flow. The hook is synchronous: the original dialog is not necessarily
visible in the terminal until that handoff. Other threads remain usable.

A decision goes to one live hook, not to chat. Nothing types in the terminal,
resends a command, changes permission rules or accepts an answer from voice.
A forwarded decision is not proof the CLI executed a tool or changed model.
The ordinary submission receipt can expire independently. Do not send the
original command again because its receipt expired.

## Opt in

This facility is off by default. Use a trusted Linux host and trusted paired
clients only. **Every holder of the existing Harken bearer token can see and
answer these requests for authorized threads.** Command arguments, paths and
questions can contain private information. Keep the server and the hook on the
same machine and user account, using the same private 0700 state directory
outside the home directory. Do not share the state directory between hosts.

1. Install matching server and UI code. Start Harken with its usual options
   and `--input-relay`. Reload the browser UI. For the native desktop app,
   build and install the matching client too.
2. Configure only the desired **synchronous command hooks** in trusted Claude
   Code user settings. Merge into existing arrays, preserving other hooks and
   matchers. Do not install a second copy, replace the Herdr integration, or
   put hook executables in an untrusted checkout. Use absolute paths, quoting
   them for the shell where needed. The model hook requires Claude Code
   2.1.251 or later. Example for model changes and multiple choice only:

```json
{
  "hooks": {
    "PreModelSwitch": [{"hooks": [{
      "type": "command", "timeout": 150,
      "command": "/opt/harken/bin/harken-input-hook --state-dir /private/state/harken"
    }]}],
    "PreToolUse": [{"matcher": "^AskUserQuestion$", "hooks": [{
      "type": "command", "timeout": 150,
      "command": "/opt/harken/bin/harken-input-hook --state-dir /private/state/harken"
    }]}]
  }
}
```

For trusted source installs, substitute `/absolute/python -I -B
/absolute/input_relay.py --state-dir /private/state/harken` as one command.
Check the hooks are loaded in the intended CLI sessions. An existing dialog
cannot be retrofitted. To disable, remove only these hook entries and omit the
flag on the next server start.

## Coverage and limits

- `PreModelSwitch`: warm-cache changes to another model. Shows the source,
  requested and canonical models, and the CLI's estimate excluding the reply.
  This can also intercept local picker or SDK switches; it is not proof of a
  Harken request. Only **Switch model** returns allow.
- `PreToolUse` for `AskUserQuestion`: one to four questions with labeled
  choices, including multi-select. No default selection. Use terminal for
  free text, previews or ambiguous comma-containing multi-select labels.
- Optional `PermissionRequest`: use the same command and timeout with an
  explicit matcher such as `^Read$` or `^Bash$` only if comfortable exposing
  those requests to paired clients. Only an absolute ASCII file path for
  Read or a single printable ASCII Bash command with optional description
  is supported. No hidden arguments, extra flags or permanent permissions.
  **Allow once** applies to the entire displayed operation, including any
  shell expansions or compound commands. This is not a sandbox.
- Optional `Elicitation`: use the same command and timeout with a matcher for
  a specific trusted MCP server. Supports one required string enum, not
  authentication URLs, free text, passwords or arbitrary schemas. Sending
  a response shares the selected value with that server.
- Other shapes, plans (the CLI can reread the file after the hook returns),
  subagents, Codex and terminal-only dialogs stay native. This is not a
  terminal emulator. Native permissions and other hooks still apply.

The server checks the Unix socket peer's UID and native process ancestry,
Herdr server, pane, terminal, session, transcript path and process lifetime at
registration and again for reads and answers. Pending requests are memory-only,
one per thread, identified independently of thread numbers. The sidebar gets
an opaque ID, not question text. There is no answer history or automatic retry.
This is coordinated control, not isolation from other processes on the same
account. Avoid concurrent terminal input and pane lifecycle changes.

Before registration, unsupported input, overlap or an unavailable relay leaves
the native flow alone. Once registered, the hook normally denies or declines
on loss of the connection to Harken or after 120 seconds without an answer.
Closing just the browser does not cancel the wait. Configure a longer CLI
hook timeout as above; if the CLI kills a hook, its own timeout behavior
applies. Inspect the terminal if delivery is uncertain. See the
[Claude Code hooks reference](https://code.claude.com/docs/en/hooks).
