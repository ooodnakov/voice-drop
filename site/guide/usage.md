# First Run & Usage

## First run

1. **Configure API keys & check runtime** — On first launch, VoiceDrop opens the **Settings** panel. Paste your `api_id` and `api_hash` ([guide](/guide/api-keys)) and press **Save credentials**. The same panel runs diagnostic checks for Python, the Telegram session, and `ffmpeg`.
2. **Sign in** — Enter your phone number (with country code), the confirmation code sent to Telegram, and your 2FA password if the account has one. The Telethon session is saved to `data/accounts/<digits>.session`.
3. **Pick a recipient and drop a file** — Select a chat in the searchable, keyboard-driven **Send to** listbox and drop one or more files onto the drop area.

VoiceDrop imports nothing from your system: it reads only its own `data/config.json`, so a copied folder or fresh download never inherits another install's account, credentials, or Python path.

## Media routing

The media mapping is fixed — VoiceDrop does not prompt you to pick a message type:

| Dropped input | Telegram message type | Processing |
|---|---|---|
| Audio (`3gp`, `aac`, `aif`, `aiff`, `amr`, `caf`, `flac`, `m4a`, `m4b`, `mp3`, `oga`, `ogg`, `opus`, `wav`, `wma`) | Voice note | `ffmpeg` transcodes to 48 kHz mono Opus (`-application voip`); confirmed Opus `.ogg`/`.oga`/`.opus` files send as-is without `ffmpeg` |
| Video (`mp4`, `m4v`, `mov`, `mkv`, `webm`, `avi`, `flv`, `wmv`, `3gp`, `mpeg`, `mpg`, `ts`) | Round video note (circle) | `ffmpeg` center-crops to `480×480`, encodes H.264 baseline + AAC, and trims to 59 s |
| Any other file | Document | Uploaded untouched |

Each dropped batch freezes its active account and recipient at the moment of drop. Switching accounts or recipients while items are queued or uploading does not retarget files already in the queue.

## Window & activity feed

- **Frameless window**: the top title bar acts as the drag handle, the drawn `–` and `×` buttons minimize and close the window, and its edges and corners resize it (minimum `340×260`, default `480×420`).
- **Fluid layout**: the studio window scales smoothly to any size, widening the activity feed as the window expands and switching to a compact layout below 400 px height.
- **Activity feed**: logs one row per file with a media/status icon and its outcome (`voice #id`, `circle #id`, `document #id`, or the error message). When any files fail, a `Retry failed` button re-queues only the failed items for their original account and recipient.

## Themes

Open settings (`Settings → Theme`) to choose between five theme modes (`Studio Dark` is the default; `System` follows the OS light/dark preference and resolves to `Studio Dark` or `Studio Light`):

| Role | Studio Dark (`gruvbox-dark`) | Studio Light (`gruvbox-light`) | Paper (`paper`) | Graphite (`slate`) |
|---|---|---|---|---|
| Canvas | `#0D0F12` | `#E6E3DC` | `#17191D` | `#13171E` |
| Shell | `#15181C` | `#F9F8F5` | `#F5F2EB` | `#1B212C` |
| Surface | `#1B1F25` | `#F1EFEA` | `#ECE8DE` | `#222936` |
| Ink | `#F2F0EB` | `#16181C` | `#151618` | `#EEF2F7` |
| Secondary ink | `#A3AAB5` | `#525864` | `#555149` | `#A8B4C7` |
| Accent | `#E8643C` | `#C2431E` | `#B9351F` | `#5CC4DF` |
| Success | `#4ADE80` | `#157A3B` | `#186A45` | `#6EE7B7` |
| Danger | `#F87171` | `#B91C1C` | `#AE241C` | `#FCA5A5` |
