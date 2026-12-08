---
layout: home

hero:
  name: VoiceDrop
  text: Бросил файл — ушло в Telegram
  tagline: Компактное десктопное окно для Telegram — перетащи аудио, видео или любой файл, и он уйдёт голосовым, кружочком или документом. Portable-папка, свои API-ключи и ничего лишнего.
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
    details: Аудио перекодируется в Opus 48 кГц моно и уходит голосовым (готовый Opus в .ogg/.oga/.opus отправляется как есть), видео — квадратным кружочком 480×480 до 59 с, всё остальное — документом.
  - title: Portable по умолчанию
    details: Бинарь, data/config.json, data/accounts/*.session и runtime/python хранятся в одной папке — переносится на другую машину копированием, а установленные пакеты и каталоги только для чтения используют пользовательскую папку данных.
  - title: Свои ключи Telegram
    details: В сборке нет встроенных ключей. При первом запуске вставляешь свои api_id и api_hash и входишь напрямую через Telethon.
  - title: Поиск чатов и лента активности
    details: "При броске фиксируются аккаунт и получатель, в ленте выводится результат по каждому файлу (voice #id, circle #id, document #id или ошибка), а Retry failed ставит в очередь только сбои."
---

<div class="vd-home-table">

## Артефакты релизов

Сборки публикуются на [GitHub Releases](https://github.com/ooodnakov/voice-drop/releases/latest) для Windows, macOS и Linux. Подробности установки и зависимостей — в разделе [Установка и требования](/ru/guide/install).

<div class="vd-table-scroll">

| Платформа | Установщики | Portable-архив |
|---|---|---|
| Windows | `…x64_en-US.msi`, `…x64-setup.exe` (NSIS) | `VoiceDrop-windows-x64.zip` |
| macOS | `…universal.dmg` | `VoiceDrop-macos-universal.tar.gz` |
| Linux | `…amd64.deb`, `…amd64.AppImage` | `VoiceDrop-linux-x64.tar.gz` |

</div>

</div>
