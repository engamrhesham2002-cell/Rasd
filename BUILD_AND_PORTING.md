# Building, Packaging & Porting Rasd (راصد) — Phase 7

This document covers building, testing, packaging and porting **Rasd v0.46.5**
(Rust + Tauri v2 + React 19 + SQLite WAL). All desktop-only features
(System Tray, Google Workspace Hub child webviews, in-place GitHub updater)
are gated at compile time and degrade honestly on other targets.

---

## 1. Project layout

| Path | Purpose |
| --- | --- |
| `src/` | React 19 UI (Zustand stores, feature views, `lib/bridge.ts` single IPC gateway) |
| `crates/rasd-core/` | Pure Rust core: SQLite, project index, relations, CAD/print metadata, Daily Quest, ICS parser, Google OAuth/Tasks/Calendar engine, GitHub updater engine, config/paths |
| `crates/rasd-platform/` | OS abstraction traits (Win32/process/env/autostart); no Win32 imports in `rasd-core` |
| `src-tauri/` | Tauri v2 desktop shell: commands, tray, close interception, Google Hub child webviews, Windows-only process spawning |
| `src-tauri/tauri.conf.json` | Base Tauri config |
| `src-tauri/tauri.windows.conf.json` | Windows bundle override: **NSIS only** + NSIS installer settings/hooks |
| `src-tauri/tauri.linux.conf.json` | Linux bundle override: `deb` + `appimage` |
| `src-tauri/installer-hooks.nsh` | NSIS `POSTUNINSTALL` hook: wires the uninstaller's "Delete the application data" checkbox to Rasd's real `APP_DATA_DIR` (`%LOCALAPPDATA%\Rasd\.rasd_data`); never touches LOG |
| `scripts/finalize-installer.mjs` | Copies the built NSIS installer to the stable release name `RasdSetup.exe` and prints its SHA-256 |

---

## 2. Prerequisites

### Common
- **Rust** (stable, current) with `cargo` on `PATH`
- **Node.js 20+** and `npm`
- **Tauri CLI v2**: `npm install` installs `@tauri-apps/cli` locally. Use `npm run tauri -- <args>` or `npx tauri <args>` (e.g. `npx tauri build --debug`). A global `cargo tauri` works too if `cargo-tauri` is installed with `cargo install tauri-cli`, but it is not required.

### Windows 10/11 (x64)
- **Microsoft Edge WebView2 Runtime** (preinstalled on Windows 10/11)
- **NSIS** and **NSIS plugins** are downloaded automatically by the Tauri v2 bundler on first build (requires network access once); the NSIS toolchain is cached under the Tauri CLI cache.
- Visual Studio Build Tools / MSVC linker (`x86_64-pc-windows-msvc` target)

### Linux (x64)
- Debian/Ubuntu:
  ```bash
  sudo apt update
  sudo apt install -y build-essential curl wget file libssl-dev \
    libgtk-3-dev libwebkit2gtk-4.1-dev libayatana-appindicator3-dev \
    librsvg2-dev libxdo-dev patchelf
  ```
- Fedora:
  ```bash
  sudo dnf install -y webkit2gtk4.1-devel gtk3-devel libappindicator-gtk3-devel \
    librsvg2-devel openssl-devel libxdo-devel patchelf
  ```

### Android (porting)
- Android Studio + SDK (platform + build-tools) and NDK
- JDK 17
- Environment: `ANDROID_HOME`, `NDK_HOME`, `JAVA_HOME`
- Rust Android targets:
  ```bash
  rustup target add aarch64-linux-android armv7-linux-androideabi i686-linux-android x86_64-linux-android
  ```

---

## 3. Install & verify (all platforms)

```bash
npm install
npm run build          # TypeScript check + Vite production build
cargo test --workspace # Rust core, platform and Tauri unit tests
```

> ⚠️ **Never touch real user data during tests.** Run any local test launch with
> `RASD_TEST_HOME` pointed at a temporary folder, e.g. PowerShell:
> `$env:RASD_TEST_HOME = "$env:TEMP\rasd-test-home"`.
> `RASD_TEST_HOME` also skips first-launch onboarding. Real data lives under
> `APP_DATA_DIR` (`%LOCALAPPDATA%\Rasd\.rasd_data` on Windows) and LOG (default
> `F:\my log`, configurable). Installer/uninstaller code never writes to or
> deletes anything under LOG.

---

## 4. Windows packaging (NSIS → `RasdSetup.exe`)

### Release build

```powershell
npm run build:win
# equivalent to:
#   npm run tauri -- build
#   node scripts/finalize-installer.mjs
```

`tauri.windows.conf.json` pins Windows bundle targets to **NSIS** only and
configures:
- `installMode: "currentUser"` → installs to `%LOCALAPPDATA%\Rasd`, no admin prompt
- installer/uninstaller icon `icons/icon.ico`, LZMA compression, Start Menu folder `Rasd`
- `installerHooks: "installer-hooks.nsh"`

Outputs (Cargo workspace target directory at the project root):
- `target/release/bundle/nsis/Rasd_0.46.5_x64-setup.exe` (Tauri output)
- `target/release/bundle/nsis/RasdSetup.exe` (stable release name, printed with size + SHA-256)

### Debug build (fast verification)

```powershell
npm run build:win:debug
# or:
npm run tauri -- build --debug
node scripts/finalize-installer.mjs --debug
```

Outputs (verified):
- `target/debug/bundle/nsis/RasdSetup.exe` (~12.7 MB)

`scripts/finalize-installer.mjs` checks both `target/<profile>/bundle/nsis`
and `src-tauri/target/<profile>/bundle/nsis`, so it works regardless of where
the workspace places Cargo's target directory.

### Uninstaller behavior (`src-tauri/installer-hooks.nsh`)
- The Tauri v2 uninstaller confirmation page shows its standard
  **“Delete the application data”** checkbox (unchecked by default = **keep**).
- **Checked** (or uninstaller launched with `/DELETEAPPDATA`) → the
  `NSIS_HOOK_POSTUNINSTALL` hook removes Rasd's real data folders:
  - `%LOCALAPPDATA%\Rasd\.rasd_data` (settings, quests, backups, caches)
  - `%LOCALAPPDATA%\Rasd\google_web_profile` (Google Workspace Hub sign-in profile)
  - `RMDir` of `%LOCALAPPDATA%\Rasd` is non-recursive and only removes it if empty.
- **Unchecked** (default interactive or silent uninstall) → all Rasd data is kept
  for a future reinstall.
- **In-place updates** (`/UPDATE`) never remove data (guard in the hook).
- The hook runs in `POSTUNINSTALL`, after the app process has been checked and
  stopped, so it never deletes files underneath a running Rasd instance.
- **The LOG folder and all project files are never touched by the installer or uninstaller.**

### Publishing a release for the auto-updater
1. Bump `version` in `src-tauri/tauri.conf.json`, `src-tauri/Cargo.toml`, `crates/rasd-core/Cargo.toml` (`APP_VERSION`) and `package.json`.
2. Build with `npm run build:win`.
3. Create a GitHub Release tagged `vX.Y.Z` under `engamrhesham2002-cell/Rasd` and upload
   `RasdSetup.exe` (or `*setup.exe`).
4. GitHub automatically stores a `sha256:` digest for uploaded release assets. The
   updater requires a valid `digest` and a download URL starting with
   `https://github.com/engamrhesham2002-cell/Rasd/releases/download/<tag>/`. Releases
   without a verified digest are shown as having no installable asset (no unverified
   installer is ever downloaded).
5. The app checks `https://api.github.com/repos/engamrhesham2002-cell/Rasd/releases/latest`
   2 seconds after unlock, supports 24-hour snooze (`updates_snooze_until` in
   `app_settings`), validates SHA-256 after download, and installs either immediately
   (`run_update.bat`) or on next launch (`pending.json` under `APP_DATA_DIR/updates`).

---

## 5. Linux packaging

```bash
npm run build
npm run tauri -- build
# or: npx tauri build
```

`tauri.linux.conf.json` sets bundle targets to `deb` + `appimage`.

Outputs:
- `target/release/bundle/deb/*.deb`
- `target/release/bundle/appimage/*.AppImage`

Notes:
- The **System Tray** requires a desktop with StatusNotifier/AppIndicator support (`libayatana-appindicator3`).
- The **Google Workspace Hub** embeds child webviews through WebKitGTK; if embedding fails at runtime the hub page shows an honest fallback with “Open in browser”.
- The **in-place GitHub updater download/install** is Windows-only: on Linux/macOS/Android the check/release notes still work, while download/install returns a clear “Windows only” error and the UI shows it honestly.
- The Windows-only process-spawn modules are `#[cfg(windows)]`-gated; `rasd-core` contains no Win32 imports.

---

## 6. Android porting

Tauri v2 mobile:

```bash
npm install
npm run build
npm run tauri -- android init      # generates src-tauri/gen/android (first time only)
npm run tauri -- android build --apk
# or for live-device debugging:
npm run tauri -- android dev
```

(`npx tauri android …` is equivalent; `cargo tauri android …` works if the global `cargo-tauri` CLI is installed.)

Notes:
- A generated Android project (`src-tauri/gen/android`) is required before `android build`; `android init` creates it from `tauri.conf.json` (identifier `com.rasd.app`).
- `APP_DATA_DIR` resolves to `/data/data/com.rasd.app/files/.rasd_data` on Android; no Windows paths are compiled into `rasd-core` on that target.
- Code paths that shell out to Windows tools or rely on Windows-only APIs are gated; desktop-only UI surfaces (System Tray, Google Workspace Hub child webviews, installer self-update) fall back with clear in-UI messages instead of crashing.
- Ensure `ANDROID_HOME`, `NDK_HOME`, and `JAVA_HOME` are set and the four Rust Android targets above are installed.

---

## 7. Architecture & phase-7 feature map

### Daily Quest HUD + Drawer
- Top chrome HUD strip (`src/features/quest-hud/QuestHudStrip.tsx`): `⚡ مهام اليوم [done/total]`, inline quick check-off tasks, live calendar ticker (`🔴 جاري الآن` / `📅 التالي HH:MM`), `SQLite WAL · Offline Ready`, `إدارة المهام`.
- Left slide-over drawer (`QuestDrawer.tsx`): `DAILY_QUEST // HUD`, count badge, XP bar (`done*25 / total*25`), quick-add with project dropdown + urgent flag, today's schedule (up to 5 events, refresh, Open Calendar), checklist with per-task toggle/delete, `مسح المكتمل`.
- Backend: `src-tauri/src/commands/quest_cmd.rs` + `quest_service.rs`; background thread refreshes ICS cache every 5 minutes (min 60 s error retry), Google every 60 s, automatic next-day rollover; emits `rasd://quest-updated`.

### Sync modes (Settings → Profile & Quest Sync, `sync_mode`)
1. **Local (`local`)**: `APP_DATA_DIR/daily_quests.json` + automatic next-day rollover.
2. **ICS (`ics`)**: pure-Rust RFC 5545 parser (`crates/rasd-core/src/quest.rs`: line unfolding, TZID + Windows aliases, UTC/all-day, `RRULE` DAILY/WEEKLY/MONTHLY/YEARLY with INTERVAL/UNTIL/COUNT/BYDAY, EXDATE) + `calendar_ics_cache.json` (5-minute freshness, 60-second error retry) + 1-click Google Calendar Settings.
3. **Google OAuth (`google_oauth`)**: loopback OAuth2 PKCE S256 (`127.0.0.1:<ephemeral>/callback`), credentials in `APP_DATA_DIR/google_oauth_client.json` (manual Client ID/Secret or `credentials.json` import), tokens in `google_oauth_tokens.json` with auto-refresh; 60 s two-way sync with Calendar API v3 + Tasks API v1; 4 guided Google Cloud setup buttons; connected status `🟢 متصل بحساب Google (<email>)`, Sync Now and Disconnect.

### Google Workspace Hub
- `src-tauri/src/google_hub.rs` creates Tauri v2 child webviews for
  `https://calendar.google.com/calendar/u/0/r` and `https://keep.google.com/`
  using persistent profile `%LOCALAPPDATA%\Rasd\google_web_profile`.
- Bounds are synced on resize/tab switch; webviews are hidden (not destroyed) when switching tabs or when any modal/drawer overlays them.
- Toolbar (`src/features/google-hub/GoogleHubPage.tsx`): Back, Calendar/Keep switcher, `🔍 البحث في البرنامج`, `↗ فتح في المتصفح`, `🔄 إعادة تحميل`.
- Non-desktop/browser fallback shows a clear message and external-open buttons. Bookmark links to Google Calendar / Keep open inside the hub in the desktop app.

### Tray & close flow
- Desktop tray (`src-tauri/src/tray.rs`): `Rasd — رصد (يعمل في الخلفية)` with `فتح راصد — Open Rasd` and `إغلاق تام — Exit`; left-click restores the main window.
- Main-window close is intercepted (`src-tauri/src/lib.rs`): emits `rasd://close-requested` with active busy tasks (`print`, `scan`, `update`, `export`, `import`) and shows `CloseModal.tsx` with `⬇ تصغير في التراي (خلفية)`, `✕ إغلاق تام`, `إلغاء`.
- Full exit performs clean teardown (`src-tauri/src/shutdown.rs`): cancels downloads/sync jobs, stops watchers, removes hotkey, tears down webviews and tray.

### Onboarding & profile
- First real launch asks `أهلاً بك في راصد — اسمك إيه؟` (skipped when `RASD_TEST_HOME` is set or `user_name_onboarded` is true).
- Bottom telemetry bar shows a clickable `👤 <name>` chip to edit the name anytime.

---

## 8. Verification checklist

```powershell
# Frontend typecheck + production bundle
npm run build

# Rust workspace tests
cargo test --workspace

# Windows NSIS debug installer (verified)
npm run build:win:debug
# or step by step:
#   npm run tauri -- build --debug
#   node scripts/finalize-installer.mjs --debug
```

Manual smoke checklist for the desktop build:
- First launch onboarding (and skip when `RASD_TEST_HOME` is set); edit name from footer chip.
- HUD strip tasks/XP + `إدارة المهام` drawer; quick add with project + urgent; clear completed.
- Settings → Profile & Quest Sync: local mode add/toggle/rollover; ICS URL save/refresh and Google Calendar Settings button; Google OAuth save/import credentials, connect flow, status/sync/disconnect, 4 Cloud setup buttons.
- Bookmarks bar Google Calendar/Keep link opens Google Workspace Hub child webview; toolbar Back/switcher/search/open-in-browser/reload; bounds track window resize; fallback in plain browser preview.
- Close button shows tray/exit modal; hiding goes to tray; tray `Open` restores; `Exit` fully tears down.
- Window → Tray → right-click tray menu; updater check (manual + 2 s after unlock), snooze, next-launch and now flows (requires a GitHub release with verified SHA-256 asset).
- Uninstaller confirmation page: leaving “Delete the application data” unchecked keeps `APP_DATA_DIR` + `google_web_profile`; checking it removes both; LOG untouched.
