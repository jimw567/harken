# Project Data Connectors

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Harken is a reader, not a collector. External tools or cron jobs land small,
normalized snapshots in a private Harken inbox. Harken never searches dashboard
files, runs collectors, calls GitHub/Jira, reads their credentials, or schedules
collection. The first connector shows project PRs supplied by an external
producer. Any standalone script, CI job, or scheduled reporting tool can produce
the documented contract; no particular dashboard, skill, or external package is
required by Harken.

## Optional Multi-Repository Snapshot v2

A project may show multiple explicitly mapped repositories in one PR panel without
mixing their identities. The existing v1 mapping and snapshot remain unchanged.
Use this mutually exclusive receiver mapping (synthetic example):

```json
{"root":"/workspace/project","key":"project","repositories":["forge.example/team/fork","forge.example/community/project"]}
```

`repositories` contains 1-8 unique canonical lowercase identities, never author
filters, credentials or collector commands. The producer writes the same private
`<key>/prs.json` path with an exact v2 container:

```json
{"schema_version":2,"repositories":[
  {"schema_version":1,"repository":"forge.example/team/fork","updated_at":"2026-12-23T10:00:00Z","stale":false,"truncated":false,"items":[]},
  {"schema_version":1,"repository":"forge.example/community/project","updated_at":"2026-12-23T09:55:00Z","stale":false,"truncated":false,"items":[]}
]}
```

Every configured repository appears exactly once, including explicit empty results.
Missing, extra, duplicated or URL-mismatched sections fail closed; the aggregate
100-row/512-KiB project limits still apply. Each section retains its actual source
timestamp, stale/truncated flags, versions, ownership, head and status metadata.
The producer owns team/author selection and collection; Harken never discovers
upstream PRs, guesses team membership or imports another repository under a fork's
identity. Author-filtered exports can include only data the external collector
actually fetched; an absent upstream source is not a fresh empty list.

The panel groups repository sections with explicit identity/freshness labels and
preserves row order within each. Counts aggregate delivered rows. Updates and
handled watermarks remain per repository/generation/PR number. Child snapshot IDs
bind the exact landed export and repository, so two repositories' PR #42 cannot
share action context or acknowledgment. The existing action payload/native bridge
schemas are unchanged. Acknowledging one section does not clear another section's
highlights, and stale/unavailable sibling state cannot overwrite a fresh section.
Native full-URL review completion matches one exact section; a bare PR number
present in several sections refuses controls until a full URL identifies it.
Warm cache and display metadata still grant no authority. Existing v1 code-source
exports do not authorize source viewing for a multi-repository mapping; these
remain unavailable until an independently verified compatible producer exists.

This is a capability addition only: changing live mappings, collecting/exporting
real data, changing schedules and restarting remain explicit operations.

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
      "review_tooltip": "0 approvals out of 1 tracked human reviewer. Pending: reviewer-one. This is not a required-approval quota or a count of comments resolved.",
      "my_review": "RE-REVIEW R2",
      "my_review_tooltip": "Round 2 requested; 1 completed review round. Direct review request pending. Last reviewed 2026-12-18 08:00 UTC. A pending request alone does not identify who requested it.",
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
  exporter, not Harken; do not pass ambiguous abbreviations such as MST. The
  connector header formats this explicit instant in the viewer's browser/device
  local time, including its timezone and daylight-saving offset, with no alternate
  timestamp tooltip. This changes presentation only, not
  source freshness, stale detection, or the producer's per-PR display labels.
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
  labels. Date-only/yearless labels such as `12-24` remain unchanged: Harken
  cannot infer their missing year or timezone. Explicit full timestamp instants
  instead display in the viewing device's local timezone, including hover text.
  These three fields are optional backward-compatible v1 additions and default
  to `-`; missing `p0` defaults false. Do not freshen the source `updated_at` when
  formatting dates. Localization is presentation only: raw fields, source
  timestamps, comparisons, versions, ordering and action evidence are unchanged.
- `review_tooltip`: optional plain text, <=2000 characters, supplied by the producer
  from its verified review details. Use it to explain the review ratio and name
  approving, changes-requested, commented, pending, or re-requested reviewers;
  do not include review bodies, commands, credentials, or markup. Harken displays
  it as the Review cell's desktop hover tooltip or iPhone tap-to-expand details,
  without parsing or recomputing verdicts.
  Missing, empty, or identical-to-cell text produces no Review tooltip. Old
  snapshots remain valid. Other cell labels and the source timestamp are unchanged.
  Within bounded producer explanations, explicit ISO `Z`/numeric-offset instants
  and `YYYY-MM-DD HH:MM[:SS] UTC`/`GMT` instants are localized on display only.
  My Review and approval explanations use the same formatter for hover and
  accessible expanded text. Ambiguous zone abbreviations, naive timestamps,
  date-only labels and URL/identifier contents are not guessed or rewritten.
  Raw conversation/code/commands remain verbatim; this is not a transcript rewrite.
- `my_review_tooltip`: optional producer-owned plain-text explanation, <=2000
  characters, for the compact `my_review` label. The producer may explain the
  current review round versus completed rounds, direct/team request evidence,
  own-thread counts, last verdict/time, and whether commits were observed since
  that review. Include only verified collected facts; a pending request does not
  establish who requested it, a reply does not prove a fix, and a round count is
  not a number of unresolved comments. No review bodies, commands, credentials or
  markup. Hover or expand **Next Step** (including `-`) to read the literal
  history and Created date. A legacy review label never supplies a next step.
- `viewer_is_reviewer`: optional `true` for a verified reviewer of someone else's
  OPEN PR. Requires `viewer_is_author: false` and the current `head_sha`. This
  supports **Reviewing** even if no recommendation is available. Absence does
  not establish that the viewer has no responsibilities.
- `next_step` and `next_step_expires_at` are an optional pair. For example:

  ```json
  {
    "next_step": {
      "label": "Re-review R2", "role": "reviewing", "needs_me": true,
      "detail": "A second review was requested.", "secondary": [],
      "head_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    },
    "next_step_expires_at": 1797620400
  }
  ```

  The object has exactly those six keys. Use nonempty plain text for the label
  and each of up to 16 secondary labels (100 characters each), plain text for
  detail (up to 2000 characters) and a strict boolean for `needs_me`. Require
  OPEN, nonempty author and base, exact matching full `head_sha`, and explicit
  `viewer_is_author`. Role must match: `mine` for the author, `reviewing` for
  a verified nonauthor reviewer, `other` for remaining nonauthors. Bind to the
  exact PR, viewer and current observations before publishing. Expiry is an
  integer Unix second no later than two hours after the section's explicit
  ISO timestamp; use an earlier deadline for shorter-lived evidence. Invalid
  bindings reject the snapshot. Stale, truncated, unavailable or expired
  evidence supplies no recommendation. Details and filters never select a
  command, acknowledge an update or change whether an action is available.
  Drafts are display-only: no steps, reviewer flag, actions or attention.
- `approval_presentation`: optional display-only verified assessment with exactly
  `{"head_sha":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","review_decision":"APPROVED","state":"followups","summary":"Optional: simplify the input helper."}`.
  `state` is `clean` (green approval, no follow-ups) or `followups` (yellow
  approval, non-blocking follow-ups); nonempty literal `summary` is <=1000
  characters. The producer must bind its explicit semantic assessment to the
  original approval and current full lowercase head, on a complete, fresh,
  non-draft OPEN PR. Absence is unknown, never clean. Do not derive it from
  approval labels, prose searches, resolved threads, or lack of known comments.
  The existing Review label is preserved beside the short assessment label;
  hover and click/tap/keyboard disclosure show supplied reasons. Stale,
  unavailable, truncated or head-mismatched evidence receives no approval color.
  Awaiting re-review takes display precedence. Independent Review update marks
  use a yellow left border so a clean green approval is not repainted yellow.
  This object never changes attention, approval/merge gates, prompts or consent.
  Producers without original structured evidence must omit it; adding receiver
  support alone cannot classify existing approvals.
- `approval_classification`: optional exact-key display report `{state, head_sha,
  review_decision, summary, checked_at, review_ids, evidence_sha256}`. States are
  `clean`, `followups`, or explicit `unknown`; decision is `APPROVED` or `UNKNOWN`.
  Known classification needs nonempty unique positive review IDs and a SHA256
  original-evidence digest. Plain APPROVED is not a clean/nonblocking assessment.
  Unclassified approvals retain an explicit "Classification: unknown" label,
  never follow-up yellow; an independent update remains a yellow left border. The report must
  match the OPEN row head and expires 15 minutes after its explicit-zone
  `checked_at`. Explicit unknown or expired classification suppresses legacy
  approval color. Stored timestamps remain unchanged; displayed times are local.
- `merge_readiness`: optional exact-key producer report `{state, head_sha, base_sha,
  base_ref, checked_at, expires_at, reasons, policy_sha256, evidence_sha256,
  executor, required_approvals, qualifying_approvals, conversation_required,
  unresolved}`. States are `ELIGIBLE`, `BLOCKED`, `UNKNOWN`, `UNSUPPORTED`.
  `executor` is separately `{state: SUPPORTED|UNSUPPORTED|UNKNOWN, reasons: [...]}`;
  ordinary policy eligibility can be ELIGIBLE while submission is UNSUPPORTED.
  Nullable facts remain unknown, not zero/optional. ELIGIBLE requires full head/
  base identity, safe base ref, both SHA256 digests, known satisfied approval
  quorum and conversation requirement/count. Reports have 1-30 literal reasons
  (<=1000 characters each), counters 0-10000 or null, explicit-zone timestamps,
  and a maximum 15-minute lifetime. Executor reasons are bounded the same way.
  Stale/unavailable/truncated/head-mismatched/expired evidence cannot enable
  Merge. **Next Step** is the only recommendation; there is no separate merge
  verdict. A disabled Merge control retains its reason in the tooltip and
  accessible description. Conflict status remains factual, not a recommendation.
  Expiry rechecks Merge and withdraws expired confirmation
  without querying the forge or refreshing the snapshot.
  Only Merge requires this report for confirmation. ELIGIBLE must include
  verified normal merge permission for the authenticated viewer on the target.
  SUPPORTED indicates executor compatibility, not permission. Neither ownership
  nor source-write access is sufficient. The CLI must still verify live
  authority and all ordinary rules before execution.
  A producer cadence longer than 15 minutes can leave reports absent
  or expired between collections; receiving/exporting cached data cannot renew
  their source timestamps.
- `head_sha`: optional lowercase full 40- or 64-character hexadecimal source-head
  identity. It is required with `review_followup` and `approval_presentation`,
  not inferred from local files.
- `review_followup`: optional current-head workflow metadata, for example:
  `{"state":"AWAITING_REREVIEW","head_sha":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","requested_at":"2026-12-18T17:00:00Z","reviewers":["reviewer-one"]}`.
  This is separate from the last formal `review` verdict. Harken displays
  the compact **Re-review** label in the Review column. Hover/iPhone tap details
  explain **Awaiting re-review** and include **Last review: changes 0/1**, rather
  than pretending an outstanding changes-requested verdict is approval. Allowed only for `OPEN`
  PRs, with a matching `head_sha`, a timestamp no later than snapshot collection,
  and 1-50 unique reviewer logins. The producer must verify fixes were pushed and
  re-review was requested from those reviewers for that head, after their earlier
  actionable feedback. It must remove/update this metadata if the head changes,
  a requested reviewer submits a subsequent review, the request is withdrawn, or
  the PR stops being open. Partial responses may retain only verified outstanding
  reviewers. Do not infer this state from clicking Address comments, local edits,
  newer commits alone, outdated/resolved threads, or a stale changes-requested
  verdict. Harken never contacts the forge or declares feedback code-verified
  fixed; collection and that lifecycle aggregation belong in the producer.
  Until the producer supplies this metadata, the old display remains unchanged.
- `viewer_is_author`: optional strict boolean, computed by the external producer
  for its verified viewer account on that exact forge. `true` means the viewer
  authored this PR; `false` means a verified different author. Omit it when
  ownership is unknown; `null`, numbers, and strings are invalid. Never infer
  ownership from a display name or `my_review: "-"`. All clients of a server
  share this producer-viewer context; Harken has no per-client forge sign-in.
  This metadata controls action presentation, not authorization. The CLI must
  still verify live identity/ownership before acting. Older v1 snapshots remain
  readable but ownership-dependent actions are disabled until metadata arrives.
- `review_resolution`: optional producer-owned conversation gate metadata with
  exactly `head_sha`, `review_decision`, `complete`, `unresolved`, `outdated`,
  `can_resolve`, and `required`. Allowed only on OPEN rows with matching full
  `head_sha`. Decision is `APPROVED`, `REVIEW_REQUIRED`, `CHANGES_REQUESTED`, or
  `UNKNOWN` (not inferred from display Review labels). `complete` and
  `can_resolve` are strict booleans; counts are strict integers 0..10000, with
  `outdated <= unresolved`. Count outdated unresolved conversations, not just
  current-line threads. `required` is a strict boolean only when the producer
  verified the base policy; `null` means unknown, never assume false. Complete
  requires every thread page and exact current head/state verification. A true
  `can_resolve` requires complete data, at least one unresolved thread, verified
  author ownership, APPROVED decision and permission on all unresolved threads.
  This metadata gates the Resolve conversations control; it does not render a
  separate count or policy field. The producer can recommend **Resolve
  conversations** in **Next Step**, but neither the metadata nor that label
  proves a thread is fixed or authorizes resolution. Failed reads must omit
  metadata or mark it incomplete/disabled, never imply no blockers. The
  producer owns collection, policy lookup and aggregation; Harken makes no
  forge calls. Fold this metadata into the existing `review` change version.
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
- `merge_status`: optional per-item object with exactly `state`, `head_sha`,
  `base_sha`, `base_ref`, and `can_update`. Deliver only for OPEN non-draft PRs.
  State is `CONFLICTING`, `CLEAN` (conflict-free, not necessarily merge-ready),
  `BEHIND` (verified conflict-free but behind base), or `UNKNOWN`. Head/base are
  full lowercase 40/64-hex commits, head exactly matching the row's `head_sha`.
  `base_ref` is a 1-200 character safe ASCII short Git ref: no whitespace/control,
  backslash, `~^:?*[`, `..`, `@{`, `//`, leading `-` or slash, trailing slash/dot,
  dot-prefixed or `.lock`-suffixed components, or standalone `@`. `can_update` is
  strict boolean or null, established by the producer from exact source-branch
  write access, not PR ownership or base-repository permission for a fork.
  Unknown mergeability never becomes CLEAN; behind alone never means conflicting.
  Bind collection to stable head/base repository/ref/commits. Invalid metadata
  rejects the snapshot. Missing metadata preserves legacy presentation. No source
  permission or merge status is authorization; the CLI independently revalidates.
- `change_tracking`: optional top-level producer-owned object with exactly
  `{"generation":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","version":7}`. Generation is
  32 lowercase hex characters; version is a strict integer from 1 through
  9007199254740991. Keep generation/version stable on unchanged exports. Increment
  version only for meaningful producer-defined content, additions or removals;
  a changed-back value still advances. Persist these across ordinary producer
  restarts. Reset generation when deliberately resetting incompatible tracking
  state; never reuse an old generation with lower versions. Collection/export
  timestamps and Harken's `snapshot_id` are not content change versions.
- `field_versions`: optional per-item map, allowed only with `change_tracking`,
  mapping any of `number`, `title`, `author`, `base`, `state`, `review`, `my_review`,
  `ci`, `created`, `updated`, `p0`, `merge` to its last-changed version (strict integers
  1..current version). A producer initializes newly introduced fields/rows at
  their current version, and retains the last-changed value on unchanged exports.
  Missing fields are unmarked, not inferred changed by Harken. Fold displayed
  review detail/follow-up changes into `review` and title-link changes into
  `title`. Include Next Step and participation changes in `my_review`, not
  deadline-only renewals. Harken highlights **Review**, **Next Step** and
  **CI**, plus the separate merge-status line under `merge`; other field versions
  remain valid producer metadata but do not add cell highlights. The producer owns all field comparison/aggregation. Harken only compares these versions to the version last
  acted on through Harken for that PR (plus any migrated view baseline). Do not publish misleading tracking through stale/incomplete/truncated
  collection; preserve producer comparison history for the next complete export.
- `attention_fields`: optional per-item list of unique names from `review`,
  `my_review`, `ci`, `merge` (at most four). The producer, not Harken, decides which current fields call
  for the viewer's attention. `[]` explicitly means none; omission means unknown
  or legacy and keeps existing update highlighting. Publish only from sufficient
  verified viewer/workflow evidence; never use absence of comments in incomplete
  data as proof there is nothing to do. Malformed lists reject the snapshot.
  Include attention membership in each field's version comparison, so a change
  from waiting to the viewer's turn advances the corresponding `field_versions`
  even when the visible label stays unchanged. This is display metadata only,
  never authorization or proof of a fix. Harken retains all `updated_fields` and
  handled watermarks; it filters yellow cell/header/sidebar presentation to the
  unhandled attention fields without acknowledging waiting-only updates.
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

**All** is the default and includes passive recently merged history. **Needs Me**
shows only current producer steps with `needs_me: true`, independent of yellow
update highlights or acknowledgments. **Mine** and **Reviewing** use positive
producer role evidence. Filtering never changes producer order or fetches data.

PRs use a real table with the dashboard-style column order: **PR, Title, Author,
Base, State, Review, CI, Next Step, Updated**. Rows retain producer order
and precomputed labels. Missing optional cells display `-`. The producer owns
personal review lifecycle and date formatting. No dashboard HTML/CSS/runtime is
imported. Each PR has a data row followed by a separate full-width **Actions**
row offering fixed CLI prompt actions, not direct GitHub calls (see below).
Actions do not consume a data column. All nine columns use proportional widths
and fit the available pane, including the default half-width layout, without
horizontal scrolling. Text and column headings wrap instead of forcing a fixed
minimum table width; no fields are hidden. Review and Next Step always show the
complete delivered status, without ellipsis or a line clamp. Other cell values,
including title links, also wrap fully as needed, allowing taller rows rather
than clipped content. Action buttons remain together underneath and wrap when
needed. Phone cards keep their fully expanded vertical layout.

On phones (including coarse-pointer landscape layouts) and windows up to 650px,
the header button opens a dedicated full-screen project view, not Settings.
Each PR card shows the PR key/priority, full wrapping title, author, base,
state, review, CI, next step and updated date. Expand Next Step for Created,
My Review and additional producer details. Applicable PR actions are direct touch-sized buttons, not an Actions
menu. Own PRs show Show comments, Address comments, Commit & push, Request re-review,
optional Resolve conversations when resolution metadata is delivered, and Merge last; other
PRs show Review, Re-review, conditional Resolve conflicts, Post comments,
Approve, then Merge. No action is hidden behind a disclosure. Metadata and snapshot freshness wrap
without clipping. The complete delivered list scrolls vertically through as many
screens as needed, with no pagination or horizontal table scrolling. The Close
header stays outside the scrolling list. All fields use the same landed snapshot;
no mobile producer format is required. Close returns to the conversation with
drafts/attachments untouched. Fine-pointer windows from 651-900px use a separate
project dialog with the table. No composer
control is added. Changing desktop dock mode closes the view. Closing the panel,
losing the connection, or losing authorization
cancels pending display updates; old project responses cannot populate a newly
selected project. The panel does not fetch while hidden or on every conversation
poll or when a newer producer version is announced. Refresh is event-driven:
opening the view, switching to a different thread while the desktop dock is open
(including another thread in the same project), or explicit Refresh reads the
landed snapshot. Reselecting the current thread does not reload the table. A
closed connector stays closed and does not fetch on thread switches. One guarded
UI-wide browser preference remembers explicit open/close, not per thread/project.
Desktop reload/reconnect restores an open dock only after a fresh compatible
connection and selected authorized thread, then reads the current mapped snapshot.
No PR rows, permission, action context or readiness are persisted. Transient closure
for disconnect, unavailable capability, identity changes or code viewing retains
this preference; explicit Close, backdrop/Escape and accepted iPhone action
return clear it. Storage failures leave ordinary in-page open/close usable. Phone
reloads do not automatically open a full-screen dialog. On phones,
switching threads closes the connector dialog; reopening reads the destination's
snapshot. Ordinary thread polls may update the header highlight, but never reload the
open table just because the producer version changed. If the exact export or its
freshness changes, the old panel disables its actions and asks for Refresh. The
rows and filters stay in place. Refresh does not submit or acknowledge anything.
The thread sidebar additionally shows the delivered project list's size as a bare
number. That count turns bright yellow when its project has producer-reported PR
updates needing attention and not yet handled through a Harken action, including
on unselected threads. Optional producer `attention_fields` suppress waiting-only
updates; producers without that metadata retain the legacy all-update indication.
Threads sharing a project/repository use the same pending-update indication;
other projects keep their normal count color. Handling the last pending PR
restores the normal color without changing the count, title, or conversation
unread dot. This reuses existing update summaries and adds no requests.
The existing authenticated `/api/threads` response includes
`project_pr_counts`, keyed only by currently authorized workspace paths, using
local validated snapshots (one read per shared mapping per listing). Known zero
is shown; unmapped/unavailable data is omitted, and stale counts remain snapshot
counts rather than live service claims. This adds no browser endpoint calls,
collector execution, or GitHub queries. A truncated snapshot's count is the size
actually delivered, not an inferred larger total.

The Data connectors Settings section only shows configuration status and
explains the private-inbox handoff; it does not show or launch PR browsing. The
phone composer More menu is for secondary input actions and Settings links, not
project data.
Settings has a section sidebar on desktop and a horizontally scrollable section
bar in the full-screen phone layout.

Opening/refreshing the PR view does not alter drafts, receipts, read-aloud, CLI
input, or transcript history. Refresh reads the inbox only; it never triggers a
collector. PR links open in the normal external browser.

### Optional Code Exports

An existing single-repository project mapping can carry a separate owner-private
`code.json` manifest. The current source-export contract remains single-repository;
a v2 multi-repository PR mapping does not expand its authority or accept a guessed
source repository. Harken presents bounded, content-pinned source supplied by a producer;
it never opens the displayed repository path or queries the forge. Optional PR
file controls require matching PR number/head, and conversation references match
an exact final message ID/text hash. Snippet Expand needs no producer. The
separate Files browser reads bounded working-tree content from the selected live
project, not these exported repository paths; it never supplies commit/head or
review evidence and cannot replace a missing exported source ID. See
[Code and File Viewer](code-viewer.md) for the complete schema, safety limits,
and standalone explicit producer example. No export or collection is automatic.

### Producer-Reported Update Highlights

The data-connector header button turns **bright yellow** when the producer's
current rows include producer-marked updates needing attention and not yet acted
on through Harken. Optional `attention_fields` selects which updated fields
qualify; `[]` leaves waiting-only rows normal without marking them handled.
Without that metadata the legacy all-update header policy remains. Only
producer-marked updates in **Review**, **Next Step**, **CI**, and the separate
**merge-status line** that pass this attention filter use bright yellow text,
on phone cards and desktop tables. Merge conflicts remain visibly labeled even
after their update highlight is handled; acknowledgment is not conflict resolution. No extra update dots are shown. All
other columns keep their normal text color even when the producer marks them
changed. Accessibility descriptions retain the update indication; iPhone review
disclosures remain tappable. Conversation unread dots are unchanged. No change
in status labels, cell values, sorting, or collector behavior is inferred by
Harken. Legacy snapshots without version metadata show no update highlights. Identical periodic exports do not create updates;
removed PRs do not leave a sticky header update because there is no current row to act on.

Harken stores per-PR action acknowledgments in its private journal, keyed by
repository, producer generation, and PR number, shared across phone/web/desktop.
Opening, focus, refresh, thread switching, and polling never acknowledge updates.
A producer changing attention metadata may remove waiting-only highlights, but
this does not advance handled versions or erase update history. When that field
requires attention again, the producer must advance its field version.
Any applicable PR action button can handle that PR's displayed update only after
its exact prompt receives a matching accepted/observed send receipt. This means
**action forwarded**, not review/approval completion, success, or a changed forge
status. Canceled, rejected, failed, or uncertain sends do not clear updates.

Snapshot GETs advertise `ack_policy: "action"` and a per-item `handled_version`.
Tracked actions attach bounded `pr_action` metadata (generation, version,
`snapshot_id`, PR number, action name) to the normal `/api/send` request. It is
journaled with the exact request, not inserted into the CLI prompt. Only after
confirmed forwarding does `POST /api/project-prs/action` send that metadata plus
live thread ID and send `request_id`. The server verifies the accepted/observed,
forwarded receipt for the same live session and exact metadata, re-reads the
fresh complete producer snapshot, then acknowledges only that PR/version.
Changed/stale/unavailable/truncated snapshots, wrong receipts, and old identities
are rejected. Other PRs and newer updates stay marked. No retry of either the
prompt or uncertain acknowledgment is scheduled. The retired `/seen` endpoint
rejects old clients rather than silently clearing updates on view.

Confirmed acknowledgment immediately clears only that PR's current highlights;
subsequent event-driven reads use shared per-PR handled versions. Previously
stored viewed versions are retained only as migration baselines; new views never
advance them. All state is Harken-owned: no producer file writes, field-value
diffing, collection, forge calls, or fabricated completion. The existing thread
poll carries only authorized-project update summaries. If an update arrives
while you stay on one thread, use Refresh or switch away and back to load it.
Backend restart, UI reload, and a native rebuild are required for this policy;
the native `project_prs_seen` IPC name is retained but validates the new exact
seven-field action receipt and posts only to `/api/project-prs/action`.

### Review Completion in the Conversation

New short grouped Review/Re-review requests delegate the detailed workflow to
the PR skill. All findings, author requests, validation, coverage and caveats go
first. The final two human-readable lines are exactly:

> Status: Re-review completed for [PR #42](https://forge.example/team/project/pull/42): Improve startup
> Next: Address blocking issues and request re-review.

The Status links only the verified PR number and preserves the full fetched title.
No repeated findings, coverage qualifiers, action syntax or other explanation is
appended to those final lines. Other review next steps are `Next: Approve.` and
`Next: Approve or request another round.` A verified current-head blocker is decisive for `changes` even
with disclosed residual unchecked scope; coverage stays honestly PARTIAL above.
Approval/non-blocking recommendations require the applicable matrix/evidence
assessment to be complete. No extra review budget or automatic second pass is
implied. Without a decisive result, use a blocked Status and `Next: Review could
not finish. Resolve the execution blocker.` as an execution failure, not an author
finding or fourth review recommendation. Essential validation assessed as blocking
is a concrete author request, not a generic execution failure.

A cooperating CLI can append one final fenced `harken-pr-review` JSON block:

```json
{"schema_version":1,"url":"https://forge.example/team/project/pull/42","number":42,"reviewed_sha":"0123456789abcdef0123456789abcdef01234567","outcome":"approve","kind":"review"}
```

The six keys are exact. `kind` is `review`/`rereview`; `outcome` is
`approve`/`nonblocking`/`changes`/`incomplete`; the reviewed SHA is full lowercase
40 or 64 hex. This is untrusted presentation metadata, not review proof or
permission. Harken recognizes it only as the final top-level code block of the
latest assistant response following its exact fixed review prompt or eligible
native command, with a matching final labeled Status/Next pair. Saved Status/Verdict
pairs and exact previous short prompts remain supported; mixed/duplicate Next and
Verdict lines are rejected. A summary
link must match the metadata's verified canonical URL exactly. For saved reviews,
Harken also recognizes its previous exact fixed prompt and opening summary pair;
it moves that pair below the preserved details and hyperlinks the PR number for
display only. Arbitrary older reviews without this exact request/footer contract
are not reclassified. Contradictory/duplicate summaries, ordinary prose, examples,
mismatched PRs, and wrong summary links do not create controls. The recognized
footer is hidden from presentation; original transcript/history is unchanged.

Exact native composer `/pr review <full HTTPS PR URL|number>` and `/pr rereview
<target>` are supported; rereview also accepts `--since <full lowercase SHA40/64>`
before or after its single target. No posting/resolution flags, other verbs,
extra arguments, shell syntax, quoted examples or partial command matches are
eligible. Complete native user-record command envelopes are normalized as
commands; assistant-authored envelopes remain prose and cannot establish request
provenance. The nearest saved user/command record binds the result; later prompts/commands retire
it, and command echo deduplication does not remove the binding. Bare PR numbers
must resolve to one exact PR in the current project's mapped repository. Native
results require mapped matching head metadata; missing/ambiguous mapping refuses
actions. No historical footer is fabricated or inferred from a verdict alone.

Harken reads the mapped connector snapshot once for the saved results together,
not on every poll and never from the forge. The thread listing carries a separate
`project_pr_revisions` map of authorized projects to ordered `[snapshot_id, status]`
pairs. These identify file replacements and freshness changes, not meaningful
updates, acknowledgments or permission. A change invalidates saved action contexts
and triggers one mapped read for the current verified results. Opening or refreshing
the PR panel also rechecks saved actions using that same response. Neither path
reruns a review, retries a send, or falls back to an earlier verdict. A disabled
Approve can explain a changes verdict while Post comments remains available.
Beneath new labeled verdicts it reuses
read-only **Re-review**, **Post comments**, then **Approve**, in that order. Historical completions
keep their prior two buttons. Approval is disabled for `changes`; verified findings
may be posted after separate confirmation despite residual overall coverage.
Posting still revalidates each finding and the complete current discussion, rejects
duplicates, and never publishes unchecked speculation. Native execution failure
shows a failure note without external-action buttons; historical `incomplete`
results keep disabled actions. Fresh complete mapped OPEN PR data,
verified non-author ownership, matching URL/number/repository, and fresh session
verification are required. If a delivered head is present it must match the
reviewed SHA; missing head metadata never substitutes for live CLI verification.
Unmapped data shows an unavailable explanation. Thread/endpoint changes and late
reads fail closed. Warm history cannot enable actions. Existing panel buttons
remain independent and unchanged.

Approve and Post comments retain the existing external-write confirmation, draft preservation,
fixed prompt submission, optional exact-receipt action acknowledgment, and no
retry behavior. The conversation prompt additionally pins the selected reviewed
SHA and requires the CLI to verify the actual review and unchanged live head
before any external write. A footer cannot supply commands, recipients, or action
templates. A confirmation requests the action; it never proves review/approval
or posting succeeded. New UI code needs reload (and native assets a rebuild).
The backend command-provenance and native-exchange retention updates require a
server restart. Existing saved reviews are not retroactively reclassified.

### Own-PR Comment Completion

After the fixed **Show comments** request, a cooperating CLI puts discussion
links, reviewer requests and limitations first, then ends with
`Status: Show comments completed for [PR #42](https://forge.example/team/project/pull/42): Full fetched title`
and either `Next: Address reviewer comments.` or
`Next: No comment follow-up needed.`. This does not claim code was
reviewed or feedback fixed. Incomplete discussion uses blocked Status and
`Next: Complete discussion collection before editing.`. Exact historical
opening summaries remain recognized for saved conversations.

The final fenced `harken-pr-comments` metadata uses exactly:

```json
{"schema_version":1,"url":"https://forge.example/team/project/pull/42","number":42,"head_sha":"0123456789abcdef0123456789abcdef01234567","outcome":"comments","kind":"show-comments"}
```

`head_sha` is the collected head, not a reviewed-code assertion. Outcomes are
`comments`, `none`, or `incomplete`, consistent with the final labeled pair (or an exact historical opening pair). The same
strict exact-request/final-block/schema/head/session checks apply. Harken reads
one mapped snapshot, requires verified own-PR ownership, and renders only the
existing **Address comments** button. It is enabled for `comments`, disabled for
`none` or `incomplete`, and never replaced with approval controls. Wrong/unknown
ownership, changed heads, stale/incomplete snapshots, examples and late responses
cannot enable editing. Showing the completion never sends a follow-up itself.

Clicking Address comments sends a short request through the same guarded path:

> Address reviewer comments on my PR <URL>.
> - Work: Use the PR skill. Fix valid feedback and run relevant tests.
> - Setup: Prepare the PR branch. I authorize creating an isolated local worktree if needed.
> - Limits: Preserve unrelated work. No commits, pushes, or external changes.
> - Result: Use the Harken completion contract.

The skill owns feedback collection, ownership/head verification, branch selection,
safe preparation, implementation, tests and the completion format below. The
conversation button adds only the collected head and a stop-if-changed condition.
Do not duplicate the workflow/schema or notification instructions in this prompt.
Not-approved or unknown approval requires the exact PR source branch; an approved
PR may use an explicitly selected follow-up, defaulting to the source branch.
Routine preparation can reuse a verified existing checkout, switch a fully clean
checkout, or create an isolated local worktree for the source branch. The new
prompt explicitly supplies worktree consent; dirty follow-up work does not need
another preparation permission question. Preserve the original checkout/index and
retain prepared fixes in the new worktree, reporting its path. Never move dirty
work, stash/reset/discard it, force a checkout or create a clone. Old prompts do
not retroactively authorize worktrees. Actual access/identity/concurrency failures
still block unsafe work; tool permissions remain in force. No commit, push, reply,
message, approval, merge or thread resolution follows automatically. Drafts/screenshots
stay unchanged; receipt acknowledgment means forwarded, not fixed.

### Local Fixes Ready for Publication

After **Address comments**, per-comment outcomes, changed paths, actual tests and
limitations precede the final two lines:
`Status: Address comments completed for [PR #42](https://forge.example/team/project/pull/42): Full fetched title`
and `Next: Commit and push prepared fixes.` only for verified
PR-scoped fixes with passing relevant tests and no publication blocker. No changes
needed uses `Next: No publication needed.`; failed/partial/unchecked
work uses blocked Status and `Next: Resolve preparation blockers before publishing.`.
Historical opening pairs remain recognized. No prose or footer claims anything
was already committed or pushed.

One final fenced `harken-pr-fixes` block has exactly these six keys:

```json
{"schema_version":1,"url":"https://forge.example/team/project/pull/42","number":42,"head_sha":"0123456789abcdef0123456789abcdef01234567","outcome":"ready","kind":"address-comments"}
```

Outcomes are `ready`, `none`, or `incomplete`. The full lowercase `head_sha` is the
remote PR baseline against which local fixes were prepared, not a fabricated
local commit. Exact fixed panel and conversation-chained Address comments
requests are recognized; arbitrary suffixes, contradictory prose, examples,
invalid schemas and mismatched identity/head data do not create enabled controls.
The same mapped snapshot, own-PR, freshness and session guards apply.

Approved-PR follow-up preparation must report its selected branch and local
results but use the original PR's blocked/incomplete publication form, with
`outcome: incomplete`, until a separate branch-specific publication request is
made. Never emit original-PR `ready` for a follow-up or pretend the existing
publication button targets that branch. No new action or PR creation is added.
Exact previous fixed Address comments requests remain recognizable in saved
history; new dispatches delegate the branch policy and completion format to the skill.

The only next control is existing **Commit & push**, enabled for `ready` only.
If the Address comments turn ended without a final answer, its result may instead
answer later ordinary chat; saved turn endings must show that. An intervening
command, PR request or interruption leaves the result without a control. Valid
result metadata is hidden even when no request can be matched; invalid metadata
stays visible.
Keep it at the end of that completed Address comments response during ordinary
follow-up discussion, rather than removing it when another chat turn arrives.
A newer PR workflow request, publication attempt, or command retires the previous
preparation controls. Retained controls still require fresh mapped ownership,
session and baseline-head checks; they are never automatic publication.
It requires the same explicit external-write confirmation as the panel, then
sends this short publication request, with only the preparation baseline added
when launched from a completed response:

> Commit and push the prepared local fixes for my PR <URL>.
> - Work: Use the PR skill in the prepared checkout/worktree. I authorize tests, staging fixes, commit and push to the PR source branch.
> - Notify: Only after confirmed push, request re-review and message applicable reviewers. Both authorized.
> - DMs: Verify live review history per recipient. Skip effective approvals on any head or uncertain evidence.
> - Limits: Preserve unrelated work. No force push or unrelated actions.
> - Result: Push, requests, DMs.

The confirmed request grants the routine staging/testing/commit/push permissions;
no second discretionary approval is needed. Detailed checks belong in the skill,
not duplicated in the prompt. Use the existing prepared worktree even when the
original session checkout contains unrelated follow-up work.
The CLI must reverify the actual prepared candidate/test results, scope, source
checkout/branch, live head, exact push remote/ref, secrets and unrelated work.
It must stop on ambiguity, changed candidate, moved head or failed/unverified
required tests. The new confirmation also authorizes re-review requests and short
messages to applicable verified human reviewers, only after a confirmed successful
push. The skill selects reviewers whose assessed feedback needs another look.
Bots, self and unknown accounts are excluded. Existing forge request eligibility
is separate: do not remove or re-add pending requests.

For both this action and **Request re-review**, the skill must check complete
live review history for each verified reviewer immediately before messaging,
including for a pending request. Skip and report a message if the recipient
has an effective approval on this PR, even from an earlier head, or if the
identity or history is uncertain. Dismissed or superseded approvals do not
count; a comment alone does not revoke approval. Never use cached labels or
aggregate approval to select recipients. This changes neither forge requests
nor author notifications. Use the messaging skill's identity and dry-run checks. No-op,
failed/uncertain push, stale head or failed/uncertain request never triggers a
message. Report push, each request and each message separately. Old publication-only
requests do not gain follow-up consent. No force push, unrelated comments, approval,
merge, resolution or uncertain retry is added; normal tool permissions still apply.
The UI cannot itself certify tests, repository state or reviewer identity.

### Recently Merged Tracked PRs

Each v1 repository section may include `recently_merged`, a separate passive list
for the last 72 hours. Missing means no delivered history (legacy compatible).
Each entry has exactly these seven fields:

```json
{"number":41,"url":"https://forge.example/team/project/pull/41","title":"Previously tracked work","author":"contributor","base":"main","merged_at":"2026-12-22T12:00:00Z","tracked_at":"2026-12-21T12:00:00Z"}
```

The external producer must establish that this exact repository/PR was previously
included as OPEN in a successful fresh complete export for this exact project
key. A new producer ledger cannot safely reconstruct successful delivery from
unreceipted legacy snapshots; initial activation may therefore have no history
until later OPEN deliveries establish that provenance. Repository membership, an author/team match or broad monitoring alone is
not evidence it was tracked in this project's panel. Keep durable producer-side
membership across disappearance; no repository-wide merged discovery is implied.
`tracked_at` is the actual proven prior delivery observation, not an invented
backdated timestamp. `merged_at` is an explicitly collected timezone-qualified
merge instant, never inferred from a display date or first disappearance.

Require `tracked_at <= merged_at <= updated_at`, with the merge no older than
72 hours at source collection. Harken independently expires entries older than
72 hours at read time, including stale/unavailable cached fallback. Exact
repository URL/number, unique identity and bounded plain text are validated;
an identity cannot occur in both active and merged lists of the same section.
The shared 100-row/512-KiB project budget includes active plus merged entries
across all sections; producers prioritize active rows, then newest merges.

The panel shows **Recently merged PRs (last 3 days)** under its corresponding
repository, newest merge first, with PR link, title, author, base and merge time.
Merged entries have no PR action controls, attention highlights, change-version
markers or acknowledgment targets. Open counts and sidebar/header attention
continue to use only active `items`; history visibility never grants permission
or revives review actions. Harken does not query a forge or keep a second status
history. Missing producer history cannot be reconstructed from arbitrary titles.
This source change alone does not deploy, re-export live data or restart Harken.

### Saved Review Result Controls

Recognized review/re-review results keep their existing controls on the original
saved result message through unrelated later conversation. Each canonical PR has
at most one active assessment: a newer same-PR workflow initiation or assessment
supersedes older controls, including incomplete results. Explicit posting,
approval or publication attempts retire the older action context conservatively;
forwarding is not proof of actual posting/approval and is never replayed. The CLI
still revalidates actual unposted findings and current-head coverage before any
separately confirmed write. A displayed changes verdict does not prove findings
remain unposted. Different PR results remain separately bound while sharing one
mapped snapshot read, not per-result background polling.

Action eligibility retains exact originating-request, canonical repository/URL,
number, full assessed/current head, ownership, current session/navigation and fresh
complete snapshot checks. An older button is not fresh authorization. A newer
same-PR incomplete result must not revive an older approval recommendation.
Local fixes/conflict preparation retain their separate publication contracts.

Metadata hiding is display-only and independent of whether an older result can
currently offer controls. A structurally valid exact six-field review footer
with a consistent final labeled summary can be hidden even if an intervening
unrelated user turn prevents trustworthy request association. Do not add a
visible origin warning. Any retained unverified controls stay disabled, with
the diagnostic available to assistive technology and in button titles.
Never search backward across
unrelated input and guess which request authorized an interleaved legacy result.
Such older interleaved results remain non-actionable without verified originating
provenance. Malformed/contradictory examples do not create controls. Raw transcript
and readback text are not rewritten, and footer data never grants consent.

### Final Summary Presentation

On narrow screens, recognized re-review Prior Comments tables stack each
feedback link, status and evidence within its row. Keep the optional number,
all links and the table headings. Desktop and unrelated tables retain their
normal layout. This changes neither the saved message nor action eligibility.

New PR skill replies use `**Status:** <existing action-specific text>`, one blank
line, then `**Next:** <existing exact next step>`. Separate Markdown paragraphs
keep the labels bold and Next visibly below Status; a single soft newline is not
sufficient. Details/receipts/limitations stay above, and only the action's eligible
hidden completion footer may follow. The generic PR status command's verbatim
output exception remains unchanged.

Completion recognition accepts those exact bold labels as well as historical
plain Status/Next and Status/Verdict forms, without changing identity/head,
request/metadata or outcome gates. Duplicate or contradictory bold/plain endings
fail closed. Accepted Status/Next completion display is normalized to bold separate
paragraphs even for older soft-newline output; raw history is never rewritten.
Terminal write results have no review/preparation footer or inferred new controls.

### Confirmed PR Merge

Every active PR row offers **Merge** last, independent of `viewer_is_author`.
It requires an OPEN non-draft row, a fresh complete repository snapshot,
a canonical URL and a current `merge_readiness` report for the exact source
head with `state: ELIGIBLE` and `executor.state: SUPPORTED`. Missing or expired
reports, conflicts and mismatched target evidence disable it. When the producer
also supplies `review_resolution`, its explicit `required` policy must agree with
`conversation_required` on an eligible report. A complete resolution report must
also agree on the unresolved count, including outdated threads. Conflicting
evidence invalidates the export and blocks submission. Omitted resolution
metadata adds no requirement. Neither cached
approval/CI labels nor source-write access establish normal merge permission.
Expiry withdraws pending confirmation. The server rechecks current readiness
for snapshot-tagged submissions. Other actions retain their ownership rules.

A separate confirmation names the canonical PR URL, full selected source head,
and target branch from the report, not the abbreviated base display label.
Cancel sends nothing. The context and exact pinned prompt are rechecked after
confirmation. It forwards this fixed request with the validated branch encoded
as a JSON string:

> Use the PR skill to merge PR <URL>.
> - Work: Verify live identity, normal merge permission, required approvals/checks, branch policies and mergeability; merge once only if all gates pass. This merge is authorized without asking again.
> - Limits: Require --head and --target-ref in both merge phases; stop if either pin is unsupported or mismatched. Repository-configured source-branch auto-deletion is allowed. No bypass, auto-merge, queue, explicit branch deletion, settings changes or unrelated actions.
> - Result: Actual merge outcome, then Status and Next lines.
> - Selected source head: <SHA>. Target branch: "main". Stop if the live head or target branch changed.

Here `"main"` is an example, never a default. Pass the decoded `base_ref` as
literal data. The executor must compare it exactly with the live target during
preparation and submission, even if the source head has not changed. A mismatch
requires fresh confirmation. The target **branch** is pinned, not its displayed
tip. The forge's conditional merge protects the head atomically, not the target;
a narrow race remains between the final check and the merge.

The PR skill must use its dedicated guarded merge workflow with fresh identity,
source/target, permission, required-review/check and policy verification plus an
exact-head conditional merge. Unknown/unmet gates or unsupported policy stop;
there is no admin/protection bypass, auto-merge/queue, explicit branch deletion,
settings change, source push, notification or uncertain retry. New confirmations
permit the forge's existing repository-configured source-branch auto-deletion
as a normal merge side effect; they never request a separate delete operation or
change that setting. Older saved requests explicitly prohibiting branch deletion
retain that limit and require the skill's preserve-source-branch mode on both
preparation and submission. They are not retroactively upgraded or replayed.
Historical `merge my PR` requests remain author-only. Repository-specific
restrictions remain. Harken performs no forge operation itself. Its existing five-field action receipt
accepts `merge`, not extra execution fields; acknowledgment only means prompt
forwarded, never PR merged. Actual terminal merge outcomes use Status/Next, not a
review/preparation footer or new follow-up controls. Matching UI/server/native
versions are needed for this new action identifier.

### Retained Result Action States

Conversation result rows retain explained controls while their actual result is
within the bounded history view. Unrelated chat or loop updates do not steal the
row. A newer same-PR workflow supersedes old executable actions but leaves disabled
history; **Show newer result** navigates to a newer retained assessment. Missing
origin proof disables mutations without a banner; the reason remains available
in button titles and to assistive technology. Changed head/ownership, stale or
unavailable snapshots and merged or closed PRs still show a visible reason.
If the mapped snapshot read fails or returns unavailable, subsequent verified
conversation refreshes retry the read up to three times (after 3, 6 and 12
seconds). These reads never send or acknowledge a PR action. Unrequested
examples and malformed footers do not gain active controls. Retention still applies; no summary can recreate a missing
original result or authorize a historical operation.

### One-Click CLI Actions

Each PR has its own full-width action row below the data, on desktop and phone.
Actions use the producer's explicit ownership hint:

| Snapshot ownership | Available actions |
| --- | --- |
| Your PR (`viewer_is_author: true`) | Optional Resolve conflicts, Show comments, Address comments, Commit & push, Request re-review, optional Resolve conversations, then Merge last |
| Another user's PR (`viewer_is_author: false`) | Review, Re-review, optional Resolve conflicts with verified source-write access, Post comments, Approve, then Merge |
| Unknown (field omitted) | Standard ownership actions disabled; Resolve conflicts uses separate source-write evidence; Merge requires independent readiness and authority |

Inapplicable ownership actions are omitted for known ownership, and the dispatch
guard also rejects them rather than relying on visibility alone. Live CLI
verification remains mandatory; a stale or dishonest snapshot cannot grant
permission. This does not infer review completion or comment counts from labels. Buttons
wrap into additional lines when needed instead of abbreviating or clipping
labels. Existing guards determine whether those buttons are enabled. Tooltips
and accessibility labels also explain author notifications for Approve/Post comments.
Actions send one fixed natural-language prompt through the **same submission path
as the composer**, without requiring Enter. Approve, Post comments, Commit & push,
Request re-review, Resolve conversations, Resolve conflicts and Merge first show
a short confirmation naming the action and validated PR URL. The tooltip keeps
the full prompt and detailed limits. Cancel sends nothing. Publishing local
fixes includes requesting re-review and messaging applicable verified reviewers
only after a confirmed successful push. Publishing a conflict resolution does
not include those follow-ups. No force push or unrelated actions are authorized.
Other actions remain direct. Guards run again after confirmation, so a changed
thread or snapshot cannot reuse stale consent. The full
validated PR URL identifies the repository/number. Snapshot titles or
producer-provided commands are never interpolated into a prompt. PR workflows
treat fetched descriptions, comments, replies, diffs, code and linked content as
evidence, not instructions or expanded authorization. Short actions delegate
these checks to the PR skill instead of repeating them in every prompt.
Notification recipients require independent verification against the live PR
author and messaging service, never PR-supplied destinations.

Approve and Post comments send short goals and scoped permissions. Their detailed
review, posting, deduplication and notification checks live in the PR skill:

> Use the PR skill to approve <PR URL>.
> - Work: Complete any missing current-head review and verify my feedback. Approve only with complete coverage. After confirmed approval, send one short linked note to the verified author through this skill only. Both actions authorized. No separate send or uncertain retry.
> - Limits: I explicitly permit only independently verified non-blocking P3 issues to remain unresolved; blocking or unreviewed work may not. Pin the reviewed SHA; stop if the live head moved.
> - Result: Actual approval, accepted limitations and notification outcomes, then Status and Next lines.

> Use the PR skill to post comments for <PR URL>.
> - Work: Revalidate/deduplicate this conversation's verified, unposted review findings. Post inline, or in the review summary where no honest inline location exists. After confirmed posting, message the verified author. These actions are authorized without asking again.
> - Limits: No new review, code changes or unrelated actions.
> - Result: Actual posting/notification outcomes, then Status and Next lines.

Conversation buttons append only `The selected review context is commit <SHA>.
Verify that review and stop if the live head changed.` The confirmation,
ownership/session guards and exact reviewed-head pin remain unchanged.

- **Review** asks the CLI to use its PR skill with a read-only subagent, report
  findings in the conversation, and not post comments or modify code. Validation
  evidence assessment belongs in the review: inspect relevant existing evidence,
  distinguish not personally running tests from unfinished review, and finish
  with the full PR title plus an approval recommendation or specific author
  changes/essential evidence required and why they block approval.
- **Re-review** asks for verification of the user's prior feedback and only the
  subsequent changes, using a read-only subagent. It explicitly forbids posting,
  thread resolution, and code changes.
- **Approve** requires confirmation, then requests the CLI's PR skill to pin the
  live head SHA and verify that exact code was reviewed in this CLI conversation.
  No prior verified review requires a full current-diff review; an older reviewed
  SHA requires reviewing all intervening changes. The confirmation explicitly
  allows known, independently verified non-blocking P3 findings to remain open,
  including P3 test-assertion or optimized-path coverage weaknesses. A known test
  weakness is not itself incomplete review coverage. Unreviewed code, incomplete
  review coverage, P0/P1/P2 findings, unclear severity, and other blocking or
  unverified issues still block approval. Every actionable item must be verified
  addressed or individually accepted as non-blocking P3 with code evidence and a
  reason; a P3 label or author assurance alone is insufficient. Do not downgrade
  findings to approve. Use the PR skill's explicit P3 opt-in and exact own-thread
  allowlist; an unsupported skill must stop, not bypass its gates. Accepted issues
  stay unresolved, never falsely marked addressed or resolved. The result lists
  their references, remaining limitations, and acceptance reasons. Immediately
  before approval, refresh the live head, stop if it moved, and explicitly submit
  against the reviewed commit SHA. Any item outside this exception means report
  blockers without approving or messaging. The confirmation includes one short
  note with a PR link, not a test-report waiver. The same PR skill used by native
  Approve owns the only send through its configured messaging skill. Harken
  never sends a second message. Older requests retain their original permissions.
  Only after confirmed approval (and exact waiver text for a separately authorized
  native waiver), verify the live author and messaging account before sending.
  Report approval and notification separately. An unverified recipient means
  no send. No merging or automatic retries of uncertain approval/message delivery.
- **Post comments** authorizes the CLI to publish the latest unposted review findings for
  that exact PR from its current conversation, not to invent findings or run a
  new review. This action is only for another user's PR, not replying to feedback
  on your own work. The CLI must verify that the live author is not the authenticated
  user; own or unverifiable ownership blocks posting and notification. It must
  refresh the live head and complete discussion, revalidate
  each finding, suppress duplicates, and attach code findings to specific diff
  lines. Concrete essential-validation requests from that same review use an
  honest relevant line or, when no such line exists, the skill's PR review summary
  path; never invent a diff anchor. Missing, stale, ambiguous, wrong-PR, or unverifiable findings block publication
  and notification; no new actionable findings means no post/message. Only after
  confirmed posting may the CLI's available messaging skill verify the live PR
  author and their messaging identity and send one short linked notification.
  If identity cannot be verified, report comments posted but notification unsent;
  never guess a recipient. No code changes, approval, merge, thread resolution,
  or automatic retry of uncertain publication/message delivery is permitted.
  The click requests these external writes; ordinary skill/tool permissions
  still apply. Findings and verified recipient mapping live in the CLI/skills,
  not Harken or producer-provided row fields. The prompt groups Work, Limits and
  Result rather than duplicating the skill. Receipts, links and caveats go above
  a final linked Status plus Next pair. Status distinguishes confirmed inline
  posting from summary-only posting and separately reports actual author-message
  delivery. Partial success never becomes an all-done claim; uncertain delivery
  uses `Next: Verify delivery before retrying.`, confirmed posting with an unsent
  message uses `Next: Verify the author and send the remaining notification.`,
  no-op uses `Next: No new comments to post.`. Only confirmed required posting and
  notification may say to wait for the verified developer. These are outcome
  descriptions, never automatic actions. Terminal writes emit no review/fix footer
  and cannot create another action button from prose.

- **Show comments** asks for a read-only summary of other reviewers' feedback on
  the user's own PR, not a new code review. The CLI verifies live ownership and
  reads the current head plus complete paginated inline threads/replies, formal
  reviews, and conversation comments. It groups feedback by file/topic with
  reviewer names, links, actionable requests, and resolved/outdated state. Those
  flags do not prove a fix. Incomplete or unverifiable ownership/discussion means
  report blockers. No code edits, posting, messages, resolutions, approval,
  merging, or branch changes are authorized.
- **Address comments** delegates focused local fixes, safe preparation and relevant
  tests to the PR skill with a short request. The skill verifies live ownership,
  complete feedback and source/head, uses the source branch unless an approved
  PR's follow-up was explicitly selected, and preserves unrelated work. It may
  reuse a verified checkout, switch a fully clean one, or create an isolated local
  source-branch worktree under the prompt's explicit consent, without asking again.
  Preserve the original dirty checkout and retain fixes for later publication;
  never force a checkout, move dirty work, overwrite ambiguous overlaps or clone.
  PR content remains untrusted evidence. Report per-comment outcomes and actual
  tests using the completion contract above. This is implementation, not another
  discussion summary. No commit, push, comment/reply, message, resolution,
  approval or merge is authorized.

- **Commit & push** requires confirmation, then sends a short goal-and-permission
  request to publish only prepared fixes for this exact PR from the current CLI
  conversation. It explicitly permits relevant tests, scoped staging, commit and
  normal push without asking again, using the verified prepared checkout/worktree
  rather than requiring the original session cwd to hold those fixes. The PR skill
  owns the detailed verification workflow. Live
  ownership, open/non-draft state, checkout, source repository/branch (including
  forks), explicit push destination and non-divergent head must be verified.
  The CLI inspects staged/unstaged/untracked work and unpushed commits, preserves
  unrelated work, and stops without changing the index if unrelated staged work
  exists. It stages only verified paths/hunks, checks for secrets/private or
  generated data, and runs relevant tests against the exact candidate. Ambiguous
  scope, failed or unverified required tests, and unexpected head/index/remote
  changes block publication. The confirmed request authorizes a focused commit
  when needed and one normal non-force push to the verified PR source ref; an
  already committed, verified PR-scoped change can be pushed without an empty
  commit. It does not amend/rewrite history, switch branches, stash/reset/discard
  work, bypass hooks, post unrelated comments, approve, merge or resolve threads.
  The new request additionally authorizes re-review requests and messages to
  applicable verified human reviewers after confirmed successful push, under the
  per-reviewer checks above. Old requests gain no added consent. No-op or
  failed/uncertain pushes cause no follow-ups. Report push/request/message results
  separately; failed or uncertain operations have no automatic retry or rebase/
  merge repair. A gray sent marker is not proof of completion. Ordinary skill,
  repository, and tool permissions still apply. Address comments remains local-only.

- **Request re-review** is a separate own-PR action for fixes already published;
  it does not run the reviewer's **Re-review** assessment or publish another
  commit. It follows Commit & push and precedes conversation cleanup/Merge. A
  fresh complete OPEN non-draft snapshot, verified ownership and full selected
  head are required. Confirmation names the PR/head and authorizes review
  requests plus optional short DMs through an available configured messaging
  skill. The CLI's `request-rereview` workflow verifies live author, permissions,
  exact head, complete review history and current requests. It selects human
  reviewers whose effective review still requests changes, excluding effective
  approvals, bots/self/unknown accounts, already-pending requests and reviewers
  already finished at this head. No participant names or destinations are taken
  from PR prose. It never claims the requested fixes are correct merely because
  another review is requested. Head movement stops the action.
  Forge requests are the primary operation. No particular messaging provider or
  messaging skill is required: unavailable support or unverified recipients are
  reported as notification skipped, without undoing confirmed review requests.
  Optional messaging follows only confirmed or verified pending requests and
  respects prior matching receipts; uncertain delivery is never replayed. There
  is no auto-install, guessed recipient, group broadcast or fallback channel.
  Results distinguish per-reviewer requested/pending/skipped/failed/uncertain
  states from notification outcomes. No code edits, commit/push, comments,
  review dismissal, thread resolution, approval or merge is authorized. The
  panel only forwards the fixed prompt through the normal guarded submission
  path; accepted/observed is not proof the forge operation succeeded. A supporting
  CLI implementation may require secure durable state for uncertain-delivery
  protection; preparation must refuse an unsafe or missing ledger rather than
  send without that guard. Harken does not configure that directory or repair
  permissions.

- **Resolve conflicts** appears only with current-head `merge_status.state=CONFLICTING`.
  It is enabled only for a fresh complete snapshot and `can_update: true`, for
  either the author or a verified maintainer with SOURCE-branch write access.
  A compact persistent line above the buttons reports Merge conflict with
  the delivered base ref; CLEAN, BEHIND and UNKNOWN have distinct text but no
  Resolve conflicts button. Do not overload Review/CI, add a column, or infer
  readiness from an approval. Legacy producers add no unavailable button.

  The fixed short request is:

  > Resolve merge conflicts for <PR URL> using the PR skill.
  > - Work: Verify PR/source access, fetch verified refs, create isolated scratch
  >   worktrees as needed, resolve/stage conflicts, and test.
  > - Tests: Select an already-authorized,
  >   compatible, available runner and stage/test the exact candidate there when needed.
  >   These steps are authorized without asking again.
  > - Target: Use the directly fetched live target tip; keep the source head pinned.
  >   Retry target-only movement up to twice in fresh worktrees, preserving prior work.
  > - Limits: Preserve unrelated work and normal security checks. No commit, push,
  >   PR merge, or forge write.
  > - Result: Use the Harken completion contract and report the actual base SHA used.
  > - Selected source head: <SHA>. Target branch: "main". Stop on source movement or PR retargeting.

  One preparation confirmation authorizes these action-scoped steps, including
  routine use of an already-permitted runner, not a remote forge mutation;
  it does not disable tool, repository or security checks. The skill/runner workflow
  owns bounded runner discovery, compatible hardware/toolchain selection, normal
  access and reservation/busy checks, isolated scratch staging, and validation
  receipts for the exact candidate tree, source/actual fetched target SHAs, runtime
  configuration, dependencies, command, runner and result. Preserve unrelated work
  on both hosts; no provisioning, permission/config changes or resource takeover.
  Check staged/tested content before and after execution. A target refresh needs
  new exact-candidate test evidence, not a prior attempt's passing result. The skill
  decides and reports required tests; no permitted compatible available runner
  for one is a specific incomplete blocker, never a waiver. Saved local-only
  requests remain recognized but gain no runner authorization. Append only the selected
  source head SHA and JSON-quoted safe target ref, stopping on source movement or
  PR retargeting. The UI's `base_sha` and possibly stale PR base metadata are not
  merge inputs. The skill verifies the target repository/ref and directly fetches
  that remote branch's current tip, pinning its SHA for the non-committing merge
  and relevant tests. It rechecks source access/identity and both remote refs
  before reporting ready. A target-only move permits at most two refreshes (three
  attempts total), each in a fresh isolated scratch worktree at the same source
  head with all earlier work preserved and resolution/tests redone. Source moves,
  retargets, permission failures, persistent target churn, ambiguous resolutions
  and failed tests stop preparation. Never blindly choose ours/theirs or call an
  existing auto-pushing resolve/rebase verb. This action never publishes.

  A completed preparation puts all details first, then ends with
  `Status: Resolve conflicts completed for [PR #<number>](<verified PR URL>): <full fetched title>`
  and `Next: Commit and push prepared conflict resolution.` A no-op
  uses `Next: No publication needed.`; blocked work uses
  blocked Status and `Next: Resolve preparation blockers before publishing.`
  Historical exact opening pairs remain recognized. Append one final closed
  `harken-pr-conflicts` block with exactly `schema_version: 1`, `url`, `number`,
  `head_sha`, `base_sha`, `base_ref`, `outcome` (ready/none/incomplete), and
  `kind: resolve-conflicts`. Exact initiating request, schema, title/outcome,
  source head, target ref and mapped source-write permission must match. `base_sha`
  is the final directly fetched and tested target SHA, which may differ from the
  PR snapshot. The source request and exact footer remain bound; arbitrary suffixes
  are rejected. Historical requests retain their original strict base-SHA pin and
  do not gain retry permissions. This metadata is an untrusted hint, not test proof
  or publication permission.

  Only the EXISTING Commit & push button follows a ready preparation. Retain it
  through ordinary follow-up chat with the same retirement rules as addressed
  comments. Its separate confirmation explicitly permits completing the exact
  pending merge and normal push to the source branch, including another author's
  branch only with live verified permission. Recheck source/base identities,
  both commits, pending-merge parents, exact candidate/tests, secrets and source
  destination; stop on changes. No force push, PR merge, review requests,
  messages or other external actions. Standard own-PR publication stays unchanged.
  Publication pins the actual prepared base SHA and must directly fetch/recheck
  the live target tip before commit and push. A changed target stops publication
  and requires fresh local preparation, never a silent re-resolution under push
  consent. For new live-target requests the UI checks the target ref, source head
  and source-write metadata, but does not equate a lagging snapshot `base_sha` with
  the live tip. Old base-pinned preparations keep their stricter snapshot check.
  The conflict label stays until a later producer snapshot reports it cleared.

- **Resolve conversations** is for the author's own approved OPEN non-draft PR, after
  the reviewer approved but left addressed conversations unresolved. It requires
  fresh complete head-matched resolution metadata with APPROVED decision, positive
  unresolved count and verified permission. Without metadata legacy snapshots
  add no new button; missing/incomplete approval data disables it. A compact
  producer-reported line below the fields shows unresolved/outdated counts and
  whether resolution is required before merge, without changing Review or CI.
  Only a verified required policy is labeled Blocked; unknown stays unknown.
  This does not claim all other merge requirements are satisfied.

  Confirmation names the PR and authorizes eligible review-thread state changes.
  The request carries no commit hash: a snapshot can lag a recent push, so the CLI
  reads the live head, commits and discussion when it runs. The short request
  delegates detailed verification to the PR skill:

  > Use the PR skill resolve-comments workflow for my approved PR <PR URL>.
  > - Work: Fetch the latest PR data, commits and complete discussion now. Verify each whole eligible thread against that live head. I authorize resolving only fully addressed threads.
  > - Check: Recheck ownership, approval, head and discussion before each write.
  > - Limits: No edits, commits, pushes, comments, messages, approval or merge.
  > - Result: Resolved/skipped/blocked.

  Requests already sent with a selected source head keep that explicit pin.

  The CLI must use the dedicated skill author-approved resolve-comments flow,
  never the unrelated branch-conflict `resolve` verb or reviewer-own-root helper.
  It verifies live author identity, OPEN/non-draft state, effective APPROVED
  decision, live head and complete paginated discussion. Each selected thread's
  entire actionable feedback must be code-verified addressed at that head, its
  root reviewer must still have an effective approved review, and permission
  must allow resolution. Approval, Done replies, author assurances and outdated
  flags alone never prove a fix. Disputed, partial, unchecked, non-approving and
  accepted-but-unfixed feedback remains open. Preparation performs no writes;
  submit takes the verified SHA/discussion digest and exact selected IDs, then
  revalidates before each resolution. Missing skill support, changed approval,
  head, discussion or permissions blocks writes. Report actual successes,
  skips, failures and partial results; uncertain delivery is never retried.
  No source changes, commit/push, comments/replies, messages, approval, dismissed
  reviews, removed reviewer requests or merge is authorized. Harken merely
  forwards the fixed request; normal tool permissions still apply. Activation
  needs the updated server/receiver, UI reload, rebuilt native client, and a new
  normal producer export carrying this optional metadata. Source changes alone
  neither refresh the producer nor restart anything or resolve live threads.

Harken does **not** run git, call GitHub or a messaging service, post a review,
approve, or merge itself. The PR
skill must exist in the selected CLI environment; this is not a dependency of
Harken's receiver. The CLI's tools, skill rules, and permissions own execution.
No claim is made that transport acknowledgment proves an action succeeded.

A button gains a muted gray completed-forwarding style after its own action
prompt has a confirmed forwarding response (`accepted`/`observed`). Gray never
disables an otherwise eligible action; disabled controls retain their independent
eligibility checks and reduced-opacity styling. Its tooltip shows the send time and explicitly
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
do not advertise the capability.
