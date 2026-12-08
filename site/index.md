---
layout: home

hero:
  name: VoiceDrop
  text: Drop a file, send it to Telegram
  tagline: A focused desktop studio window for Telegram — drop audio, video, or any file to send it as a voice note, a round video note, or a document. Portable folder, your own credentials, nothing in between.
  image:
    src: /screenshot.png
    alt: VoiceDrop
  actions:
    - theme: brand
      text: Get Started
      link: /guide/install
    - theme: alt
      text: API Keys Guide
      link: /guide/api-keys
    - theme: alt
      text: Download Latest
      link: https://github.com/ooodnakov/voice-drop/releases/latest

features:
  - title: Fixed media routing
    details: Audio files become 48 kHz mono Opus voice notes (Opus .ogg/.oga/.opus streams pass through untouched), videos become 480×480 round video notes up to 59 s, and everything else goes as a document.
  - title: Portable by default
    details: Keep the binary, data/config.json, data/accounts/*.session, and runtime/python in one directory you can copy between machines, or use per-user app data for installed bundles and read-only mounts.
  - title: Your own Telegram keys
    details: VoiceDrop ships without built-in API credentials. Paste your personal api_id and api_hash on first launch and sign in directly through Telethon.
  - title: Searchable chats & activity feed
    details: "Freeze the account and recipient per drop, inspect per-file outcomes (voice #id, circle #id, document #id, or error text), and re-queue only failed rows with Retry failed."
---

<div class="vd-home-table">

## Download artifacts

Builds are published on [GitHub Releases](https://github.com/ooodnakov/voice-drop/releases/latest) for Windows, macOS, and Linux. See [Install & Requirements](/guide/install) for setup notes and dependencies.

<div class="vd-table-scroll">

| Platform | Installers | Portable archive |
|---|---|---|
| Windows | `…x64_en-US.msi`, `…x64-setup.exe` (NSIS) | `VoiceDrop-windows-x64.zip` |
| macOS | `…universal.dmg` | `VoiceDrop-macos-universal.tar.gz` |
| Linux | `…amd64.deb`, `…amd64.AppImage` | `VoiceDrop-linux-x64.tar.gz` |

</div>

</div>
