---
layout: home

hero:
  name: VoiceDrop
  text: Бросил файл — ушло в Telegram
  tagline: Маленькое окно, которое ведёт себя как одна напечатанная накладная — бросаешь на него файл, и он уходит в Telegram голосовым, кружочком или документом. Папка portable, аккаунт свой, посредников нет.
  image:
    src: /screenshot.png
    alt: VoiceDrop
  actions:
    - theme: brand
      text: Начать
      link: /ru/guide/install
    - theme: alt
      text: API-ключи
      link: /ru/guide/api-keys
    - theme: alt
      text: Скачать релиз
      link: https://github.com/ooodnakov/voice-drop/releases/latest

features:
  - title: Фиксированное правило отправки
    details: Аудио перекодируется в Opus 48 кГц моно и уходит голосовым (готовый Opus в .ogg/.oga/.opus отправляется как есть), видео — квадратным кружочком 480x480 до 59 с, всё остальное — документом.
  - title: Portable-папка
    details: Бинарь, data/config.json, data/accounts/*.session и runtime/python хранятся в одной папке — переносится на другую машину копированием, а установленные пакеты и каталоги только для чтения используют пользовательскую папку данных.
  - title: Свои ключи Telegram
    details: В сборке нет встроенных ключей. При первом запуске вставляешь свои api_id и api_hash и входишь напрямую через Telethon.
  - title: Поиск чатов и журнал
    details: При броске запоминаются аккаунт и получатель, внизу пишется результат (voice · #id, circle · #id, document · #id или ошибка), а retry failed ставит в очередь только сбои.
---

<div class="vd-home-table">

## Артефакты релизов

Сборки публикуются на [GitHub Releases](https://github.com/ooodnakov/voice-drop/releases/latest) для Windows, macOS и Linux. Подробности установки и зависимостей — в разделе [Установка и требования](/ru/guide/install).

| Платформа | Установщики | Portable-архив |
|---|---|---|
| Windows | `…x64_en-US.msi`, `…x64-setup.exe` (NSIS) | `VoiceDrop-windows-x64.zip` |
| macOS | `…universal.dmg` | `VoiceDrop-macos-universal.tar.gz` |
| Linux | `…amd64.deb`, `…amd64.AppImage` | `VoiceDrop-linux-x64.tar.gz` |

</div>
