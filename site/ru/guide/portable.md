# Portable-раскладка

При запуске из доступной для записи portable-папки VoiceDrop хранит настройки, сессии Telethon и виртуальное окружение Python рядом с исполняемым файлом.

## Структура папки

```text
VoiceDrop/
  voice-drop[.exe]
  uv[.exe]                   (едет в архивах Windows/Linux; собирает runtime)
  ffmpeg[.exe]               (опционально: ffmpeg рядом с приложением или в bin/)
  data/config.json           (создаётся при первом запуске)
  data/accounts/*.session
  data/instance.lock
  runtime/python/            (venv с telethon, создаётся сам)
  runtime/tg_send-<hash>.py  (распакованная встроенная копия скрипта)
```

При переносе portable-папки в другой путь или на другую машину `data/config.json` и `data/accounts/*.session` переезжают вместе с ней. Поскольку виртуальные окружения Python хранят абсолютные пути к интерпретатору, при смене пути VoiceDrop автоматически пересоздаёт `runtime/python/` на запуске.

## Установленные пакеты и запасной каталог

Установленные пакеты — бандлы macOS `.app` (`*.app/Contents/MacOS`), стандартные каталоги установки Windows (`Program Files`, `Program Files (x86)`, `%LOCALAPPDATA%\Programs`) и каталоги только для чтения вроде смонтированного Linux AppImage — хранят `data/` и `runtime/` в пользовательском каталоге данных, а не рядом с бинарем:

| ОС | Пользовательский каталог данных |
|---|---|
| Windows | `%APPDATA%\VoiceDrop` |
| macOS | `~/Library/Application Support/VoiceDrop` |
| Linux | `$XDG_DATA_HOME/voicedrop` (или `~/.local/share/voicedrop`, если переменная не задана) |

В стандартных каталогах установки Windows можно явно включить portable-режим (при наличии прав на запись), положив рядом с `voice-drop.exe` маркер `.portable` или `portable.txt` (либо существующий `data/config.json`). Бандлы macOS `.app` всегда используют `~/Library/Application Support/VoiceDrop`.

## Порядок поиска инструментов

При поиске `ffmpeg` и `uv` VoiceDrop проверяет пути в следующем порядке:

1. Непосредственно рядом с исполняемым файлом (`<app_dir>/<tool>`)
2. `<app_dir>/bin/<tool>`
3. Каталоги пакетов ОС: `Contents/Resources/bin/` на macOS и `/usr/lib/voicedrop/bin/` на Linux
4. Платформенные стандартные пути:
   - **Windows**: `Path` из реестра `HKCU` / `HKLM`, а также каталоги шимов WinGet, Scoop и Chocolatey
   - **macOS**: каталоги Homebrew (`/opt/homebrew/bin`, `/usr/local/bin`)
5. Системный `PATH`

## Блокировки и изоляция

- **Один экземпляр приложения**: `data/instance.lock` не даёт запустить два окна VoiceDrop поверх одних и тех же файлов сессии — второй экземпляр сразу завершается.
- **Блокировка сессий**: `tg_send.py` берёт файловую блокировку `<session>.lock` рядом с базой `.session` и повторяет попытки при `database is locked`, чтобы параллельные вызовы для одного аккаунта не сталкивались, а разные аккаунты не мешали друг другу.
- **Полная изоляция**: VoiceDrop читает только свои `data/config.json` и `data/accounts/`, не подхватывая сторонние сессии Telegram или глобальные пакеты Python.
