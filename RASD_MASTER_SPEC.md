# RASD (رصد) — MASTER ARCHITECTURE, STITCH DESIGN SYSTEM & MIGRATION SPEC
# Target: Python v0.46.5 -> Rust + Tauri v2 + React 19 + TypeScript + Tailwind CSS

## 1. Mission & Non-Negotiable Rules
You are building the production Rust + Modern WebUI rewrite of **Rasd (رصد)** — an offline-first Technical Office & Engineering Project Command Center.
You MUST achieve **100% functional parity** with Python Rasd v0.46.5 AND **100% visual & interaction fidelity** with the user's Google Stitch designs in `stitch_refs/` (`rasd_design_system.md` + all 7 screen exports).

### STRICT EXECUTION RULES (ZERO GUESSING, ZERO SHORTCUTS):
1. **Zero Feature Omission:** Never leave `TODO`, `unimplemented!()`, mocked arrays, or dead UI buttons. Every feature from Python v0.46.5 AND every interaction from `stitch_refs/` must work end-to-end against real local files and SQLite.
2. **100% Data Compatibility with Python v0.46.5:** Existing users upgrading from Python v0.46.5 MUST seamlessly keep ALL data (`.office_index.db`, `config.json`, PBKDF2 password hash, tags, specialties, favorites, relation trees, project covers, recycle bin, bookmarks, daily quests, Google OAuth credentials/tokens, custom Log path).
3. **Strict `Log` Folder Purity:** NEVER write any DB, cache, log, `.tasks`, or internal metadata file inside the user's `Log` project folders. ALL internal data lives strictly inside `APP_DATA_DIR`.
4. **Cross-Platform First (Windows 10/11 now -> Linux, macOS & Android ready):**
   - ALL business logic, SQLite, indexing, search, CAD `f64` engine, Excel parsing, archives, backup, ICS/Google OAuth sync, layout math, and 4-tier Spatial Log Map engine MUST live inside **100% OS-agnostic** `crates/rasd-core` (**ZERO** `windows`, `winapi`, or `std::os::windows` imports allowed in `rasd-core`).
   - ALL OS-specific calls MUST sit behind Rust traits in `crates/rasd-platform` (`windows.rs`, `unix.rs`, `android.rs`).
5. **Native Replacements for Legacy External Hacks:**
   - **Search:** Native Rust instant search engine (SQLite FTS5 + tag index + multi-mode filter) — NO `Everything.exe`.
   - **Video:** Native HTML5 `<video>` streamed via custom Tauri protocol `rasd-media://` with HTTP `Range` (`206 Partial Content`) — NO `libvlc.dll` (graceful poster + external player fallback for unsupported codecs like MKV/AVI/WMV).
   - **Google Calendar & Keep:** **Tauri v2 Multi-Webview** child webviews with persistent profile dir — NO Win32 Edge clipping hacks.
6. **Zero-Freeze Concurrency & Safety:** Run indexing, CAD parsing/conversion, PDF rendering, archive inspection, backup zipping, and printing on background threads/async pools with cancellation tokens, process-tree cleanup, Zip-Slip protection, and atomic file writes (`.part.<pid>` -> rename).

---

## 2. Exact Stitch Design System ("RASD Modern Engineering Pro")
Source of truth: `stitch_refs/rasd_design_system.md` and the 7 screen `code.html` files.

### Visual Identity & Shell Aesthetic
- **Omarchy / Hyprland Tiling Desktop Aesthetic** blended with **Linear / Raycast / Arc Browser** precision:
  - Background canvas uses subtle 32×32px tactical grid (`.omarchy-grid-bg`: `linear-gradient` lines in `rgba(30, 41, 59, 0.25)`).
  - Tiled workspace windows sit on `surface-container` with crisp 1px `outline` borders (`#1E293B`), and the active focal window uses a crisp 1px `secondary` border (`#06B6D4`).
  - Each tiled pane features a compact terminal titlebar (`● root@rasd:~/...$ <cmd>` + `OMARCHY // HYPRLAND` / `OFFLINE-FIRST` mono badges).
  - No heavy drop shadows or web-page scrolling bloat; rely on tonal surface stepping + crisp 1px borders.
- **Iconic 2-Color Pixel-Block `RASD` SVG Wordmark:**
  - Always use the exact 4-path SVG (`viewBox="0 0 260 72"`): `R` & `S` filled with theme `c1` (Secondary/Cyan), `A` & `D` filled with theme `c2` (Primary/Emerald) — dynamically updating on theme switch.
- **Typography (Bundled Locally for 100% Offline-First):**
  - Display / Headline / Body / Labels: **`IBM Plex Sans Arabic`** (`400, 500, 600, 700`).
  - Monospace (paths, versions, shortcuts, tabular KPIs): **`JetBrains Mono`** (`400, 500, 600, 700`) with `dir="ltr"` and `tabular-nums`.
  - Icons: **`Material Symbols Outlined`** (bundled locally `.woff2` so icons work 100% offline!).
  - Exact type scale: `display-md` (28/36/700), `headline-lg` (22/30/700), `headline-md` (18/26/600), `title-md` (15/22/600), `body-md` (13/20/400), `label-lg` (13/18/500), `label-md` (12/16/500), `label-sm` (11/14/500), `mono-md` (12/16/500), `mono-sm` (11/14/400).
- **Spacing, Radii & Motion:**
  - Strict 4px/8px grid: `gutter-xs: 4px`, `gutter-sm: 8px`, `gutter-md: 12px`, `gutter-lg: 16px`, `gutter-xl: 24px`, `section: 32px`, `page-margin: 24px`.
  - Radii: `sm: 6px`, `DEFAULT: 8px`, `md: 12px`, `lg: 16px`, `full: 9999px`.
  - Motion: `state-change: 120ms ease-out`, `surface-enter: 200ms cubic-bezier(0.2, 0, 0, 1)`. Zero decorative pulsing.
- **RTL/LTR First:** Arabic default (`dir="rtl"`), live instant switch to English (`dir="ltr"`). Use Tailwind logical utilities (`ps-`, `pe-`, `ms-`, `me-`, `start-`, `end-`).

### Color Tokens & Live Theme Engine (All Mapped to CSS Custom Properties on `:root`)
Default Base Tokens (`RASD Cyber` · Dark):
- `surface`: `#0B0F14` | `surface-container-low`: `#0E131A` | `surface-container`: `#111720` | `surface-container-high`: `#161E29` | `surface-container-highest`: `#1D2735`
- `on-surface`: `#EEF1F8` | `on-surface-variant`: `#94A3B8` | `outline`: `#1E293B` | `outline-variant`: `#2B394D`
- `primary`: `#10B981`, `on-primary`: `#002113`, `primary-container`: `#003824`, `on-primary-container`: `#6FFBBE`
- `secondary`: `#06B6D4`, `on-secondary`: `#001F26`, `secondary-container`: `#003640`, `on-secondary-container`: `#ACEDFF`
- `error`: `#FF5449` | `warning`: `#F59E0B` | `success`: `#10B981`

**Built-in Theme Presets (Dark & Light Base Modes + Custom Accent Picker):**
1. **5 Omarchy Dual-Tone Themes** (each supporting both `Dark` & `Light` base modes):
   - `rasd-cyber` (Default): Cyan `#06B6D4` + Emerald `#10B981`
   - `tokyo-night`: Blue `#3B82F6` + Violet `#A855F7`
   - `nordic-frost`: Sky `#38BDF8` + Mint `#2DD4BF`
   - `gruvbox-forge`: Amber `#F59E0B` + Coral `#F97316`
   - `rose-pine`: Rose `#F43F5E` + Gold `#EAB308`
2. **Legacy Classic Matrix (`matrix`):** `#070A0E` Void + `#00FF66` Matrix Green + `#00E5FF` Cyan (for v0.46.5 users who love pure Matrix mode), plus custom accent color picker with automatic luminance contrast clamping (`readableAccent`).

---

## 3. Exact Monorepo & Cargo Workspace Structure
```text
rasd-rust/
├── RASD_MASTER_SPEC.md
├── stitch_refs/                     # Copied Google Stitch reference folder
├── Cargo.toml                       # members = ["crates/rasd-core", "crates/rasd-platform", "src-tauri"]
├── crates/
│   ├── rasd-core/                   # 100% OS-agnostic pure Rust core (ZERO Windows imports)
│   │   └── src/
│   │       ├── lib.rs, config.rs, security.rs, projects.rs, indexer.rs, file_ops.rs, tags.rs
│   │       ├── db/mod.rs            # Exact v0.46.5 24-table SQLite WAL schema + files_fts
│   │       ├── search.rs            # Instant multi-mode search + saved searches + history
│   │       ├── miller_layout.rs     # Strata sliding Miller layout (configurable 3–6 cols + zero-jitter)
│   │       ├── log_map.rs           # 4-Tier Nested Spatial Log Map (Districts->Sectors->Blocks->Sub-Blocks->Files)
│   │       ├── excel.rs             # calamine (.xlsx/.xlsm/.xls/.xlsb) + csv with merges & widths
│   │       ├── archive.rs           # zip/tar/flate2/sevenz-rust + Zip-Slip guard
│   │       ├── cad/                 # converter.rs, parser.rs (f64 + instancing + LOD + OSNAP), export.rs (Vector PDF/PNG), markups.rs, cache.rs
│   │       ├── relations.rs         # Multi-tree mindmap CRUD + atomic JSON snapshots in relations_backup/
│   │       ├── sync_ops.rs          # Selective 3-state ZIP export & 4-mode smart import
│   │       ├── quest.rs             # DailyQuestStore (project-tagged tasks) + RFC 5545 ICS parser
│   │       ├── google_sync.rs       # OAuth2 PKCE Loopback + Calendar API v3 + Tasks API v1
│   │       ├── print_core.rs        # Arabic/Latin page ranges, N-up, margins, options
│   │       ├── resource_policy.rs   # Adaptive eco/balanced/performance policy
│   │       └── updater.rs           # GitHub Releases API + SHA-256 verification
│   └── rasd-platform/               # Platform Abstraction Layer
│       └── src/
│           ├── lib.rs               # PlatformServices trait + current_platform()
│           ├── windows.rs           # #[cfg(target_os = "windows")] Win32 / GDI32 / Office COM / WH_KEYBOARD_LL
│           ├── unix.rs              # #[cfg(any(target_os = "linux", target_os = "macos"))] CUPS / LibreOffice / sysinfo / xdg-open
│           └── android.rs           # #[cfg(target_os = "android")] Mobile storage & graceful desktop-only adapters
├── src-tauri/                       # Thin Tauri v2 shell (#[cfg_attr(mobile, tauri::mobile_entry_point)])
│   └── src/
│       ├── main.rs, lib.rs, state.rs, protocols.rs (rasd-media:// + rasd-thumb://)
│       ├── commands/                # Thin #[tauri::command] adapters per domain
│       ├── google_hub.rs            # Tauri v2 Multi-Webview (Calendar & Keep)
│       ├── cad_window.rs            # Standalone taskbar CAD window manager (deduped per file)
│       └── tray.rs                  # #[cfg(desktop)] System Tray
└── src/                             # React 19 + TypeScript + Tailwind CSS + Vite + Zustand
    ├── assets/fonts/                # Offline IBM Plex Sans Arabic, JetBrains Mono, Material Symbols Outlined
    ├── lib/                         # bridge.ts (SINGLE IPC gateway), types.ts, theme.ts, i18n.ts
    ├── stores/                      # app, workspaces (WS 1..5 + tabs), explorer, preview, cad, quest, settings
    ├── components/                  # RasdLogoSvg, Titlebar, TabBar, BookmarksBar, QuestHudStrip, QuestDrawer, CommandPalette, Modals, ContextMenu
    └── features/                    # welcome, home, explorer, search, preview, excel, video, archive, cad, log-map, relations, print, sync, google-hub, settings