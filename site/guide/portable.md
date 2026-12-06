# Portable Layout & Data

When launched from a writable portable folder, VoiceDrop stores configuration, Telethon sessions, and its Python virtual environment next to the executable.

## Folder structure

```text
VoiceDrop/
  voice-drop[.exe]
  uv[.exe]                   (ships with Windows/Linux archives; builds runtime)
  ffmpeg[.exe]               (optional: bundled ffmpeg next to the app or in bin/)
  data/config.json           (created on first run)
  data/accounts/*.session
  data/instance.lock
  runtime/python/            (auto-created venv with telethon)
  runtime/tg_send-<hash>.py  (extracted embedded sender script)
```

Copy a portable folder to another path or machine and your `data/config.json` and `data/accounts/*.session` travel with it. Because Python virtual environments embed absolute interpreter paths, VoiceDrop automatically re-provisions `runtime/python/` on launch if the moved venv path is no longer valid.

## Installed bundles & read-only fallback

Installed bundles — macOS `.app` bundles (`*.app/Contents/MacOS`), standard Windows installation directories (`Program Files`, `Program Files (x86)`, `%LOCALAPPDATA%\Programs`), and read-only locations such as a mounted Linux AppImage — store `data/` and `runtime/` in the per-user data directory instead of next to the binary:

| OS | Per-user data directory |
|---|---|
| Windows | `%APPDATA%\VoiceDrop` |
| macOS | `~/Library/Application Support/VoiceDrop` |
| Linux | `$XDG_DATA_HOME/voicedrop` (or `~/.local/share/voicedrop` when unset) |

On Windows standard install paths, placing an explicit `.portable` or `portable.txt` marker file (or an existing `data/config.json`) next to `voice-drop.exe` opts back into portable mode when the directory is writable. macOS `.app` bundles always use `~/Library/Application Support/VoiceDrop`.

## Tool discovery order

For companion tools (`ffmpeg` and `uv`), VoiceDrop checks locations in this order:

1. Directly next to the executable (`<app_dir>/<tool>`)
2. `<app_dir>/bin/<tool>`
3. Platform bundle directories: macOS `Contents/Resources/bin/` and Linux `/usr/lib/voicedrop/bin/`
4. Platform-specific search paths:
   - **Windows**: `HKCU` / `HKLM` registry `Path` entries and WinGet, Scoop, and Chocolatey shim directories
   - **macOS**: Homebrew directories (`/opt/homebrew/bin`, `/usr/local/bin`)
5. System `PATH`

## Locking & isolation

- **Single app instance**: `data/instance.lock` prevents two VoiceDrop windows from running simultaneously against the same session files; a second launch exits immediately.
- **Session file serialization**: `tg_send.py` acquires `<session>.lock` next to each `.session` database and retries `database is locked` errors so concurrent commands on the same session do not collide, while separate accounts never block each other.
- **No ambient state**: VoiceDrop reads only its own `data/config.json` and `data/accounts/` directory and ignores external Telegram desktop sessions or global Python packages.
