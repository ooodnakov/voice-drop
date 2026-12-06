---
name: VoiceDrop
description: A portable Telegram media sender crafted as a Studio Mastering desktop utility.
colors:
  bg-canvas: "#0D0F12"
  bg-shell: "#15181C"
  bg-surface: "#1B1F25"
  bg-hover: "#232830"
  bg-active: "#2A303A"
  bg-input: "#121519"
  ink: "#F2F0EB"
  ink-2: "#A3AAB5"
  ink-3: "#858E9C"
  border: "rgba(242, 240, 235, 0.08)"
  border-strong: "rgba(242, 240, 235, 0.16)"
  accent: "#E8643C"
  accent-hover: "#F2764F"
  accent-ink: "#F27B57"
  accent-on: "#140B08"
  ok: "#4ADE80"
  err: "#F87171"
  warn: "#FBBF24"
  scrim: "rgba(8, 10, 13, 0.78)"
typography:
  recipient-lg:
    fontFamily: "Golos Text, Segoe UI, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 600
    lineHeight: 1.25
    letterSpacing: "-0.015em"
  recipient:
    fontFamily: "Golos Text, Segoe UI, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 600
    lineHeight: 1.25
    letterSpacing: "-0.015em"
  title:
    fontFamily: "Golos Text, Segoe UI, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: "-0.015em"
  body:
    fontFamily: "Golos Text, Segoe UI, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.45
  control:
    fontFamily: "Golos Text, Segoe UI, system-ui, sans-serif"
    fontSize: "12.5px"
    fontWeight: 500
    lineHeight: 1.35
  label:
    fontFamily: "Golos Text, Segoe UI, system-ui, sans-serif"
    fontSize: "11.5px"
    fontWeight: 500
    lineHeight: 1.35
  mono:
    fontFamily: "JetBrains Mono, Cascadia Mono, ui-monospace, monospace"
    fontSize: "11px"
    fontWeight: 400
    lineHeight: 1.5
  avatar-sm:
    fontFamily: "Golos Text, Segoe UI, system-ui, sans-serif"
    fontSize: "10px"
    fontWeight: 600
    lineHeight: 1
rounded:
  shell: "12px"
  panel: "10px"
  control: "8px"
  item: "6px"
spacing:
  xs: "4px"
  sm: "6px"
  base: "8px"
  md: "12px"
  lg: "16px"
  xl: "20px"
components:
  select-recipient:
    backgroundColor: "{colors.bg-surface}"
    textColor: "{colors.ink}"
    typography: "{typography.recipient}"
    rounded: "{rounded.control}"
    padding: "0 10px 0 6px"
    height: "36px"
  select-sender:
    backgroundColor: "{colors.bg-surface}"
    textColor: "{colors.ink}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    padding: "0 8px 0 10px"
    height: "28px"
  input-field:
    backgroundColor: "{colors.bg-input}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0 10px"
    height: "34px"
  button-action:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.accent-on}"
    typography: "{typography.control}"
    rounded: "{rounded.control}"
    padding: "0 14px"
    height: "32px"
  chip:
    backgroundColor: "{colors.bg-surface}"
    textColor: "{colors.ink-2}"
    rounded: "{rounded.control}"
    size: "28px"
  theme-chip:
    backgroundColor: "{colors.bg-surface}"
    textColor: "{colors.ink-2}"
    typography: "{typography.control}"
    rounded: "{rounded.item}"
    padding: "0 10px 0 8px"
    height: "28px"
---

## Overview

VoiceDrop is a Studio Mastering desktop utility for sending files to Telegram:
an unmistakable recipient deck with a monogram avatar at the top, a recessed
24-bar acoustic waveform drop chamber in the center, and a scannable icon-led
activity feed below. Every control uses familiar desktop affordances, 1px
structural hairlines, nested radii, and crisp tactile feedback (`scale(0.97)`
on press, origin-aware menus).

The signature moment is acoustic drop & transmission: dragging files over the
window lights the 24-bar waveform in terracotta-amber, confirms the exact target
chat inline (`Release to send` / `to <Recipient>`), and animates truthfully
while FFmpeg converts and Telethon uploads before settling an icon-led row
with its tabular Telegram message `#id`.

## Colors

Four Studio Mastering themes ship (preserving existing config theme IDs);
`gruvbox-dark` (Studio Dark) is the default, and `system` follows the OS
light/dark preference (`Studio Dark` / `Studio Light`).

| role | Studio Dark (`gruvbox-dark`) | Studio Light (`gruvbox-light`) | Paper (`paper`) | Graphite (`slate`) |
|---|---|---|---|---|
| canvas | #0D0F12 | #E6E3DC | #17191D | #13171E |
| shell | #15181C | #F9F8F5 | #F5F2EB | #1B212C |
| surface | #1B1F25 | #F1EFEA | #ECE8DE | #222936 |
| ink | #F2F0EB | #16181C | #151618 | #EEF2F7 |
| secondary ink | #A3AAB5 | #525864 | #555149 | #A8B4C7 |
| tertiary ink | #858E9C | #616874 | #635E55 | #8C9AB0 |
| accent | #E8643C | #C2431E | #B9351F | #5CC4DF |
| accent ink | #F27B57 | #B53B17 | #A62D19 | #7FD3EA |
| success | #4ADE80 | #157A3B | #186A45 | #6EE7B7 |
| danger | #F87171 | #B91C1C | #AE241C | #FCA5A5 |
| warning | #FBBF24 | #965604 | #8C5205 | #FCD34D |

Every text/surface/accent combination meets WCAG AA (`>= 4.5:1`). Status never
relies on colour alone: every row pairs an explicit media/state icon with
`voice #id`, `circle #id`, `document #id`, or the full error reason.

## Typography

Two self-hosted offline `.woff2` families (`ui/fonts/`, full Cyrillic + Latin +
Latin-ext, zero network requests):

- **Golos Text** (`400..700`): brand wordmark, recipient display (`15px–16px`),
  headings (`14px`), body & controls (`12.5px–13px`), sentence-case labels (`11.5px`).
- **JetBrains Mono** (`400..600`): strictly for codes, message IDs, counts,
  `api_id` / `api_hash`, diagnostics output, and `tabular-nums`.

Sentence case is used everywhere; no tracked ALL-CAPS micro-labels.

## Layout & Shapes

- One fluid studio chassis (`border-radius: 12px`) inset `6px` inside the
  frameless canvas (`4px` when short, `8px` when roomy).
- Nested radius ladder: `12px` shell → `10px` drop chamber, menus & modal cards
  → `8px` inputs, combobox buttons & chips → `6px` menu options & theme swatches.
- 4px spacing grid throughout.
- Responsive from `340×260` (compact single-row drop bar, 1-line banner, zero
  footer clipping) through `480×420` (default) to `700px+` (roomy 3-column
  activity feed).

## Motion & Micro-interactions

- Custom easing curves: `--ease-out: cubic-bezier(0.23, 1, 0.32, 1)` and
  `--ease-in-out: cubic-bezier(0.77, 0, 0.175, 1)`. Never `transition: all`,
  never `ease-in`, never `scale(0)`.
- Press feedback: `transform: scale(0.97)` on `:active` (120ms `--ease-out`).
- Origin-aware dropdowns: `.select-menu` opens from `top left` below or
  `bottom left` above via `@starting-style`. Modals open from `center`.
- Hover transitions are gated behind `@media (hover: hover) and (pointer: fine)`.
- `@media (prefers-reduced-motion: reduce)` stops all animations and transforms.

## Components

- **Brand titlebar** (`32px`, `data-tauri-drag-region`): 3-bar acoustic geometric
  mark + `VoiceDrop` wordmark (`translate="no"`) + SVG minimize/close controls.
- **Recipient combobox** (`36px` / `42px` roomy): deterministic 2-letter
  monogram avatar (or bookmark icon for Saved Messages), recipient display name,
  muted mono `@handle`, rotating chevron, origin-aware searchable popover with
  selected checkmark.
- **Account strip** (`28px` controls): sender combobox, `+` add account, and
  `−` remove account with inline 3.2s two-click confirmation (`Remove?`).
- **Acoustic drop chamber**: recessed tonal surface (`#1B1F25`), 24-bar geometric
  waveform SVG, sentence-case prompt, 3 icon-led media routing hints (`Audio as
  voice`, `Video as circle`, `Other as file`), and `Choose files…` button.
- **Activity feed**: fixed `16px` icon column (`voice`/`circle`/`document`/
  `pending`/`error`), filename, destination, tabular mono status/ID, and full
  wrapping error rows with `Retry failed` action.
- **Footer**: clickable live runtime health indicator (`Ready` / `FFmpeg missing`
  / `Add API keys` / `Runtime error`) left, `Settings` button right.

## Do's and Don'ts

- Do keep the recipient row and monogram immediately scannable at the top.
- Do keep monospace for IDs, handles, API keys, and diagnostic paths only.
- Do guard destructive account removal with inline confirmation.
- Don't add gradients, colored glows, glass blur, emoji icons, or nested card shadows.
- Don't use `innerHTML` or external network assets; keep CSP `default-src 'self'`.
