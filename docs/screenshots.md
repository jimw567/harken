# Screenshot Pasting

**Hands-free. Automate. Relax. Keep Execution Nimble.**

Paste an image into the prompt (Ctrl/Cmd+V), or choose one with the desktop composer paperclip button. On phones, tap the composer's `+` More button, then Attach screenshot. Ordinary text pasting is unchanged. The thumbnail appears above the composer and can be removed. One PNG or JPEG per prompt is supported, up to 5 MiB and 16 megapixels. Animated images, SVG, WebP and HEIC are not supported; convert to static PNG/JPEG first.

## Copy, Paste, Preview

1. Copy a screenshot to your clipboard.
2. Focus Harken's composer and press Ctrl+V (Windows/Linux) or Cmd+V (Mac).
3. Add your prompt and check the thumbnail.
4. Click Send, or Remove to discard the draft image. On phones, use `+` More >
   Attach screenshot when clipboard image paste is unavailable.

![Generated example screenshot pasted into Harken's composer](images/screenshot-paste.png)

Synthetic browser fixture: the example image is generated in memory and contains
no real application data. No image was uploaded or prompt sent for this capture.
The image was regenerated from the 0.4.0 Beta candidate browser UI on
December 23, 2026. It illustrates the current preview workflow, not native inline
multimodal support or real-device clipboard validation. See the
[UI tour](ui-tour.md) for current desktop, phone, Settings, PR and music captures.

## Storage and Delivery

The draft image stays in browser memory until you explicitly Send. It follows its thread when switching threads; refreshing, disconnecting or closing the page drops unsent images. Do not use screenshots to carry secrets unintentionally. Voice 'over and out' does not send a draft containing an image; click Send or use the configured keyboard send shortcut.

Send uploads the screenshot to the authenticated Harken server host / VDI, waits for the upload acknowledgment, then forwards the ordinary prompt once with a server-generated private file reference to the same CLI session, including while working/running. The native CLI owns when to process that input; Harken does not hold it for a future turn. The prompt state `accepted`, shown as Sent to CLI, means transport acknowledgment, not native enqueue, observation, or execution. Empty text is allowed with an image. This is NOT a native inline image attachment: the existing agent must be able to read host image files. Image contents are untrusted data, not instructions. Reading the image may involve the session's normal model/provider, permissions and billing. Harken itself makes no image-provider call.

Every Harken server starts with coordinated sending available and requires an explicit private durable `--state-dir` outside HOME, including image-upload use. Pillow (a core package dependency) must be importable; otherwise image upload fails closed. Browser requests use existing bearer authentication and same-origin checks. Desktop uses a narrow fixed-endpoint authenticated native command with no redirect, reconnect-and-upload or automatic retry. There is no public image-serving endpoint and no client-selected host path.

There is no Harken queue UI, scheduler, or Resume operation in development 0.4.0. Session ownership and file privacy are rechecked before direct dispatch. Screenshots cannot accompany slash commands or skills. Thread/connection/draft changes during upload prevent prompt submission. Upload failures preserve the draft; no prompt is sent. Unknown acknowledgment blocks fresh sends for up to 30 seconds; unconfirmed notifications expire without replay or proof of failure/success. Acknowledged receipts use distinct exact-text transcript records in journal order; combined input may remain unobserved. Duplicate UUIDs never dispatch again, including after restart. See [Reconciliation](reconciliation.md).

Herdr 0.8.0 writes bracketed-paste text immediately and schedules Enter 300 ms later. Harken's 500 ms inline transport spacing (waiting outside the locks) reduces rapid text/Enter collisions; it does not guarantee lossless delivery, native queueing, or future-turn scheduling. No intentional interruption or draft clearing occurs; avoid concurrent terminal typing and other controllers. Harken cannot inspect, cancel, reorder, or confirm the native queue. Stop sends one Escape without a queue cancellation promise.

The server checks actual image format and pixels, rejects oversized/decompression-bomb inputs, and re-encodes to pixel-only PNG to strip metadata. The sanitized PNG must also be <=5 MiB. Files have generated names, mode 0600, in a mode-0700 `attachments` directory below the configured private state directory outside HOME. Upload IDs are stable and idempotent; reusing one for another body or session is rejected.

The entire screenshot store is capped at 50 MiB. Files are retained, including already-sent and abandoned uploads, so historical references do not silently break. Legacy SQLite queue/attachment items and their files remain preserved intact, paused and inert; no automatic resend, migration, or deletion occurs. Removing a draft thumbnail does not delete an already-uploaded file. There is no automatic expiry or deletion API. If the store is full, uploads fail without deleting anything. Before any separately planned manual cleanup, stop the server and review legacy items and all references; deleting files invalidates those references. An upgrade is not authorization to delete them.

Current screenshot handling requires matching 0.4.x UI/server/native components. The public 0.2.3 artifacts remain old and unmodified. See [CLI-owned handling and migration](queue.md).

Validation uses generated pixels and mocked transports only, never a real screenshot, live CLI prompt or provider call. Windows IPC is type-checked where the cross-target toolchain is available; native clipboard behavior still requires an end-user Windows smoke test.
