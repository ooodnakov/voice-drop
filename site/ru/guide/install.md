# Установка и требования

Скачай сборку для своей ОС со страницы [последнего релиза на GitHub](https://github.com/ooodnakov/voice-drop/releases/latest).

## Пакеты и архивы

| Платформа | Файлы | Примечания |
|---|---|---|
| Windows | `…x64_en-US.msi`, `…x64-setup.exe` (NSIS), `VoiceDrop-windows-x64.zip` | В `.zip` уже включён `uv.exe`. |
| macOS | `…universal.dmg`, `VoiceDrop-macos-universal.tar.gz` | Универсальная сборка для Apple Silicon и Intel; использует системный `uv` или Python 3.10+. |
| Linux | `…amd64.deb`, `…amd64.AppImage`, `VoiceDrop-linux-x64.tar.gz` | В `.deb` указана зависимость `ffmpeg`; в `.tar.gz` лежит `uv`. |

Архивы — это плоские папки с бинарями (`voice-drop` или `voice-drop.exe`, `README.md` / `README.ru.md`, `docs/API-KEYS.md` / `docs/API-KEYS.ru.md`, а в `.zip` для Windows и `.tar.gz` для Linux также `uv`): распаковал куда угодно и запустил.

## Неподписанные сборки

Релизные сборки не подписаны:

- **macOS**: в первый раз открывай `VoiceDrop.app` через правый клик → **Open**, либо сними карантин в терминале:

  ```sh
  xattr -dr com.apple.quarantine /Applications/VoiceDrop.app
  ```

- **Windows**: при первом запуске появится предупреждение SmartScreen.

## Требования

### `ffmpeg` (только для конвертации)

`ffmpeg` нужен только тогда, когда файл требуется перекодировать:

- видео (квадратный кроп `480×480` H.264/AAC, до 59 с для кружочка);
- не-Opus аудио (перекодировка в Opus 48 кГц моно `.ogg`).

Подтверждённые Opus-потоки внутри `.ogg`, `.oga` или `.opus` (проверяются по заголовкам Ogg/Opus или через `ffprobe`) и обычные документы уходят без `ffmpeg`.

- В Linux пакет `.deb` подтягивает `ffmpeg` автоматически.
- В остальных случаях установи `ffmpeg` в систему (`brew install ffmpeg` на macOS, `winget install ffmpeg` на Windows) или положи бинарь `ffmpeg` / `ffmpeg.exe` рядом с `voice-drop` (либо в `bin/`).

### Python 3.10+ или `uv`

При первом запуске VoiceDrop сам создаёт изолированное окружение `runtime/python` и ставит туда `telethon` (`uv venv --python 3.12 --allow-existing` + `uv pip install telethon`, либо `python -m venv` + `pip`).

- В portable-архивах для Windows (`VoiceDrop-windows-x64.zip`) и Linux (`VoiceDrop-linux-x64.tar.gz`) `uv` уже лежит рядом с программой.
- Сборки для macOS (`.dmg` и `VoiceDrop-macos-universal.tar.gz`) и установщики Windows/Linux (`.msi`, `.exe`, `.deb`, `.AppImage`) используют системный `uv` или Python 3.10+.

Команда `voice-drop --doctor` печатает в терминал найденные пути к `python`, `ffmpeg` и `uv`.

Дальше: [Как получить `api_id` и `api_hash`](/ru/guide/api-keys).
