# Install & Requirements

Download the build for your operating system from the [latest GitHub release](https://github.com/ooodnakov/voice-drop/releases/latest).

## Packages and archives

| Platform | Files | Notes |
|---|---|---|
| Windows | `…x64_en-US.msi`, `…x64-setup.exe` (NSIS), `VoiceDrop-windows-x64.zip` | Portable `.zip` bundles `uv.exe`. |
| macOS | `…universal.dmg`, `VoiceDrop-macos-universal.tar.gz` | Universal binary for Apple Silicon and Intel; uses system `uv` or Python 3.10+. |
| Linux | `…amd64.deb`, `…amd64.AppImage`, `VoiceDrop-linux-x64.tar.gz` | `.deb` declares `ffmpeg` as a dependency; `.tar.gz` bundles `uv`. |

The binary archives are flat folders containing `voice-drop` (or `voice-drop.exe`), `README.md` / `README.ru.md`, `docs/API-KEYS.md` / `docs/API-KEYS.ru.md`, and `uv` (bundled in the Windows `.zip` and Linux `.tar.gz`) — unpack anywhere and run.

## Unsigned builds

Release binaries are currently unsigned:

- **macOS**: right-click `VoiceDrop.app` and choose **Open** the first time, or clear the quarantine attribute in Terminal:

  ```sh
  xattr -dr com.apple.quarantine /Applications/VoiceDrop.app
  ```

- **Windows**: Windows SmartScreen will show an unrecognized app prompt on first run.

## Requirements

### `ffmpeg` (only for conversion)

`ffmpeg` is required only when VoiceDrop needs to transcode media:

- Videos (converted to square `480×480` H.264/AAC MP4 round video notes, trimmed to 59 s)
- Non-Opus audio (transcoded to 48 kHz mono Opus `.ogg`)

Verified Opus streams inside `.ogg`, `.oga`, or `.opus` containers (verified via Ogg/Opus headers or `ffprobe`) and plain documents send without `ffmpeg`.

- On Linux, the `.deb` package installs `ffmpeg` automatically.
- On other platforms or portable archives, install `ffmpeg` on `PATH` (for example `brew install ffmpeg` on macOS or `winget install ffmpeg` on Windows) or place `ffmpeg` / `ffmpeg.exe` next to `voice-drop` (or inside `bin/`).

### Python 3.10+ or `uv`

On first launch, VoiceDrop provisions an isolated virtual environment under `runtime/python` with `telethon` installed (`uv venv --python 3.12 --allow-existing` + `uv pip install telethon`, or `python -m venv` + `pip`).

- The Windows (`VoiceDrop-windows-x64.zip`) and Linux (`VoiceDrop-linux-x64.tar.gz`) portable archives bundle `uv` alongside the executable.
- macOS builds (`.dmg` and `VoiceDrop-macos-universal.tar.gz`) and the Windows/Linux installers (`.msi`, `.exe`, `.deb`, `.AppImage`) use your system `uv` or Python 3.10+.

Run `voice-drop --doctor` from a terminal to check which `python`, `ffmpeg`, and `uv` paths VoiceDrop detects.

Next: [Get your `api_id` and `api_hash`](/guide/api-keys).
