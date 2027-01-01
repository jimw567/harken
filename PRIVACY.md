# Harken privacy guide

Harken connects a trusted device to existing coding sessions. It is not a
multi-user service. The server operator controls which sessions, optional
providers and connectors are enabled. Anyone with the pairing credential can
read and control authorized sessions. See [security and migration](SECURITY.md).

## What leaves the device?

| Feature | Destination |
| --- | --- |
| Mac on-device transcription | Local Whisper on the Mac. The recording is not uploaded. |
| Server-local transcription | The Harken host receives audio and any enabled vocabulary hints, and runs Whisper locally. |
| Cloud transcription | After explicit opt-in, the host forwards audio and any enabled hints to the selected service. Fees and provider retention rules apply. |
| Local readback | A device-local speech voice. Others within earshot may hear the response. |
| Gateway readback | A separate opt-in sends the text to be spoken through the configured gateway, including automatic readback and samples. |
| Agent prompts | The Harken host, Herdr and the selected native CLI. The CLI may send content to its own provider or tools. |
| Screenshots | On Send, a private server file referenced in the prompt. An agent reading the image may send its contents to its provider. |
| Music | Explicit uploads go to the private server library. Playback streams from the server. |
| Search and PR views | The server searches authorized active transcripts and reads configured local PR snapshots. Delegated actions can contact external services through the CLI. |
| [Files and code exports](docs/code-viewer.md) | Paired clients can read eligible working files, including uncommitted changes, in authorized projects. Commit-pinned exports are separate. |
| [Input relay](docs/input-relay.md) | When enabled, paired clients can see and answer supported questions from authorized sessions. Questions and tool arguments can contain private data. |

Microphone permission is not cloud consent. Check the processing location
before recording. Stopping ordinary dictation or reaching the recording limit
starts transcription, not agent submission. Hands-free processes successive
phrases and can send a draft on a spoken command. Stop listening before private
conversations. Never rely on transcription to recognize intent perfectly.
The Harken UI does not save cloud consent. Reconnecting or restarting the
server requires a new opt-in. So does a paid transcription that is interrupted
or gets no complete answer, unless you cancel it yourself. The server rejects stale cloud requests even if
the client missed the restart. This protects against accidental reuse, not
someone with the bearer credential making their own requests. Deleting audio
or withdrawing consent cannot recall requests already sent.
See [dictation](docs/dictation.md) and [hands-free](docs/handsfree.md).

## Retention and controls

- Browser tokens use tab storage unless you explicitly remember the device.
  Forgetting removes this tab's grant and the saved grant, not other open tabs,
  drafts or server records. Rotate the server token to revoke all devices.
  Native desktop pairing secrets are held in memory, not saved as preferences.
- Use Delete audio/results to clear a retained recording. The most recent clip
  can remain in client memory for review. Transcription results copied into a
  draft have their own lifetime. Clear drafts separately.
- The [history window](docs/history-retention.md) limits display, not retention
  of CLI transcripts, prompt history, delivery journals or screenshots. Search
  can find older messages outside the display window. `/clear` is not erasure.
- Private files are protected by host permissions, not encrypted by Harken.
  Protect host storage, backups and browser profiles. For server cleanup, stop
  Harken and review [attachment references](docs/screenshots.md) and delivery
  state first. Do not delete the journal to clear history: this also removes
  duplicate-delivery protection. Manage CLI and provider copies separately.
- Trusted HTTPS proxies terminate TLS and can see traffic. Do not log request
  bodies, search queries, authorization headers or private pairing material.
  Report suspected exposure privately following [SECURITY.md](SECURITY.md).
