# Установка и требования

Скачай сборку для своей ОС со страницы [последнего релиза на GitHub](https://github.com/ooodnakov/voice-drop/releases/latest).

## Пакеты и архивы

| Платформа | Файлы | Примечания |
|---|---|---|
| Windows | `…x64_en-US.msi`, `…x64-setup.exe` (NSIS), `VoiceDrop-windows-x64.zip` | В `.zip` уже включён `uv.exe`. |
| macOS | `…universal.dmg`, `VoiceDrop-macos-universal.tar.gz` | Универсальная сборка для Apple Silicon и Intel. |
| Linux | `…amd64.deb`, `…amd64.AppImage`, `VoiceDrop-linux-x64.tar.gz` | В `.deb` указана зависимость `ffmpeg`; в `.tar.gz` лежит `uv`. |

Архивы — это плоские папки с бинарями (`voice-drop` или `voice-drop.exe`, `uv`, когда он есть в сборке, и `README.md`): распаковал куда угодно и запустил.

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

Подтверждённые Opus-потоки внутри `.ogg`, `.oga` или `.opus` (проверяются через `ffprobe`, если он найден) и обычные документы уходят без конвертации.

- В Linux пакет `.deb` подтягивает `ffmpeg` автоматически.
- В остальных случаях установи `ffmpeg` в систему (`brew install ffmpeg` на macOS, `winget install ffmpeg` на Windows) или положи бинарь `ffmpeg` / `ffmpeg.exe` в `bin/` рядом с `voice-drop`.

### Python 3.10+ или `uv`

При первом запуске VoiceDrop сам создаёт изолированное окружение `runtime/python` и ставит туда `telethon` (`uv venv --python 3.12 --allow-existing` + `uv pip install telethon`, либо `python -m venv` + `pip`).

- В бинарных архивах (`VoiceDrop-windows-x64.zip`, `VoiceDrop-linux-x64.tar.gz`, а также в macOS-архиве, если `uv` есть на раннере) `uv` уже лежит рядом с программой.
- Установщики (`.msi`, `.exe`, `.dmg`, `.deb`, `.AppImage`) используют системный `uv` или Python 3.10+.

Команда `voice-drop --doctor` печатает в терминал найденные пути к `python`, `ffmpeg` и `uv`.

Дальше: [Как получить `api_id` и `api_hash`](/ru/guide/api-keys).
