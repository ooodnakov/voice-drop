# Portable-раскладка

Когда папка с исполняемым файлом доступна для записи, VoiceDrop хранит настройки, сессии Telethon и виртуальное окружение Python рядом с собой.

## Структура папки

```text
VoiceDrop/
  voice-drop[.exe]
  uv[.exe]              (едет в архивах; собирает runtime)
  ffmpeg[.exe]          (опционально: ffmpeg рядом вместо PATH, либо в bin/)
  data/config.json      (создаётся при первом запуске)
  data/accounts/*.session
  data/instance.lock
  runtime/python/       (venv с telethon, создаётся сам)
```

Скопировал папку на другую машину — учётные данные, сессии и runtime переезжают вместе с ней.

## Запасной каталог при запрете записи

Если папка приложения недоступна для записи — например, `.app` в `/Applications` на macOS или смонтированный AppImage в Linux — `data/` и `runtime/` автоматически переносятся в пользовательский каталог данных:

| ОС | Каталог данных |
|---|---|
| Windows | `%APPDATA%\VoiceDrop` |
| macOS | `~/Library/Application Support/VoiceDrop` |
| Linux | `$XDG_DATA_HOME/voicedrop` (или `~/.local/share/voicedrop`, если переменная не задана) |

## Порядок поиска инструментов

При поиске `ffmpeg` и `uv` VoiceDrop проверяет:

1. Папку `bin/` рядом с бинарем (`<app_dir>/bin/<tool>`), а для `uv` также сам `<app_dir>`
2. Встроенные каталоги `Contents/Resources/bin/` на macOS и `/usr/lib/voicedrop/bin/` на Linux
3. Системный `PATH`

## Блокировки и изоляция

- **Один экземпляр приложения**: `data/instance.lock` не даёт запустить два окна VoiceDrop поверх одних и тех же файлов сессии — второй экземпляр сразу завершается.
- **Блокировка сессий**: `tg_send.py` берёт файловую блокировку `<session>.lock` рядом с базой `.session` и повторяет попытки при `database is locked`, чтобы параллельные вызовы для одного аккаунта не сталкивались, а разные аккаунты не мешали друг другу.
- **Полная изоляция**: VoiceDrop читает только свои `data/config.json` и `data/accounts/`, не подхватывая сторонние сессии Telegram или глобальные пакеты Python.
