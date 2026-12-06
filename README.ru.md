[**English version →**](README.md) · [**Документация →**](https://ooodnakov.github.io/voice-drop/ru/)

# VoiceDrop

[![ci](https://github.com/ooodnakov/voice-drop/actions/workflows/ci.yml/badge.svg)](https://github.com/ooodnakov/voice-drop/actions/workflows/ci.yml)
[![release](https://github.com/ooodnakov/voice-drop/actions/workflows/release.yml/badge.svg)](https://github.com/ooodnakov/voice-drop/actions/workflows/release.yml)
[![последний релиз](https://img.shields.io/github/v/release/ooodnakov/voice-drop?label=download)](https://github.com/ooodnakov/voice-drop/releases/latest)
[![документация](https://img.shields.io/badge/docs-GitHub%20Pages-fe8019)](https://ooodnakov.github.io/voice-drop/ru/)
![платформы](https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-4f9cf9)

Маленькое окно, которое ведёт себя как одна напечатанная накладная: бросаешь на
него файл — он уходит в Telegram голосовым, кружочком или документом. Папка
portable, аккаунт свой, посредников нет.

<img src="docs/screenshot.png" alt="VoiceDrop" width="480">

## Сначала получи `api_id` / `api_hash`

VoiceDrop работает через **твои собственные** ключи приложения Telegram — в
сборке никаких ключей нет. Делаются бесплатно за минуту:
**[пошаговая инструкция →](docs/API-KEYS.ru.md)**.

На чистой установке приложение само открывает панель настроек и даёт ссылку на
этот гайд, так что упереться в окно входа без объяснений невозможно.

## Установка

| платформа | файлы |
|---|---|
| Windows | `…x64_en-US.msi`, `…x64-setup.exe` (NSIS), `VoiceDrop-windows-x64.zip` |
| macOS | `…universal.dmg`, `VoiceDrop-macos-universal.tar.gz` |
| Linux | `…amd64.deb`, `…amd64.AppImage`, `VoiceDrop-linux-x64.tar.gz` |

Архивы — это плоские папки с бинарями (`voice-drop`, документация, а в сборках
для Windows и Linux ещё и `uv`): распаковал куда угодно и запустил. Сборки не
подписаны: на macOS первый раз открывай через правый клик → **Open** (или
`xattr -dr com.apple.quarantine /Applications/VoiceDrop.app`), на Windows будет
предупреждение SmartScreen.

## Требования

- `ffmpeg` — только для конвертации: не-Opus аудио и видео. Opus и обычные
  документы уходят без него. В `.deb` он притягивается зависимостью;
  в остальных случаях поставь в систему (`PATH`) или положи бинарь рядом с
  приложением (либо в `bin/`).
- Python 3.10+ **или** `uv` — при первом запуске создаётся `runtime/python`
  (`uv venv` + `uv pip install telethon`, либо `python -m venv` + pip). В
  архивах для Windows (`.zip`) и Linux (`.tar.gz`) `uv` уже лежит; сборки для
  macOS и установщики используют системный `uv` или Python 3.10+.

## Первый запуск

1. Вставь `api_id` / `api_hash` в панель **API & runtime** (она открывается
   сама) и нажми **Save**. Там же есть кнопка проверки python, сессии Telegram
   и ffmpeg.
2. Вход: номер → код → пароль 2FA, если включён. Сессия сохраняется в
   `data/accounts/<цифры>.session`.
3. Выбери получателя в списке `to` (с форматированием, поиском и управлением с
   клавиатуры) и брось файл.

Из системы ничего не подхватывается: приложение читает только свой
`data/config.json`, поэтому скопированная папка или свежескачанный архив не
наследует чужой аккаунт, ключи или путь к python.

## Как пользоваться

- **Аудио** → голосовое (ffmpeg перекодирует в Opus 48 кГц, моно; готовый
  Opus в `.ogg`/`.oga`/`.opus` отправляется как есть).
- **Видео** → кружочек (кроп в квадрат 480×480, H.264 baseline + AAC, до 59 с).
- **Всё остальное** → документ.
- Правило фиксированное — аудио всегда голосовым, видео всегда кружком,
  остальное документом. Пакет запоминает аккаунт и получателя в момент броска
  файлов: переключение после этого не меняет маршрут очереди.
- Окно без системной рамки: полоса с названием — ручка перетаскивания,
  нарисованные `–` / `×` сворачивают и закрывают, а края и углы тянут размер.
  Карточка занимает всё окно, поэтому при расширении расширяются и колонки
  журнала.
- `Settings → Theme`: `Studio Dark` (по умолчанию), `Studio Light`, `Paper`,
  `Graphite` и `System` (следует за светлой/тёмной темой ОС).
- Лента активности внизу показывает строку на каждую отправку с иконкой типа и
  получателем (`voice #id`, `circle #id`, `document #id` или причину ошибки),
  плюс кнопку `Retry failed` — она ставит в очередь только неудачные файлы для
  их исходных аккаунта и получателя.

## Portable-раскладка

```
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

При переносе portable-папки в другой путь или на другую машину
`data/config.json` и `data/accounts/*.session` переезжают вместе с ней
(`runtime/python/` пересоздаётся автоматически, если прежний путь venv стал
недействительным). Установленные пакеты — macOS `.app`, стандартные каталоги
установки Windows (`Program Files`, `%LOCALAPPDATA%\Programs`) и каталоги только
для чтения вроде смонтированного Linux AppImage — хранят `data/` и `runtime/` в
пользовательской папке данных (`%APPDATA%\VoiceDrop`,
`~/Library/Application Support/VoiceDrop`, `$XDG_DATA_HOME/voicedrop`), если
рядом нет явного portable-маркера.

## Сборка

```
npm install
npm run tauri build      # установщики для текущей ОС
cargo build --release    # обычный бинарь в target/release
```

`.github/workflows/release.yml` по тегу `v*` собирает Windows `msi`+`nsis`,
macOS `dmg` (universal), Linux `deb`+`AppImage` и архивы бинарей; `ci.yml`
собирает каждый push.

## Как это устроено

```
voice-drop ──▶ <base>/runtime/tg_send-<hash>.py  (встроенная копия tg_send.py)
           └─▶ <base>/runtime/python/… python tg_send-<hash>.py --session … --chat …
```

`tg_send.py` работает через Telethon: аудио перекодируется ffmpeg в Opus 48 кГц
моно (`-application voip`) и уходит с `voice_note=True`; видео превращается в
квадратный MP4 и уходит с `video_note=True`; остальное — документами.
Параллельные процессы сериализуются через `<session>.lock` рядом с сессией и
повторяются при `database is locked`.
Второй экземпляр приложения сразу завершается.

## CLI

```
voice-drop --oneshot <chat> <result.json> <file> [file...]
voice-drop --doctor            # где найдены python/ffmpeg/uv, и выход

python tg_send.py --session <path> --api-id N --api-hash H --list-targets
python tg_send.py --session <path> --api-id N --api-hash H --whoami
python tg_send.py --session <path> --api-id N --api-hash H --login-send-code +380...
```
