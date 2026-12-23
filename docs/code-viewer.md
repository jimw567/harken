# Code and File Viewer

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Harken has a temporary, read-only code viewer, not an IDE or repository browser.
It uses a locally bundled syntax highlighter; no CDN, additional service, model
call, editor extension or terminal command is needed to view delivered code.

## Open and Navigate

- **Conversation code blocks:** choose **Expand** beside Copy. This opens only
  that exact snippet; it does not claim the rest of its source file exists.
- **Verified file references:** a producer-bound `src/example.py:100` reference
  opens supplied source at that line. Unverified references stay plain text.
- **PR panel:** an optional **View <path>** control opens a delivered file whose
  producer revision matches that PR's delivered head and number.

On a fine-pointer desktop wider than 900 pixels the viewer takes the PR panel's
right-side space. It is not a permanent tab or a second simultaneous panel. On
phones and touch layouts it fills the screen. **Back** or Escape returns to the
conversation or reopens the PR panel, depending on where it was opened. Drafts,
images and conversation scroll position are preserved. No phone composer focus
or keyboard is requested on return. Thread/connection changes close the viewer
and discard late source responses rather than showing them in another thread.

The header names the path and exact commit for files. Scroll through the full
supplied file, use **Go to line**, or Copy its delivered text. The referenced line
is highlighted. Line rendering is windowed so large files do not create tens of
thousands of DOM rows. Complete files remain navigable from first to last line.
A partial export says **Limited range**, lists its delivered range/total, and
refuses jumps outside that range. Missing, replaced or mismatched sources show
an unavailable message, never a current-file or local-path fallback.

Python, C/C++, JavaScript/TypeScript, shell, JSON, YAML, Markdown, diff and other
common bundled grammars are supported. Unknown languages and sources over 64K
characters use plain text. Source records are limited to 256 KiB and 20,000
lines; larger/binary files are not silently loaded. Expand is disabled for
oversized response snippets. Syntax coloring is presentation, not execution or
proof that source is valid. Code is excluded from response read-aloud as before.

## Explicit Producer Handoff

Snippet expansion works without setup. File viewing requires source content
published by an external producer. Harken never opens repository paths, walks
workspaces, runs Git, follows transcript file URLs, or fetches source services.
Existing [connector configuration](connectors.md) maps an authorized session's
project to a private inbox key and exact lowercase `host/owner/repo` identity.
The optional file is `<inbox>/<project-key>/code.json`, separate from `prs.json`.
This also works when no PR rows are currently delivered.

Only authenticated live-thread reads are allowed. `GET /api/code` accepts exactly
`thread=<64 lowercase hex>` and `source=<64 lowercase hex>`, not paths, URLs,
commands, requested revisions or filesystem roots. Source IDs pin complete
content and metadata. Changing content requires a new ID; an absent old ID
returns unavailable. Keep old records in the bounded manifest when old response
links should remain usable. This is not an automatic history/archive service.

Provision the inbox and project directories outside HOME as owner-only mode
`0700`. Publish an owner-only regular `0600` file with one link, atomically via a
same-directory temporary file and rename. No symlink component is followed.
Stable bounded reads reject concurrent replacement and malformed exports;
there is no last-good code fallback. All paired clients can read exports for
allowed projects: publishers must not include secrets, unrelated files, private
keys, logs or content they do not intend those clients to see. Harken is not a
security boundary against another process running as its user.

### Manifest Schema 1

The top-level object has exactly these keys:

```json
{
  "schema_version": 1,
  "repository": "forge.example/team/project",
  "sources": [],
  "references": []
}
```

A source has exactly the following fields, plus optional `pr_number`:

| Field | Meaning |
|---|---|
| `id` | Content ID using the canonical recipe below |
| `path` | Relative normalized repository path, not a host path |
| `revision` | Full lowercase 40- or 64-hex commit ID verified by the producer |
| `language` | Bounded plain grammar name, such as `python` or `plaintext` |
| `text` | UTF-8 source; no nontext controls except tab, CR and LF |
| `start_line` | First delivered line, integer >=1 |
| `total_lines` | Complete source line count, integer >=0 |
| `complete` | Strict boolean; true requires start 1 and the entire file |
| `pr_number` | Optional positive PR number for head-matched panel controls |

Paths are at most 512 UTF-8 bytes and cannot be absolute or contain empty/dot/
dot-dot components, backslashes, colons, query/fragment markers or controls.
Ordinary spaces are allowed. Language is `[A-Za-z0-9][A-Za-z0-9_+.-]{0,31}`.
Count lines by splitting on LF and dropping one final empty segment; empty text
has zero lines. CR is retained in the stored text/hash/copy; display omits CR at
line ends and shows embedded bare CR as the literal `\\r` to preserve LF line
numbering. Partial records must describe a nonempty range contained in
`total_lines`; complete empty files use start 1 and total 0.

Compute `id` from the entire source record **excluding `id`**, including optional
`pr_number` when present:

```python
import hashlib
import json

source_id = hashlib.sha256(json.dumps(
    record_without_id, ensure_ascii=True, sort_keys=True,
    separators=(',', ':'), allow_nan=False,
).encode('ascii')).hexdigest()
```

The manifest is at most 2 MiB, with at most 32 unique sources and 128 references.
Every record and content ID must validate; a malformed record rejects the whole
manifest. No hidden host paths, executable payloads or unrecognized fields.

A reference object has exactly these fields:

```json
{
  "message_id": "saved-final-assistant-message-id",
  "text_sha256": "<SHA256 of exact returned message.text UTF-8>",
  "label": "src/example.py:100",
  "line": 100,
  "source": "<validated source id>"
}
```

The label must equal the source path plus colon and decimal line, appear as a
bounded literal in that exact saved assistant text, and point inside the
supplied range. The server matches the message ID and text hash before exposing
`code_references`; it does not recognize arbitrary file references on its own.
Only parser-verified final Claude responses currently support producer-bound
references. Codex and user messages do not gain guessed finality; snippet Expand
works independently. Code links are display/navigation hints, never evidence
that a review is complete or permission for edits/approval/actions.

### Standalone Producer Example

`examples/export_code.py` is an explicit offline example for a local Git
repository. It reads named blobs from the exact commit, never dirty working-tree
files, checks paths/text/size, and writes schema-1 JSON to stdout. It does not
publish, collect services, inspect native transcripts, modify a repository, or
run as part of Harken.

```sh
python examples/export_code.py \
  --repo-dir /work/project \
  --repository forge.example/team/project \
  --revision <full-commit-id> \
  --path src/example.py \
  --pr-number 42
```

For conversation links, explicitly pass `--message-id` and `--message-text-file`
containing the exact saved `message.text`. Eligible literal references are then
bound to its SHA256. The helper never searches sessions or chooses a response.
The caller is responsible for correct repository/commit/message provenance,
reviewing exported content, and atomic private publication to `code.json`.
This example does not configure a personal producer or add an automatic export
schedule. Message cache revisions include manifest identity, so a later explicit
export can supply links without rewriting transcript text.

## Limits and Verification

This implementation adds neither editing nor general filesystem access. It does
not embed VS Code, Cursor or Monaco, and has no repository tree or arbitrary open
file box. A native desktop build must include the new exact GET-route allowlist
and bundled assets; updating only the Python server cannot update an installed
native binary. Browser/phone layout tests use synthetic fixtures; they do not
claim physical iPhone Safari validation.
