---
name: "RASD Modern Engineering Pro"
description: "Dark-first, Arabic-first (RTL) desktop command center design system blending Linear and Raycast precision with subtle terminal heritage."
---

## Overview

RASD (راصد) is an offline-first Technical Office and Engineering Project Command Center built for civil, architectural, and landscaping engineers on Windows 11. The design system upgrades a retro-terminal utility into a refined **Modern Engineering Pro** desktop aesthetic—inspired by Linear, Raycast, and Arc Browser.

The interface is **Arabic-first (`dir="rtl"`)**, paired with crisp technical English and monospace labels for terminal paths (`root@rasd:~/Project_Name`), version strings, and tabular metrics. Every surface prioritizes clarity, low eye strain during long CAD/office sessions, and zero visual clutter.

## Colors

The palette anchors on deep slate charcoal (`#0B0F14`) and elevated card surfaces (`#111720`) separated by crisp 1px borders (`#1E293B`). Emerald green (`#10B981`) drives primary actions and active system states, while cyan (`#06B6D4`) highlights technical paths, sync badges, and secondary telemetry.

- **Surface & Elevation:** Deep charcoal ground (`#0B0F14`) steps outward to `#111720` cards and `#161E29` hover/active states, framed by `#1E293B` 1px borders.
- **Primary (Emerald `#10B981`):** Reserved for primary CTAs (`+ مشروع جديد`), active tab indicators, and completion states, paired with deep `#002113` foreground text for high contrast.
- **Secondary (Cyan `#06B6D4`):** Reserved for technical metadata, terminal prompts, and active focus rings.

```yaml
colors:
  surface: "#0B0F14"
  surface-container-low: "#0E131A"
  surface-container: "#111720"
  surface-container-high: "#161E29"
  surface-container-highest: "#1D2735"
  on-surface: "#EEF1F8"
  on-surface-variant: "#94A3B8"
  outline: "#1E293B"
  outline-variant: "#2B394D"
  primary: "#10B981"
  on-primary: "#002113"
  primary-container: "#003824"
  on-primary-container: "#6FFBBE"
  secondary: "#06B6D4"
  on-secondary: "#001F26"
  secondary-container: "#003640"
  on-secondary-container: "#ACEDFF"
  error: "#FF5449"
  on-error: "#410002"
  warning: "#F59E0B"
  on-warning: "#1F1400"
  success: "#10B981"
  on-success: "#002113"
```

## Typography

**IBM Plex Sans Arabic** serves both `headline` and `body` roles to guarantee unified geometric-technical proportions across Arabic and Latin characters. **JetBrains Mono** serves the `mono` role for terminal paths, version numbers, keyboard shortcuts, and tabular KPI counts.

```yaml
typography:
  display-md:
    fontFamily: "IBM Plex Sans Arabic"
    fontSize: 28px
    fontWeight: 700
    lineHeight: 36px
    letterSpacing: -0.2px
  headline-lg:
    fontFamily: "IBM Plex Sans Arabic"
    fontSize: 22px
    fontWeight: 700
    lineHeight: 30px
    letterSpacing: -0.1px
  headline-md:
    fontFamily: "IBM Plex Sans Arabic"
    fontSize: 18px
    fontWeight: 600
    lineHeight: 26px
    letterSpacing: 0px
  title-md:
    fontFamily: "IBM Plex Sans Arabic"
    fontSize: 15px
    fontWeight: 600
    lineHeight: 22px
    letterSpacing: 0px
  body-md:
    fontFamily: "IBM Plex Sans Arabic"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 20px
    letterSpacing: 0px
  label-lg:
    fontFamily: "IBM Plex Sans Arabic"
    fontSize: 13px
    fontWeight: 500
    lineHeight: 18px
    letterSpacing: 0px
  label-md:
    fontFamily: "IBM Plex Sans Arabic"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 16px
    letterSpacing: 0px
  label-sm:
    fontFamily: "IBM Plex Sans Arabic"
    fontSize: 11px
    fontWeight: 500
    lineHeight: 14px
    letterSpacing: 0px
  mono-md:
    fontFamily: "JetBrains Mono"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 16px
    letterSpacing: 0px
  mono-sm:
    fontFamily: "JetBrains Mono"
    fontSize: 11px
    fontWeight: 400
    lineHeight: 14px
    letterSpacing: 0px
```

## Layout & Spacing

The desktop shell uses a full-bleed persistent top chrome (titlebar, browser-style tab strip, bookmarks bar, and daily quest HUD) above a centered, generous workspace canvas (`max-w-7xl` / `1280px` fluid container with `24px` horizontal padding). A strict `4px`/`8px` spacing grid keeps dense engineering controls aligned.

```yaml
spacing:
  gutter-xs: 4px
  gutter-sm: 8px
  gutter-md: 12px
  gutter-lg: 16px
  gutter-xl: 24px
  section: 32px
  page-margin: 24px
```

## Elevation & Depth

Hierarchy relies on **tonal surface stepping** and **crisp 1px outlines (`#1E293B`)** rather than heavy drop shadows or glassmorphic blur. Interactive cards brighten slightly on hover (`#161E29`) with a subtle `outline-variant` (`#2B394D`) border transition.

## Shapes

Compact, precision radii inspired by Linear and Arc Browser: `6px` (`sm`) for tab pills, badges, and utility buttons; `8px` (`DEFAULT`) for inputs and primary buttons; `12px` (`md`) for project cards and KPI containers.

```yaml
rounded:
  sm: 6px
  DEFAULT: 8px
  md: 12px
  lg: 16px
  full: 9999px
```

## Motion & Micro-interaction

Transitions are crisp and immediate (`120ms` ease-out) for hover, tab switches, and filter pills. Nothing loops or pulses decoratively.

```yaml
motion:
  state-change:
    duration: 120ms
    delay: 0ms
    timingFunction: ease-out
  surface-enter:
    duration: 200ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
```

## Voice & Content Strategy

- **Tone:** Direct, technical, and grounded in Egyptian/Arab engineering office practice.
- **RTL & Bilingual Pairing:** Arabic is the primary UI language for actions, project titles, and status labels (`المشاريع النشطة`, `+ مشروع جديد`). Technical paths (`root@rasd:~/...`), versions (`v0.46.5`), keyboard shortcuts, and counts use `JetBrains Mono` with `dir="ltr"` and `tabular-nums`.
- **Action Labels:** Verb-first, concise labels (`+ مشروع جديد`, `مجلد Log`, `مسار الحفظ`, `استيراد / تصدير`).

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Input Field** → `@components/input-field.html` — `input-field-text`, `input-field-icon`
- **Tabs** → `@components/tabs.html` — `tabs-horizontal`, `tabs-with-icon`
