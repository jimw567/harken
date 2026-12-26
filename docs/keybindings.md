# Keyboard shortcuts

**Hands-free. Adapt. Relax. Kindle. Execute. Next.**

Aligned with T3 Code's pinned user keybinding reference at revision e305ce735b1616446523182d6b9b661a346db173:
https://github.com/pingdotgg/t3code/blob/e305ce735b1616446523182d6b9b661a346db173/docs/user/keybindings.md

Mod means Ctrl on Windows/Linux and Cmd on macOS. Settings uses Ctrl+, or
Cmd+, like T3's desktop Settings menu. It works while drafting; Escape closes
Settings and returns focus to the composer on desktop. On phones, dismissal
focuses the Settings button instead, leaving the keyboard closed. The Close
button and desktop backdrop dismissal follow the same focus policy. Repeated presses leave the current section intact,
and the shortcut does not override another open dialog or IME composition.

On desktop-sized fine-pointer browsers, a page reload focuses the composer once
the saved live thread has loaded successfully. Any interaction during loading
cancels this automatic focus, and later polls never steal focus. Phones retain
their tap-to-focus behavior in portrait and landscape: thread selection and
Settings dismissal never automatically focus the composer or open its keyboard.

| Action | Shortcut |
| --- | --- |
| Open Settings | Mod+, |
| Toggle right data connectors panel (desktop) | Mod+Alt+B (Cmd+Option+B on Mac) |
| Search active-session prompts and responses | Mod+Shift+F |
| Open thread switcher (browser and desktop) | Mod+Shift+K |
| Open thread switcher (desktop only) | Mod+K |
| Recent threads (desktop only) | Ctrl+Tab / Ctrl+Shift+Tab |
| Recent threads (browser and desktop alternative) | Alt+Q / Alt+Shift+Q |
| Choose / cancel recent thread | Release Ctrl/Alt or Enter / Escape |
| Navigate / choose in thread switcher | Up/Down / Enter |
| Cancel thread switcher and restore focus | Escape or backdrop click |
| Open/close model picker | Mod+Shift+M |
| Step providers inside picker | Mod+Shift+Up/Down |
| Focus provider rail / return to picker search | Left / Right |
| Move through provider buttons | Up/Down |
| Inspect focused provider | Enter or Space |
| Close picker and restore trigger focus | Escape |
| Jump to numbered threads 1-9 | Alt+1 through Alt+9; Cmd+1..9 also on Mac |
| Jump to numbered threads 10-19 | Alt+Shift+0..9; Cmd+Shift+0..9 also on Mac |
| Send in default Enter mode | Enter |
| Insert newline | Shift+Enter |
| Send in configurable Mod+Enter mode | Mod+Enter |
| Toggle browser dictation recording | Mod+Shift+D |
| Discard recording or pending microphone permission | Escape |

Use Settings > General > Send shortcut to choose Enter or Mod+Enter; it is saved per browser/app profile. Settings > Shortcuts opens the keyboard reference. On phones, the CLI/model icon opens the picker directly from the composer; the model-picker shortcut remains available. The phone `+` More button opens image selection and Settings links. In development 0.4.0, keyboard send uses the same enabled-state, consent, identity, and delivery checks as clicking Send. Ordinary text and screenshot prompts are forwarded once even while working/running; the native CLI owns when to process them. Commands/skills/model changes remain idle/done-only and blocked by earlier unconfirmed accepted input. There is no queue shortcut or scheduler. Held Enter and IME composition do not submit. Plain Enter inserts a newline in Mod+Enter mode.

T3's queue/steer, send-and-next, new-thread launch, effort, permissions, workspace/branch, and interrupt shortcuts are not implemented because their actions are unsupported. Escape does not interrupt live work. Mod+Enter is not silently mapped to ordinary Send in default Enter mode because T3 gives it other semantics. Harken leaves Ctrl+number and Ctrl+Shift+number unhandled, including Ctrl+1, so browser tabs and host shortcuts retain those keys. Use Alt+1..9 for numbered threads; Mac Cmd+number support is unchanged. Ctrl+Tab remains a browser control on the web; use Alt+Q for recent threads. Browser Find remains native. Mod+Shift+F opens [active conversation search](conversation-search.md), a separate bounded server-side search over current authorized session transcripts, not archives.

![Synthetic thread-number search in the browser switcher](images/thread-switcher.png)

Synthetic 0.4.0 browser fixture: type a number or search by thread, project, or
server. No real session names are shown.

Shift adds ten to the digit: Alt+Shift+0 selects thread 10, Alt+Shift+1 selects
11, through Alt+Shift+9 for 19. Cmd+Shift is also accepted on Mac; Ctrl+Shift+digits
are left to the browser/host. These use the shared server numbering (filters hide rows without
renumbering; reordering changes positions across clients), preserve drafts, and
focus the selected composer's input on desktop only. Phone selection leaves the
composer unfocused for reading results. Missing numbers do nothing. Numbered switching does not take over open dialogs/model
pickers or IME composition. Physical top-row digit keys work even when Shift
reports punctuation such as `!` or `@`. OS/browser shortcuts can still intercept
keys before Harken receives them. For threads 20+, use the searchable switcher.

## Recent threads

Matches T3's recent-thread interaction: a quick Ctrl+Tab in desktop returns to
the previously visited thread. Hold Ctrl and press Tab again to cycle through
most-recently-used threads; Ctrl+Shift+Tab reverses direction. Release Ctrl to
switch, Enter to choose, or Escape to cancel. Ctrl is literal on macOS too, not
Cmd. Browsers reserve Ctrl+Tab, so Harken leaves it alone there. Alt+Q and
Alt+Shift+Q provide the same held-modifier interaction in browser and desktop
when delivered by the OS/browser.

Recency is per connected endpoint for the current page lifetime, independent of
sidebar filters and order. Only visited threads appear. Highlighting does not
navigate or change recency; polling does not reorder an open list. Commit checks
the exact live ID and connection generation; a disappeared thread is never
replaced by a different row. Selection preserves drafts and focuses the composer
on desktop only; phones remain tap-to-type.
Other dialogs and the model picker retain their keys. Losing window focus cancels
the switch. These interactions are covered by browser/mocked-native tests; real
Windows WebView shortcut delivery still needs runtime validation in a rebuilt app.

## Compact thread rows

Each thread row shows its shared number, colored two-letter project shortcut,
Claude or Codex logo, thread title, delivered project PR count, and state. Full
project names are not repeated in the row; the shortcut's hover retains the
workspace/server identity, and project-name search still works. The PR count is
just a number (including a known zero); unavailable or unmapped snapshots omit
it rather than inventing zero. The count describes the delivered project list,
not a new GitHub query or a total beyond a truncated snapshot. Multiple threads
in one project share the same count.

## Searchable thread switcher

Ctrl/Cmd+Shift+K opens the keyboard thread switcher; it has no separate header button. The magnifier searches conversation content across current authorized sessions. It searches titles, projects, and servers from the currently rendered sidebar (including sidebar filters). Numbers are frozen at opening, so polling cannot change what a number selects. A digits-only query selects only that exact sidebar number, including numbers above 9; zero and out-of-range numbers have no results, even if titles contain those digits. Use text to search digit-bearing titles. A disappeared identity is never replaced silently; close and reopen to refresh. Opening/canceling does not stop hands-free; choosing uses normal thread selection.

Unlike T3's Mod+K binding, browser Harken deliberately leaves Mod+K native because Chrome reserves it for the address/search bar. Desktop supports both Mod+K and Mod+Shift+K. Shortcuts work only when delivered by the browser/OS; select a thread in the sidebar otherwise. Other open dialogs are not hijacked.

Reorder threads with the narrow drag handle at the left of each row, or open its `...` menu and choose Move up / Move down. The menu works with touch, Enter/Space, arrow keys, and Escape; touch users can use these explicit moves instead of dragging. Dragging uses a movement threshold and captures only the handle, leaving ordinary row scrolling alone. Polls do not rebuild the sidebar while a drag or menu is active. If the filter, selected thread, host, or visible identities change during a move, the move is canceled rather than reinterpreted.

Order is saved on the Harken server and shared by every web, phone, and desktop client connected to that server/state directory. A successful move updates that client immediately; others pick it up during the existing three-second thread refresh. Sidebar numbers are positions in the full shared live-thread list. Filters hide rows without renumbering, so gaps are expected. Filtered moves reorder only visible slots, leaving hidden threads in place. Newly discovered identities append. Ended threads leave the live list, so later position numbers can change; use the binding ID plus current project/title for durable addressing, not a remembered number alone. Old browser-local order preferences are ignored.

Moves send the full desired order with a revision check. A concurrent reorder or membership change rejects a stale move rather than overwriting another client; refresh before trying again. A failed/uncertain save is never automatically retried. An already-open switcher keeps its frozen mapping and refuses selection if the target number/identity changed.

## Private thread lookup file

Authenticated thread listings and order saves atomically publish
`thread-map.json` inside the server's required state directory when the visible
rows or order revision change. Unchanged polls do not update SQLite or rewrite/
fsync the export. A partial Herdr discovery omits unavailable rows from the
response/export but preserves their saved order slots and numbers; reorder is
rejected until discovery is complete. This returns HTTP 503 with code
`discovery_incomplete`, not a stale-order conflict: browser and rebuilt desktop
clients explain that a Herdr server is unreachable or live discovery is incomplete
and saving must wait for recovery. The warning survives ordinary refreshes until
an authenticated listing reports `discovery_complete: true` or a new order
save supersedes it. Missing rows or an unchanged revision alone do not prove
recovery. No order save is automatically retried.
Returning threads regain their prior slots.
Only a complete discovery removes ended/absent identities from saved order. Overlapping GETs
on one server share the same in-flight discovery/export result instead of each
repeating slow discovery under the lock; later GETs discover afresh, and order
saves always perform their own discovery and revision check. The file is owned
by the server user, mode `0600`, inside the private `0700` directory. It contains
`schema_version`, `updated_at`, `order_revision`, and the currently authorized
live `threads` in shared order, each with `number`, `id`, `title`, `project`,
`cli`, `status`, `server`, and `pane`. It includes no token, raw CLI session ID,
terminal ID, conversation text, or private configuration.

Same-user local CLI sessions can read this file without a bearer token; file
permissions provide access control. Check `updated_at`: it is the last changed
snapshot's successful export, not the last poll, a heartbeat, or a guarantee a
thread is still live. An unchanged active server can leave an old timestamp. A stopped
server or no connected clients can leave a stale file. Revalidate live identity
before sending anything; the map is discovery, not permission or a dispatch API.
The HTTP API still requires its bearer token. No lookup skill or transcript scan
is needed. Do not equate a shared Harken number with a Herdr pane/tab number.

Deployment requires a manual server restart and browser reload. Desktop order
saving also requires a rebuilt app with the narrow `reorder_threads` bridge
command; it is a single authenticated fixed-endpoint request, not CLI input.

The existing slash shortcut for sidebar search remains as a Harken convenience. This is parity for supported operations, not a claim of complete T3 keyboard support.
