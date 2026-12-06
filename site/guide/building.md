# Building & Releases

## Local build

Prerequisites:

- Rust toolchain (`cargo`, MSRV `>= 1.89`)
- Node.js (CI uses Node 20 for the app and Node 22 for the docs site)
- Python 3.10+ (for running `tests/test_tg_send.py`)
- Tauri platform dependencies: on Ubuntu 24.04 / Debian 12+ Linux, install WebKitGTK, compiler toolchain, OpenSSL headers, and packaging libraries:

  ```sh
  sudo apt-get update
  sudo apt-get install -y build-essential libssl-dev libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev patchelf
  ```

  On Ubuntu 22.04, substitute `libappindicator3-dev` for `libayatana-appindicator3-dev`.

Commands (run in the repository root):

```sh
npm ci
npm run tauri build      # installers for the current OS
cargo build --release    # plain binary in target/release
```

Run tests and checks:

```sh
cargo clippy --all-targets --locked -- -D warnings
cargo test --locked
python3 -B -m unittest discover -s tests -v   # use `python` on Windows
node --check ui/app.js
```

## CI & release workflows

- **Continuous Integration (`.github/workflows/ci.yml`)**: runs on every push to `main` / `master` and on pull requests across `windows-latest`, `ubuntu-22.04`, and `macos-latest`, executing `node --check ui/app.js`, Python `unittest`, `cargo clippy --all-targets --locked -- -D warnings`, `cargo test --locked`, `npx tauri build --no-bundle`, and a VitePress build check for `site/`.
- **Release (`.github/workflows/release.yml`)**: triggers on pushing a `v*` tag (or manual `workflow_dispatch` with a required `tag` input). A `prepare` job validates the tag against `Cargo.toml`, `package.json`, and `tauri.conf.json`, runs Python tests and `node --check ui/app.js`, and creates (or reuses) a single draft GitHub release before the three build runners start:

| Runner | Installer bundles | Portable archive |
|---|---|---|
| `macos-latest` | `dmg` (`--target universal-apple-darwin`) | `VoiceDrop-macos-universal.tar.gz` |
| `ubuntu-22.04` | `deb`, `appimage` | `VoiceDrop-linux-x64.tar.gz` |
| `windows-latest` | `nsis`, `msi` | `VoiceDrop-windows-x64.zip` |

Each portable archive packages `voice-drop` (or `voice-drop.exe`), `README.md`, `README.ru.md`, and `docs/API-KEYS*.md`; the Windows `.zip` and Linux `.tar.gz` also bundle `uv` (macOS uses your system `uv` or Python 3.10+ so the universal archive works on both Apple Silicon and Intel Macs). Once all build jobs finish, the `publish` job promotes that draft GitHub release to published and latest.
