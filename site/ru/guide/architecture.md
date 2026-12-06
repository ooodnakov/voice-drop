# Устройство и CLI

## Как это устроено

```text
voice-drop ──▶ <base>/runtime/tg_send-<hash>.py  (встроенная копия tg_send.py)
           └─▶ <base>/runtime/python/… python tg_send-<hash>.py --session … --chat …
```

1. **Интерфейс (`ui/`)**: окно Tauri 2 на чистых HTML, CSS и JavaScript без бандлера, внешних шрифтов и сетевых ассетов (`script-src 'self'`).
2. **Слой Rust (`src/main.rs`)**: отвечает за конфиг, portable/fallback-пути, развёртывание `runtime/python` (`uv` или `python -m venv`), блокировку второго экземпляра (`data/instance.lock`) и хранит `tg_send.py` внутри бинаря через `include_str!`. При запуске команд скрипт атомарно распаковывается в приватный каталог `<base>/runtime/tg_send-<hash>.py` и вызывается через управляемый Python.
3. **Бэкенд отправки (`tg_send.py`)**: работает через Telethon и `ffmpeg`:
   - аудио перекодируется в Opus 48 кГц моно (`-application voip`) и отправляется с `voice_note=True` (готовые Opus-файлы `.ogg`/`.oga`/`.opus` уходят без перекодирования);
   - видео обрезается до квадрата `480×480`, кодируется в H.264 baseline + AAC до 59 с и отправляется с `video_note=True`;
   - остальные файлы отправляются как документы;
   - каждый вызов к Telethon берёт `<session>.lock` и повторяет подключение при `database is locked`.

## Режимы CLI `voice-drop`

У бинаря `voice-drop` есть два консольных режима без запуска окна:

```sh
voice-drop --oneshot <chat> <result.json> <file> [file...]
voice-drop --doctor
```

- `--oneshot <chat> <result.json> <file> [file...]`: отправляет указанные файлы с активного аккаунта из `data/config.json`, записывает JSON-отчёт в `<result.json>` и выводит его в stdout (код возврата `0` при успехе, `1` при ошибке отправки, `2` при ошибке параметров или окружения). Пустая строка `""` вместо `<chat>` использует текущего сохранённого получателя активного аккаунта.
- `--doctor`: выводит JSON с путями к найденным `python`, `ffmpeg`, `uv`, а также `app_dir` и `data_dir`, после чего завершается. Полезно для отладки, когда GUI получает устаревший `PATH` от проводника.

## CLI и переменные среды `tg_send.py`

Скрипт `tg_send.py` можно вызывать напрямую через Python из `runtime/python`:

```sh
python tg_send.py --session <path> --api-id N --api-hash H --list-targets
python tg_send.py --session <path> --api-id N --api-hash H --whoami
python tg_send.py --session <path> --api-id N --api-hash H --login-send-code +380...
```

### Флаги

| Флаг | Назначение |
|---|---|
| `--session <path>` | Путь к SQLite-сессии Telethon (обязательный) |
| `--api-id N` / `--api-hash H` | Ключи Telegram (или из `VOICEDROP_API_ID` / `VOICEDROP_API_HASH`) |
| `--chat <target>` | Username, `@username`, телефон/приглашение или числовой ID чата |
| `--caption <text>` | Подпись к сообщению |
| `--ffmpeg <path>` | Явный путь к бинарю `ffmpeg` |
| `--voice` / `--document` / `--circle` | Принудительно голосовое, документ или включение кружочков для видео |
| `--list-targets` | Вывести недавние чаты в JSON (`--limit` по умолчанию `40`) |
| `--whoami` | Вывести данные текущего аккаунта сессии в JSON |
| `--login-send-code <phone>` | Запросить код входа |
| `--login-code <code>` | Завершить вход по коду (вместе с `--login-send-code` и `--phone-hash`) |
| `--login-2fa` | Завершить 2FA с паролем из `VOICEDROP_2FA` |
| `--login-password <password>` | Завершить 2FA с паролем в аргументах (для ручного запуска из CLI) |
| `--timeout <seconds>` | Таймаут загрузки одного файла (`0` отключает; по умолчанию `VOICEDROP_UPLOAD_TIMEOUT` или `900`) |

### Переменные окружения

| Переменная | Назначение | По умолчанию |
|---|---|---|
| `VOICEDROP_API_ID` | `api_id` приложения Telegram | — |
| `VOICEDROP_API_HASH` | `api_hash` приложения Telegram | — |
| `VOICEDROP_2FA` | Пароль 2FA для `--login-2fa` | — |
| `VOICEDROP_UPLOAD_TIMEOUT` | Таймаут загрузки в секундах (`0` отключает) | `900` |
| `VOICEDROP_LOCK_TIMEOUT` | Таймаут ожидания блокировки сессии в секундах | `90` |
| `VOICEDROP_SEND_TIMEOUT` | Общий таймаут процесса на стороне Rust-обёртки (`0` отключает) | `1800` |
