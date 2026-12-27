# Code and File Viewer

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Harken has a temporary, read-only code viewer and bounded project file browser,
not an IDE. It uses a locally bundled syntax highlighter; no CDN, additional
service, model call, editor extension or terminal command is needed.

## Open and Navigate

- **Project files:** choose **Files** in the conversation header, then choose a
  folder or file. Browse ordinary files even if no response or PR references
  them. **Project root**, **Up**, **Containing folder**, and **Refresh** remain
  inside the selected thread's verified project. There is no arbitrary host-path
  input, recursive search, editing, downloading of binaries, or file execution.
  Project browsing works independently of the optional PR/source exporter.
- **Conversation code blocks:** choose **Expand** beside Copy. This opens only
  that exact snippet; it does not claim the rest of its source file exists.
- **Verified file references:** a producer-bound `src/example.py:100` reference
  opens supplied source at that line. Unverified references stay plain text.
- **PR panel:** an optional **View <path>** control opens a delivered file whose
  producer revision matches that PR's delivered head and number.

On a fine-pointer desktop wider than 900 pixels the viewer takes the PR panel's
right-side space. It is not a permanent tab or a second simultaneous panel. On
phones and touch layouts it fills the screen. **Close** or Escape returns to the
conversation or reopens the PR panel, depending on where it was opened. Drafts,
images and conversation scroll position are preserved. No phone composer focus
or keyboard is requested on return. Thread/connection changes close the viewer
and discard late source responses rather than showing them in another thread.

The header names the relative path. Exported sources show their exact commit;
project browsing instead says **Working-tree file** with a SHA256 content digest,
explicitly **not a commit**. Local uncommitted changes may be visible; this is not
reviewed-head evidence. Project reads are explicit and not background-polled.
Empty and limited directory listings are labeled. Unavailable, blocked, binary,
oversized, changed, or invalid entries clear previous code and disable Copy,
never fall back to another file.

For delivered sources, the header names the path and exact commit. Scroll through the full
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

## Markdown Preview

For complete `.md` working-tree files, **Source / Preview** switches presentation
of the **same already-loaded bytes**. Source is the default on every file open
and refresh. Preview supports headings, paragraphs, emphasis, lists, quotes,
fenced code, rules and tables; task checkboxes are inert text. The working-tree
SHA256/not-a-commit label stays visible. **Copy always copies the exact original
source**, including original line endings, regardless of mode. Go to line is a
Source-only control. Source and Preview keep separate scroll positions until the
file changes or closes. This does not add preview for delivered snippets or
commit exports, other file types, diagrams, math, includes or Markdown plugins.

A dedicated local parser escapes raw HTML as text, renders images as alt text,
and renders links/autolinks as inert labels. Relative paths and fragments do not
navigate or fetch files. It then sanitizes an allowlisted presentation fragment
before insertion, rejecting scripts, SVG, embedded documents, media, forms, URL
attributes, styles, IDs, custom classes and event handlers. No image, stylesheet,
font, script, link target or other external resource is requested. Preview never
interprets commands, review footers or code as actions and uses no model calls.
The conversation renderer's external-link and snippet controls are not reused.

Preview has a smaller limit than source viewing: **64 KiB and 2,000 lines**, at
most 524,288 UTF-16 code units of generated markup, 5,000 DOM nodes and depth 32.
Unsupported content, missing sanitization support, parser errors or budget excess leave Source
available with an explanation; no partial preview is inserted. Parsing is
synchronous with bounded input, not a worker-enforced wall-clock deadline.
Closing, file navigation, refresh, or thread/project/connection changes clear
preview content and reject late file responses. No backend file-access rules or
read limits are broadened; toggling preview does not issue another file read.

## Project Browser Safety and Limits

`GET /api/project-files` accepts exactly one authenticated `thread` binding and
one relative `path` (empty for the root). Invalid queries return 400, blocked
paths 403, unavailable/changed paths 404, and binary/oversized/unsupported text
415. Authentication and Host/Origin checks still run before project access. Errors do not include absolute host paths or file content. The server, not
the caller, selects the
root from the current authorized native session and rechecks the binding around
the read. It opens only one directory or file per request. Changing threads,
project identity, or connection invalidates pending browser reads.

Requested paths cannot be absolute or contain dot/dot-dot components, controls,
backslashes, query/fragment syntax, or encoded traversal. This conservative first
version supports bounded ASCII path names, including spaces: each component
starts with an ASCII letter, digit or underscore, followed by letters, digits,
underscore, space or `.()+@,=-`; trailing dots/spaces are refused. Hidden
components are excluded. Requested symlinks are refused even when they point inside the
project, along with hard-linked files, special files and nested mounts. A
legitimate configured project-root alias is resolved and revalidated separately;
users cannot supply an alternative root. Descriptor-based reads check filesystem
identity and concurrent replacement, with no cached content fallback.

Known credential/key/secret files and private configuration, state, log, build,
cache and dependency locations are excluded by a conservative name policy. The
running server's private state, configured connector inbox/configuration and
configured pairing QR file are also protected by their actual paths, even with
unusual names. This is **not content-based secret
redaction**: an ordinary allowed source file can contain secrets. Only browse
projects whose ordinary source is appropriate for every paired authorized client.
A shared host account or compromised paired browser is not made safe by this
feature. Blocked names are not disclosed through directory listings. The policy
is intentionally conservative: ordinary configuration files, logs, generated
outputs, dependency trees and hidden source directories may also be unavailable;
there is no browser-side override or permission-bypass control.

Text reads are limited to 256 KiB and 20,000 LF-based lines. Invalid UTF-8,
binary/control-bearing data, oversized content, unsupported filesystem features,
and changing files are refused without partial content. Empty text files are
valid. Relative paths are at most 512 ASCII bytes and 32 components; each name
is at most 128 bytes. Each listing scans at most 2,000 entries and 64 KiB of entry
names, returns at most 500 entries, and stays within a 2 MiB serialized response
budget. A listing with omissions says it is limited and is not proof that no
other files exist; it reveals neither excluded names nor their count.
This descriptor/mount-identity implementation requires Linux filesystem support;
unsupported systems fail closed instead of weakening path checks. No recursive
filesystem walk, watcher or background file poll is added.

## Explicit Producer Handoff

Snippet expansion and selected-project browsing work without an exporter.
Commit-pinned response/PR source links still require source content published by
an external producer. That source-ID route never opens repository paths or falls
back to the working tree. Neither route runs Git, follows transcript file URLs,
or fetches source services.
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

This implementation adds neither editing nor general filesystem access. The
file browser reads only bounded entries beneath the selected live project's root,
not arbitrary host paths, and cannot execute files or send agent prompts. It does
not embed VS Code, Cursor or Monaco. A native desktop build must include the
project-files GET-route allowlist and bundled assets; updating only the Python
server cannot update an installed native binary. Activate backend changes with
an explicitly authorized server restart, then reload the browser UI. Browser/phone layout tests use synthetic fixtures; they do not
claim physical iPhone Safari validation.
