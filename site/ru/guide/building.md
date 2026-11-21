# Сборка и релизы

## Локальная сборка

Зависимости:

- Rust (`cargo`)
- Node.js (в CI используется Node 20)
- Системные пакеты Tauri: на Ubuntu/Debian нужны WebKitGTK и инструменты упаковки:

  ```sh
  sudo apt-get update
  sudo apt-get install -y libwebkit2gtk-4.1-dev libappindicator3-dev librsvg2-dev patchelf
  ```

Команды (в корне репозитория):

```sh
npm install
npm run tauri build      # установщики для текущей ОС
cargo build --release    # обычный бинарь в target/release
```

Запуск Rust-тестов:

```sh
cargo test --all
```

## CI и релизные воркфлоу

- **CI (`.github/workflows/ci.yml`)**: запускается на каждый push в `main` / `master` и в pull request на `windows-latest`, `ubuntu-22.04` и `macos-latest`, прогоняет `cargo test --all` и `npx tauri build --no-bundle`.
- **Релиз (`.github/workflows/release.yml`)**: срабатывает по тегу `v*` (или вручную через `workflow_dispatch`) и собирает установщики и плоские архивы на трёх раннерах:

| Раннер | Установщики | Portable-архив |
|---|---|---|
| `macos-latest` | `dmg` (`--target universal-apple-darwin`) | `VoiceDrop-macos-universal.tar.gz` |
| `ubuntu-22.04` | `deb`, `appimage` | `VoiceDrop-linux-x64.tar.gz` |
| `windows-latest` | `nsis`, `msi` | `VoiceDrop-windows-x64.zip` |

В каждый portable-архив кладутся `voice-drop` (или `voice-drop.exe`), `README.md` и `uv` (если доступен на раннере). После завершения сборки на всех платформах задача `publish` снимает флаг черновика с релиза на GitHub и помечает его как `latest`.
