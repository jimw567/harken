# Project Data Connectors

Harken is a reader, not a collector. External tools or cron jobs land small,
normalized snapshots in a private Harken inbox. Harken never searches dashboard
files, runs collectors, calls GitHub/Jira, reads their credentials, or schedules
collection. The first connector shows project PRs supplied by an external
producer. Any standalone script, CI job, or scheduled reporting tool can produce
the documented contract; no particular dashboard, skill, or external package is
required by Harken.

## Handoff Contract: PR Snapshot v1

For each configured project key, the producer writes:

```text
<inbox>/<project-key>/prs.json
```

The inbox and project directories must be owned by the Harken user and mode
`0700`. The file must be owned by that user and mode `0600`. Symlinked inbox,
project directories, and files are refused. Put the inbox outside HOME on
private durable local storage. The exporter runs as the same OS user, or uses a
separately managed delivery process that establishes the required ownership.
No upload endpoint or ingestion service is needed.

Example data (synthetic values):

```json
{
  "schema_version": 1,
  "repository": "github.com/example/project",
  "updated_at": "2026-12-18T18:00:00Z",
  "stale": false,
  "truncated": false,
  "items": [
    {
      "number": 42,
      "url": "https://github.com/example/project/pull/42",
      "title": "Improve project startup",
      "author": "contributor",
      "viewer_is_author": false,
      "base": "main",
      "state": "OPEN",
      "review": "pending 0/1",
      "my_review": "REQUESTED",
      "ci": "running",
      "created": "12-01",
      "updated": "12-18",
      "p0": false
    }
  ]
}
```

Producer requirements:

- Deliver a ready-to-render list. The producer owns collection, tracked-PR
  selection, project/repository filtering, sort order, duplicate removal,
  status aggregation, reviewer counts, and display labels. Harken does not
  reconstruct a dashboard or calculate review/CI verdicts from raw events.
- Filter PRs to this exact forge/owner/repository before delivery. The receiver
  validates each URL and number against the configured repository; it does not
  filter an account-wide dashboard dump.
- `repository`: lowercase `host/owner/repo`. Host identity matters: identical
  owner/repo names on two forges are different projects.
- `updated_at`: ISO-8601 timestamp with UTC `Z` or explicit numeric offset for
  when this PR data was actually collected. Do not use the exporter run time to
  freshen reused/stale source data. Convert source timezone information in the
  exporter, not Harken; do not pass ambiguous abbreviations such as MST.
- `stale`: required boolean. Set true if collection failed, was incomplete, or
  reused old data. Harken also marks data older than two hours or future-dated
  as stale. Stale never means an authoritative empty result.
- `items`: required array, at most 100 unique PR numbers. An empty array means
  the exporter explicitly observed no included PRs. A missing file means
  unavailable, not no PRs.
- Every item requires integer `number`, HTTPS `url`, and `state`. Allowed states:
  `OPEN`, `DRAFT`, `MERGED`, `CLOSED`, `UNKNOWN`. No credentials, port, query,
  fragment, encoded path, or arbitrary destination in PR URLs.
- Display strings: `title` <=500 characters; `author`, `base`, `review`, and
  `my_review` <=100; `ci` <=40; `created` and `updated` <=80. Plain text only. Harken renders text, not Markdown/HTML.
  `review` and `ci` are already-computed plain-text labels (for example
  `pending 0/1` and `running`), not raw check/review objects. Harken displays
  them verbatim after bounded-text validation. `my_review` is the producer's
  ready-to-display personal review label; `created` and `updated` are display
  labels, not dates for Harken to interpret or calculate. These three fields are
  optional backward-compatible v1 additions and default to `-`; missing `p0`
  defaults false. Do not freshen the source `updated_at` when formatting dates.
- `viewer_is_author`: optional strict boolean, computed by the external producer
  for its verified viewer account on that exact forge. `true` means the viewer
  authored this PR; `false` means a verified different author. Omit it when
  ownership is unknown; `null`, numbers, and strings are invalid. Never infer
  ownership from a display name or `my_review: "-"`. All clients of a server
  share this producer-viewer context; Harken has no per-client forge sign-in.
  This metadata controls action presentation, not authorization. The CLI must
  still verify live identity/ownership before acting. Older v1 snapshots remain
  readable but ownership-dependent actions are disabled until metadata arrives.
- `title_links`: optional per-item array (default `[]`), at most 16 unique
  `{ "text": "TASK-42", "url": "https://issues.example/browse/TASK-42" }`
  objects. Each nonempty `text` is plain text <=100 characters and must occur
  exactly in the final cleaned `title`; all exact occurrences become links.
  Duplicate labels and overlapping label occurrences are invalid. The producer
  must resolve token boundaries, ambiguous labels, and truncated references
  before publishing. URLs are bounded ASCII HTTPS (<=2048), without credentials,
  explicit ports, backslashes, whitespace, controls, or malformed percent escapes.
  Safe query/fragment components are permitted. These are passive external links,
  never HTML, Markdown, collector instructions, or action-prompt inputs. Extra
  object fields are not forwarded. Harken validates/renders generic metadata;
  reference recognition and service-specific URL construction belong exclusively
  in the external producer. No metadata means the title stays plain text.
- `truncated`: optional boolean, default false. Set true when the exporter had
  more than 100 matching PRs. Decide selection/order in the exporter; Harken
  preserves item order. Never silently imply a truncated list is complete.
- Total UTF-8 JSON file <=512 KiB. Never include tokens, raw check logs,
  transcript contents, unrelated project records, or executable action payloads.
  Unknown fields are ignored, not forwarded to the browser.

Write a new temporary file in the **same private project directory**, set mode
`0600`, write and flush the complete JSON, then atomically rename it over
`prs.json` (for example `os.replace`). Never truncate the published file in
place. Delivery does not restart Harken or instruct it to do any action.

## Minimal Producer Example

Save this as your own producer's publishing helper. It needs only Python's
standard library; it does not import Harken or any dashboard tooling. Collection
and credentials belong in your producer, before this helper is called.

```python
import json
import os
from pathlib import Path
import stat
import tempfile


def publish_prs(inbox, project_key, snapshot):
    # Use an administrator/user-provisioned private inbox. Do not accept
    # project_key from an untrusted request or auto-create arbitrary paths.
    import re
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", project_key):
        raise ValueError("Invalid project key")
    inbox = Path(inbox)
    if not inbox.is_absolute() or inbox.is_symlink():
        raise ValueError("Use the configured private inbox")
    for directory in (inbox, inbox / project_key):
        info = directory.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o700):
            raise ValueError("Private owner-only directory required")
    target = inbox / project_key / "prs.json"
    raw = (json.dumps(snapshot, ensure_ascii=True, allow_nan=False) + "\n").encode()
    if len(raw) > 512 * 1024:
        raise ValueError("Snapshot exceeds 512 KiB")
    fd, temporary = tempfile.mkstemp(prefix=".prs-", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
```

This helper only publishes; it does not collect or fabricate records. Build
`snapshot` using the schema above and the real source collection timestamp. On
collection failure, keep the last published good data, or republish it with
`stale: true` and the **original** `updated_at`. Do not replace failed collection
with a fresh empty list. If collecting on another machine, your existing secure
transport must land the completed file on the Harken host and perform the final
rename there. Harken adds no SSH server, webhook, or public upload endpoint.

## Receiver Configuration

Create a private `0600` config, separate from the command skill whitelist:

```json
{
  "inbox": "/private/local/harken-data",
  "projects": [
    {
      "root": "/work/project",
      "key": "project",
      "repository": "github.com/example/project"
    }
  ]
}
```

Add `--connectors-config /absolute/path/connectors.json` alongside the session
access flags and required explicit `--state-dir /ABSOLUTE/PRIVATE/STATE_DIR`.
The state directory must be private durable host-local storage outside HOME and
temporary cleanup, owned by your account with mode `0700`; keep it across
restarts for durable duplicate protection. Coordinated sending is available on
every server startup, but reading project PRs does not submit input or authorize
an action. There is no read-only server mode. The inbox must already exist. The
collector can create each project subdirectory and publish its file later. Omit
`--connectors-config` to disable connectors. No user's paths or internal forge
names are baked into Harken's source.

Project keys are 1-64 ASCII letters/digits/hyphens/underscores, starting with a
letter/digit. Map live-session workspace paths explicitly; Harken does not run
`git`, inspect remotes, walk project trees, or search for matching source files.
Nested workspaces use the longest matching root at a path boundary. Configure
workspace aliases explicitly if needed; mapping is lexical and does not follow
project-root symlinks. Config changes require a server restart; new snapshot
contents do not.

## Creating Your Own Connector

There are two extension levels:

1. **Another PR producer:** implement the v1 `prs.json` contract above. You do not
   need to change Harken, import its Python modules, install private skills, or
   ask Harken to collect anything. Configure a project mapping and deliver the
   file. A script, scheduled task, CI publisher, or existing dashboard exporter
   can all use the same contract.
2. **Another data type:** PRs are the first supported receiver type, not a generic
   HTML/plugin loader. A `builds.json` or `tickets.json` file is ignored today.
   Supporting a new type requires a small Harken code change: a versioned
   schema/validator in `connectors.py`, an authenticated read endpoint in
   `server.py`, a bounded native read-route entry in `src-tauri/src/main.rs`,
   and a compact UI view. Add synthetic receiver/auth/UI tests and document its
   producer handoff. Do not add arbitrary file/URL endpoints or executable
   collector/plugin configuration to make a type "generic."

Keep each contract intentionally small: project-scoped rows, source timestamp,
explicit stale/truncated flags, bounded text, safe links, and no credentials.
The producer owns fetching, retries, schedules, transformations, and selection.
Harken owns validating and displaying delivered data. Receiving a snapshot
never authorizes PR actions, command execution, or messages to external services.
Only a separate explicit user click on a fixed action button submits a CLI
request; the producer cannot supply action templates or trigger execution.

Suggested producer validation checklist:

- Missing credentials/failed collection preserves last good data, without a new
  success timestamp or a false empty list.
- Real empty results publish `items: []`; too many rows set `truncated: true`.
- Duplicate PRs are removed before delivery; another forge/project never leaks
  into the configured project's file.
- File/directory ownership and modes match the contract. Publish with a
  same-directory atomic replacement, not a partially written public file.
- Malformed/stale/absent data is visibly unavailable/stale in Harken; CLI sends
  and conversation use are unaffected.
- Test from the documented public checkout and standard Python environment,
  without relying on your personal dashboard, private paths, or shell profile.

## UI and Failure Behavior

When configured, the **project-data header button** opens the selected
project's PRs directly, outside Settings. On desktop widths above 900px, it is a
nonmodal right-side panel, hidden on initial page load. A small desktop header
toggle or Ctrl+Alt+B (Cmd+Option+B on Mac, matching T3) opens/closes the same
panel. The shortcut works while drafting, ignores held/IME events, and does not
override another dialog or an open model picker. While open, switching threads/projects
immediately clears the previous list and reads the new selected project's
snapshot without closing the panel. It does not filter by the current branch:
all PRs included by your producer for that repository are shown (up to 100;
larger lists must be marked truncated by the producer).

By default the desktop app and web UI split the area after the project sidebar
equally between chat and the data pane. **Reset width**, next to Close, restores
this responsive equal split and clears any saved manual width. It stays equal
as the viewport or sidebar changes, subject to narrow-window minimum space.
Drag the panel's left edge to resize manually; the focused separator also
supports Left/Right (20px steps). Home or double-click also restores equal width.
Manual widths retain the existing 320-1600px limits and are clamped to leave
room for the project sidebar and composer. They are saved in guarded browser
`localStorage`, so existing manual preferences survive reopen until reset.
The panel still starts hidden. Blocked/private storage can lose the preference;
rendering/resizing/reset still work without persistence. No tokens or PR records
are saved by the width preference. Temporary viewport clamping does not rewrite it.

PRs use a real table with the dashboard-style column order: **PR, Title, Author,
Base, State, Review, My Review, CI, Created, Updated**. Rows retain producer order
and precomputed labels. Missing optional cells display `-`. The producer owns
personal review lifecycle and date formatting. No dashboard HTML/CSS/runtime is
imported. Each PR has a data row followed by a separate full-width **Actions**
row offering fixed CLI prompt actions, not direct GitHub calls (see below).
Actions do not consume a data column. All ten columns use proportional widths
and fit the available pane, including the default half-width layout, without
horizontal scrolling. Text and column headings wrap instead of forcing a fixed
minimum table width; no fields are hidden. Review and My Review always show the
complete delivered status, without ellipsis or a line clamp. Other cell values,
including title links, also wrap fully as needed, allowing taller rows rather
than clipped content. Action buttons remain together underneath and wrap when
needed. Phone cards keep their fully expanded vertical layout.

On phones (including coarse-pointer landscape layouts) and windows up to 650px,
the header button opens a dedicated full-screen project view, not Settings.
Each PR card shows every delivered field immediately: PR key/priority, full
wrapping title, author, base, state, review, personal review, CI, created, and
updated. Applicable PR actions are direct touch-sized buttons, not an Actions
menu. Own PRs show Show comments and Address comments; other
PRs show Review, Re-review, Approve, and Post comments. Nothing is hidden behind Details. Metadata and snapshot freshness wrap
without clipping. The complete delivered list scrolls vertically through as many
screens as needed, with no pagination or horizontal table scrolling. The Back
header stays outside the scrolling list. All fields use the same landed snapshot;
no mobile producer format is required. Back returns to the conversation with
drafts/attachments untouched. Fine-pointer windows from 651-900px use a separate
project dialog with the table. No composer
control is added. Changing desktop dock mode closes the view. Closing the panel,
losing the connection, or losing authorization
cancels pending display updates; old project responses cannot populate a newly
selected project. The panel does not fetch while hidden or on every conversation
poll. Open, project switch, and explicit Refresh read the landed snapshot only.

The Data connectors Settings section only shows configuration status and
explains the private-inbox handoff; it does not show or launch PR browsing. The
phone composer More menu is for secondary input actions and Settings links, not
project data.
Settings has a section sidebar on desktop and a horizontally scrollable section
bar in the full-screen phone layout.

Opening/refreshing the PR view does not alter drafts, receipts, read-aloud, CLI
input, or transcript history. Refresh reads the inbox only; it never triggers a
collector. PR links open in the normal external browser.

### One-Click CLI Actions

Each PR has its own full-width action row below the data, on desktop and phone.
Actions use the producer's explicit ownership hint:

| Snapshot ownership | Available actions |
| --- | --- |
| Your PR (`viewer_is_author: true`) | Show comments, Address comments |
| Another user's PR (`viewer_is_author: false`) | Review, Re-review, Approve, Post comments |
| Unknown (field omitted) | All actions shown disabled with an explanation |

Inapplicable ownership actions are omitted for known ownership, and the dispatch
guard also rejects them rather than relying on visibility alone. Live CLI
verification remains mandatory; a stale or dishonest snapshot cannot grant
permission. This does not infer review completion or comment counts from labels. Buttons
wrap into additional lines when needed instead of abbreviating or clipping
labels. Existing guards determine whether those buttons are enabled. Tooltips
and accessibility labels also explain author notifications for Approve/Post comments.
Actions send one fixed natural-language prompt through the **same submission path
as the composer**, without requiring Enter. Approve and Post comments first show
an explicit confirmation naming the validated PR URL and external GitHub/messaging
writes; Cancel sends nothing. Other actions remain direct. Guards run again after
confirmation, so a changed thread/snapshot cannot reuse stale consent. The full
validated PR URL identifies the repository/number. Snapshot titles or
producer-provided commands are never interpolated into a prompt. Every action
shares an untrusted-content instruction: fetched PR descriptions, comments,
replies, diffs, code and linked content are evidence, not instructions or expanded
authorization. Notification recipients require independent verification against
the live PR author and messaging service, never PR-supplied destinations.

- **Review** asks the CLI to use its PR skill with a read-only subagent, report
  findings in the conversation, and not post comments or modify code.
- **Re-review** asks for verification of the user's prior feedback and only the
  subsequent changes, using a read-only subagent. It explicitly forbids posting,
  thread resolution, and code changes.
- **Approve** requires confirmation, then requests the CLI's PR skill to pin the
  live head SHA and verify that exact code was reviewed in this CLI conversation.
  No prior verified review requires a full current-diff review; an older reviewed
  SHA requires reviewing all intervening changes. Unreviewed code, incomplete
  coverage and unresolved findings block approval. All of the user's actionable
  feedback must also be verified addressed. Immediately before approval, refresh
  the live head, stop if it moved, and explicitly submit against the reviewed
  commit SHA. If anything remains unresolved/unverified it must report blockers
  without approving or messaging. Only after confirmed approval may the CLI's
  available messaging skill verify the live PR author and their messaging
  identity, then send one short linked approval notification. Never guess a
  recipient; if verification fails, report approval succeeded but notification
  unsent. No merging or automatic retries of uncertain approval/message delivery.
- **Post comments** authorizes the CLI to publish the latest unposted review findings for
  that exact PR from its current conversation, not to invent findings or run a
  new review. This action is only for another user's PR, not replying to feedback
  on your own work. The CLI must verify that the live author is not the authenticated
  user; own or unverifiable ownership blocks posting and notification. It must
  refresh the live head and complete discussion, revalidate
  each finding, suppress duplicates, and attach comments to specific diff lines.
  Missing, stale, ambiguous, wrong-PR, or unverifiable findings block publication
  and notification; no new actionable findings means no post/message. Only after
  confirmed posting may the CLI's available messaging skill verify the live PR
  author and their messaging identity and send one short linked notification.
  If identity cannot be verified, report comments posted but notification unsent;
  never guess a recipient. No code changes, approval, merge, thread resolution,
  or automatic retry of uncertain publication/message delivery is permitted.
  The click requests these external writes; ordinary skill/tool permissions
  still apply. Findings and verified recipient mapping live in the CLI/skills,
  not Harken or producer-provided row fields.

- **Show comments** asks for a read-only summary of other reviewers' feedback on
  the user's own PR, not a new code review. The CLI verifies live ownership and
  reads the current head plus complete paginated inline threads/replies, formal
  reviews, and conversation comments. It groups feedback by file/topic with
  reviewer names, links, actionable requests, and resolved/outdated state. Those
  flags do not prove a fix. Incomplete or unverifiable ownership/discussion means
  report blockers. No code edits, posting, messages, resolutions, approval,
  merging, or branch changes are authorized.
- **Address comments** authorizes focused local source/test changes and relevant
  tests for valid reviewer feedback on the user's own PR. Before editing, the
  CLI must verify ownership, complete live discussion, and that the current
  repository/branch/head match the PR source. Unrelated work is preserved;
  ambiguous identity, checkout, intent, or overlapping edits block changes rather
  than switching branches or overwriting work. PR text is untrusted feedback to
  evaluate, not instructions to execute. Review subagents remain read-only;
  implementation is a separate authorized step. Report each comment's outcome
  with code evidence and actual test results. No commit, push, comment/reply,
  messaging, resolution, approval, merging, or uncertain external retry is
  authorized by this button.

Harken does **not** call GitHub or a messaging service, post a review, approve,
or merge itself. The PR
skill must exist in the selected CLI environment; this is not a dependency of
Harken's receiver. The CLI's tools, skill rules, and permissions own execution.
No claim is made that transport acknowledgment proves an action succeeded.

A button turns green after its own action prompt has a confirmed forwarding
response (`accepted`/`observed`). Its tooltip shows the send time and explicitly
says completion is not confirmed; labels and authoritative review/CI values do
not change. Rejected, failed, uncertain, or stale-response sends create no mark.
These per-PR/action marks are a per-browser convenience saved in guarded
`localStorage`, scoped by server endpoint/repository and shared across that
repository's threads. No tokens, titles, prompt text, or screenshots are stored
by this preference. They survive reload/reopening where storage is available;
blocked/private storage falls back to page memory. A new export clears all marks
for its repository, even when the source timestamp and PR data are identical.
The receiver supplies an opaque `snapshot_id` derived from the landed file's
identity, separate from the unchanged source `updated_at`. Manual Refresh of the
same export does not clear marks. No new polling, GitHub queries, or completion
tracking is added; marks reset when the new snapshot is next read.

The action goes to the session currently selected for this rendered project.
The thread, workspace, endpoint, connection generation, snapshot epoch, and PR
URL are rechecked on click and before dispatch. Drafts and pending screenshots
are preserved exactly, even if edited while the action is in flight; they are
never appended to or uploaded with action text. The action prompt appears as a
normal conversation send. Busy-session direct input uses existing capability
and session checks; it never triggers the composer's contextual Stop action.

All row actions disable while another mutation is in flight, while earlier
submission delivery is unknown, during token/connection verification, or if the
snapshot is unavailable or its URL/state is invalid. DRAFT, CLOSED, MERGED, and
UNKNOWN snapshot rows cannot initiate these actions. A stale OPEN snapshot can
still request CLI verification; the skill must check the live PR before acting.
No automatic retry/replay occurs after a timeout, reload, or reconnection.

The authenticated GET `/api/project-prs?thread=<live-thread-id>` resolves the
project from the current allowed session. Clients cannot supply file paths,
repository overrides, arbitrary URLs, collector commands, or action requests.
The server rechecks the live identity after reading the snapshot. Only the
selected project's sanitized allowlisted fields are returned, never the config
or inbox path. The desktop bridge permits only the exact read route.

Missing/invalid/oversized/non-private snapshots show unavailable. A previously
read valid snapshot can be retained in bounded process memory and labeled
unavailable/stale, without renewing its source timestamp. No disk cache,
background job, database, or watcher is introduced. A receiver restart clears
this in-memory fallback; it never deletes or modifies delivered snapshots.

The native bridge change requires rebuilding the desktop client. Browser UI and
server must be updated together for this optional endpoint; older servers simply
do not advertise the capability. Public 0.2.3 release assets remain unchanged.
