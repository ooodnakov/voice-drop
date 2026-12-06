# Сборка и релизы

## Локальная сборка

Зависимости:

- Rust (`cargo`, MSRV `>= 1.89`)
- Node.js (в CI используется Node 20 для приложения и Node 22 для сайта документации)
- Python 3.10+ (для запуска `tests/test_tg_send.py`)
- Системные пакеты Tauri: на Ubuntu 24.04 / Debian 12+ нужны WebKitGTK, компилятор, заголовки OpenSSL и инструменты упаковки:

  ```sh
  sudo apt-get update
  sudo apt-get install -y build-essential libssl-dev libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev patchelf
  ```

  На Ubuntu 22.04 вместо `libayatana-appindicator3-dev` используется `libappindicator3-dev`.

Команды (в корне репозитория):

```sh
npm ci
npm run tauri build      # установщики для текущей ОС
cargo build --release    # обычный бинарь в target/release
```

Запуск тестов и проверок:

```sh
cargo clippy --all-targets --locked -- -D warnings
cargo test --locked
python3 -B -m unittest discover -s tests -v   # на Windows: `python`
node --check ui/app.js
```

## CI и релизные воркфлоу

- **CI (`.github/workflows/ci.yml`)**: запускается на каждый push в `main` / `master` и в pull request на `windows-latest`, `ubuntu-22.04` и `macos-latest`, прогоняет `node --check ui/app.js`, Python `unittest`, `cargo clippy --all-targets --locked -- -D warnings`, `cargo test --locked`, `npx tauri build --no-bundle`, а также проверяет сборку VitePress-сайта в `site/`.
- **Релиз (`.github/workflows/release.yml`)**: срабатывает по тегу `v*` (или вручную через `workflow_dispatch` с обязательным параметром `tag`). Предварительная задача `prepare` проверяет соответствие тега версиям в `Cargo.toml`, `package.json` и `tauri.conf.json`, запускает Python-тесты и `node --check ui/app.js`, создаёт (или переиспользует) один черновик релиза на GitHub, после чего запускаются три раннера сборки:

| Раннер | Установщики | Portable-архив |
|---|---|---|
| `macos-latest` | `dmg` (`--target universal-apple-darwin`) | `VoiceDrop-macos-universal.tar.gz` |
| `ubuntu-22.04` | `deb`, `appimage` | `VoiceDrop-linux-x64.tar.gz` |
| `windows-latest` | `nsis`, `msi` | `VoiceDrop-windows-x64.zip` |

В каждый portable-архив кладутся `voice-drop` (или `voice-drop.exe`), `README.md`, `README.ru.md` и `docs/API-KEYS*.md`; в Windows `.zip` и Linux `.tar.gz` также включается `uv` (сборка macOS использует системный `uv` или Python 3.10+, чтобы универсальный архив работал и на Apple Silicon, и на Intel). После завершения сборки на всех платформах задача `publish` переводит этот черновик релиза в опубликованный.
