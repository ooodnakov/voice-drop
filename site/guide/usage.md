# First Run & Usage

## First run

1. **Configure API keys & check runtime** — On first launch, VoiceDrop opens the **API & runtime** panel. Paste your `api_id` and `api_hash` ([guide](/guide/api-keys)) and press **Save**. The same panel runs diagnostic checks for Python, the Telegram session, and `ffmpeg`.
2. **Sign in** — Enter your phone number (with country code), the confirmation code sent to Telegram, and your 2FA password if the account has one. The Telethon session is saved to `data/accounts/<digits>.session`.
3. **Pick a recipient and drop a file** — Select a chat in the searchable, keyboard-driven `to` listbox and drop one or more files onto the fill field.

VoiceDrop imports nothing from your system: it reads only its own `data/config.json`, so a copied folder or fresh download never inherits another install's account, credentials, or Python path.

## Media routing

The media mapping is fixed — VoiceDrop does not prompt you to pick a message type:

| Dropped input | Telegram message type | Processing |
|---|---|---|
| Audio (`3gp`, `aac`, `aif`, `aiff`, `amr`, `caf`, `flac`, `m4a`, `m4b`, `mp3`, `oga`, `ogg`, `opus`, `wav`, `wma`) | Voice note | `ffmpeg` transcodes to 48 kHz mono Opus (`-application voip`); confirmed Opus `.ogg`/`.oga`/`.opus` files send as-is without `ffmpeg` |
| Video (`mp4`, `m4v`, `mov`, `mkv`, `webm`, `avi`, `flv`, `wmv`, `3gp`, `mpeg`, `mpg`, `ts`) | Round video note (circle) | `ffmpeg` center-crops to `480×480`, encodes H.264 baseline + AAC, and trims to 59 s |
| Any other file | Document | Uploaded untouched |

Each dropped batch freezes its active account and recipient at the moment of drop. Switching accounts or recipients while items are queued or uploading does not retarget files already in the queue.

## Window & tracking ledger

- **Frameless window**: the printed title strip acts as the drag handle, the drawn `–` and `×` buttons minimize and close the window, and its edges and corners resize it (minimum `340×260`, default `480×420`).
- **Fluid card**: the label card fills the window, widening the ledger columns as the window expands and switching to a compact layout below 400 px height.
- **Tracking ledger**: prints one row per file with its outcome (`voice · #id`, `circle · #id`, `document · #id`, or the error message). When any files fail, a `retry failed` link re-queues only the failed items for their original account and recipient.

## Themes

Open settings (`api & runtime → Theme`) to choose between five theme modes (`gruvbox-dark` is the default; `system` follows the OS light/dark preference and resolves to Gruvbox Dark or Gruvbox Light):

| Role | `gruvbox-dark` | `gruvbox-light` | `paper` | `slate` |
|---|---|---|---|---|
| Bench | `#1d2021` | `#3c3836` | `#1b1c1f` | `#242933` |
| Paper | `#32302f` | `#fbf1c7` | `#f5f3ed` | `#3b4252` |
| Tint | `#3c3836` | `#f2e5bc` | `#efece2` | `#434c5e` |
| Ink | `#ebdbb2` | `#3c3836` | `#141516` | `#eceff4` |
| Muted ink | `#b1a190` | `#6f6259` | `#6b665c` | `#b3bdd0` |
| Signal | `#fe8019` | `#af3a03` | `#d8412f` | `#88c0d0` |
| Success | `#b8bb26` | `#6d6906` | `#1f6b4a` | `#a3be8c` |
| Danger | `#fd6a55` | `#9d0006` | `#b3261e` | `#ef9aa0` |
