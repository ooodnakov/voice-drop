[**Русская версия →**](README.ru.md) · [**Docs →**](https://ooodnakov.github.io/voice-drop/)

# VoiceDrop

[![ci](https://github.com/ooodnakov/voice-drop/actions/workflows/ci.yml/badge.svg)](https://github.com/ooodnakov/voice-drop/actions/workflows/ci.yml)
[![release](https://github.com/ooodnakov/voice-drop/actions/workflows/release.yml/badge.svg)](https://github.com/ooodnakov/voice-drop/actions/workflows/release.yml)
[![latest release](https://img.shields.io/github/v/release/ooodnakov/voice-drop?label=download)](https://github.com/ooodnakov/voice-drop/releases/latest)
[![docs](https://img.shields.io/badge/docs-GitHub%20Pages-fe8019)](https://ooodnakov.github.io/voice-drop/)
![platforms](https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-4f9cf9)

A small desktop window that behaves like one printed consignment label: drop a
file on it and it lands in Telegram as a voice note, a round video note or a
document. Portable folder, your own account, nothing in between.

<img src="docs/screenshot.png" alt="VoiceDrop" width="480">

## Get `api_id` / `api_hash` first

VoiceDrop uses **your own** Telegram app credentials — no keys ship with the
binary. Creating them is free and takes a minute:
**[step-by-step guide →](docs/API-KEYS.md)**.

The app opens the settings panel on first launch and links to that guide, so you
cannot get stuck at a login prompt without knowing what to paste.

## Install

| platform | files |
|---|---|
| Windows | `…x64_en-US.msi`, `…x64-setup.exe` (NSIS), `VoiceDrop-windows-x64.zip` |
| macOS | `…universal.dmg`, `VoiceDrop-macos-universal.tar.gz` |
| Linux | `…amd64.deb`, `…amd64.AppImage`, `VoiceDrop-linux-x64.tar.gz` |

The archives are flat binary folders (`voice-drop`, docs, plus `uv` on Windows
and Linux) — unpack anywhere and run. Builds are unsigned: on macOS right-click
→ **Open** the first time (or
`xattr -dr com.apple.quarantine /Applications/VoiceDrop.app`), on Windows expect
a SmartScreen prompt.

## Requirements

- `ffmpeg` — only for conversion: non-Opus audio and videos. Opus voice files
  and plain documents send without it. The Linux `.deb` pulls it in; otherwise
  install it on `PATH` or drop the binary next to the app (or inside `bin/`).
- Python 3.10+ **or** `uv` — the first launch provisions `runtime/python`
  (`uv venv` + `uv pip install telethon`, or `python -m venv` + pip). The
  Windows `.zip` and Linux `.tar.gz` archives ship `uv`; macOS builds and the
  installers rely on your system `uv` or Python 3.10+.

## First run

1. Paste `api_id` / `api_hash` in the **API & runtime** panel (it opens by
   itself) and press **Save**. This panel also runs checks for python, the
   Telegram session and ffmpeg.
2. Sign in: phone → code → 2FA password if the account has one. The session is
   written to `data/accounts/<digits>.session`.
3. Pick the recipient in the `to` listbox (formatted, searchable, keyboard
   driven) and drop a file.

Nothing is imported from the system: the app reads only its own
`data/config.json`, so a copied folder or a fresh download never inherits another
install's account, credentials or python path.

## Using it

- **Audio** → voice note (ffmpeg transcodes to 48 kHz mono Opus; valid Opus
  `.ogg`/`.oga`/`.opus` files pass through untouched).
- **Video** → round video note (square-cropped 480×480, H.264 baseline + AAC,
  trimmed to 59 s).
- **Anything else** → a document.
- The mapping is fixed — audio is always a voice note, video always a circle,
  everything else a document — and a batch freezes its account and recipient
  when the files are dropped, so switching later does not retarget the queue.
- The window is frameless: the printed title strip is the drag handle, the drawn
  `–` / `×` minimise and close it, and its edges and corners resize it. The card
  fills the window, so widening it widens the ledger columns too.
- `Settings → Theme`: `Studio Dark` (default), `Studio Light`, `Paper`,
  `Graphite`, and `System` (follows the OS light/dark preference).
- The activity feed at the bottom logs one row per send with its media icon and
  destination (`voice #id`, `circle #id`, `document #id`, or the failure
  reason), plus a `Retry failed` button that re-queues only what failed for its
  original account and recipient.

## Portable layout

```
VoiceDrop/
  voice-drop[.exe]
  uv[.exe]                   (ships with Windows/Linux archives; builds runtime)
  ffmpeg[.exe]               (optional: bundled ffmpeg next to app or in bin/)
  data/config.json           (created on first run)
  data/accounts/*.session
  data/instance.lock
  runtime/python/            (auto-created venv with telethon)
  runtime/tg_send-<hash>.py  (extracted embedded sender script)
```

Copy a portable folder to another path or machine and your `data/config.json`
and `data/accounts/*.session` travel with it (`runtime/python/` is automatically
re-provisioned if the moved venv path is no longer valid). Installed bundles —
macOS `.app`, Windows standard install directories (`Program Files`,
`%LOCALAPPDATA%\Programs`), or read-only mounts such as a Linux AppImage — store
`data/` and `runtime/` in the per-user data directory (`%APPDATA%\VoiceDrop`,
`~/Library/Application Support/VoiceDrop`, `$XDG_DATA_HOME/voicedrop`) unless a
portable marker is present.

## Build

```
npm install
npm run tauri build      # installers for the current OS
cargo build --release    # plain binary in target/release
```

`.github/workflows/release.yml` builds Windows `msi`+`nsis`, macOS `dmg`
(universal) and Linux `deb`+`AppImage` plus binary archives on a `v*` tag;
`ci.yml` builds every push.

## How it works

```
voice-drop ──▶ <base>/runtime/tg_send-<hash>.py  (embedded copy of tg_send.py)
           └─▶ <base>/runtime/python/… python tg_send-<hash>.py --session … --chat …
```

`tg_send.py` drives Telethon: audio is transcoded through ffmpeg to 48 kHz mono
Opus (`-application voip`) and sent with `voice_note=True`; videos become square
MP4s sent with `video_note=True`; other files go as documents. Concurrent
processes are serialised through `<session>.lock` next to the session and
retried on `database is locked`. A second app instance exits immediately.

## CLI modes

```
voice-drop --oneshot <chat> <result.json> <file> [file...]
voice-drop --doctor            # where python/ffmpeg/uv were found, then exit

python tg_send.py --session <path> --api-id N --api-hash H --list-targets
python tg_send.py --session <path> --api-id N --api-hash H --whoami
python tg_send.py --session <path> --api-id N --api-hash H --login-send-code +380...
```
