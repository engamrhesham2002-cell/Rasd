# RASD — Technical Changelog

This file is the detailed engineering changelog for **RASD (رصد)** (`Rust + Tauri v2 + React 19`).  
It tracks exact code changes, file paths, symbol names, cache/schema version bumps, Win32 APIs, and verification results across releases for quick developer and agent reference.

> For user-friendly release notes, see [GitHub Releases](https://github.com/engamrhesham2002-cell/Rasd/releases).

---

## [1.1.0] - 2026-12-22

### Summary
Major functional and stability upgrade covering the interactive CAD Quantity Surveying (QS) engine, embedded/external raster images & company logos in Layouts, AutoCAD 1:1 table/text/viewport fidelity, sub-second explorer startup, folder tabs & tab pinning, native Browse pickers, `Reveal in Explorer` Unicode fix, Google Calendar/Keep in-place sign-in, preview/titlebar hang fix, and live theme-reactive Desktop/Start Menu/Pinned Taskbar icons without UAC prompts.

### Manifest & Installer Branding Bumps
- Bumped version `1.0.0 → 1.1.0` across:
  - `Cargo.toml` (`workspace.package.version`)
  - `package.json`
  - `src-tauri/tauri.conf.json`
  - `crates/rasd-core/src/config.rs`, `crates/rasd-core/src/quest.rs`
  - `crates/rasd-platform/src/windows.rs`
  - UI version fallbacks (`src/features/modals/AboutModal.tsx`, `src/features/welcome/WelcomeScreen.tsx`)
  - NSIS bitmaps: `src-tauri/windows/sidebar.bmp` (`DESKTOP // v1.1.0`) and `src-tauri/windows/header.bmp` (`v1.1.0 // SETUP`)

---

### 1. Interactive CAD Engine — Block QS, Select Similar & Auto-Legend
- **Data Model & Cache (`.rcad` v5 → v6)**:
  - `crates/rasd-core/src/cad/model.rs`, `crates/rasd-core/src/cad/cache.rs`: Added `CadBlockDef` (definition geometry + thumbnail rendering source) and `CadBlockInstance` (layer, world position, bbox, `ATTRIB` tags) and `CadEntity.block_inst`. Bumped `RCAD` binary cache version to `6`.
- **QS Engine (`crates/rasd-core/src/cad/qs.rs`)**:
  - `render_block_thumbnail_png` / `render_block_thumbnail_data_url` — renders vector block symbol previews.
  - `pick_block` — hit-tests inserted blocks on canvas (`PickBlockRequest` → `PickedBlockDto`).
  - `select_similar` — returns matching instances by block name (and optional layer filter) with world highlight rects (`SelectSimilarResult` / `BlockInstanceHighlightDto`).
  - `build_block_schedule` — aggregates block counts across whole drawing, visible layers, or Window-Crop bounds (`BlockScheduleResult` / `BlockScheduleRowDto`).
  - `match_drawing_legend` — detects existing legend tables/blocks in the drawing and maps legend descriptions to Model Space block quantities (`LegendMatchResult` / `LegendMatchDto`).
  - `export_qs_schedule` — exports schedule to **Excel (`.xlsx` via `rust_xlsxwriter = "0.79"` with embedded block thumbnails + `=SUM` formula)**, **PDF**, or **PNG**.
  - Added `rust_xlsxwriter = "0.79"` in `crates/rasd-core/Cargo.toml`.
- **IPC Commands (`src-tauri/src/commands/cad_cmd.rs`, `src/lib/bridge.ts`, `src/lib/types.ts`)**:
  - Registered 6 CAD QS/image commands: `cad_pick_block`, `cad_select_similar`, `cad_block_schedule`, `cad_match_legend`, `cad_export_qs_schedule`, `cad_space_images`.
- **Frontend UI**:
  - `src/features/cad/CadViewerPage.tsx`: Added `Select / QS` tool, live `Select Similar` pill/counter, highlight overlay, and schedule trigger.
  - `src/features/cad/CadQuantityScheduleModal.tsx` & `src/features/cad/cadQsTypes.ts`: Schedule modal with block preview column, inline-editable block name, layer, quantity, scope switcher, Auto-Legend match view, and `.xlsx` / `.pdf` / `.png` export actions.

---

### 2. Interactive CAD Engine — Raster Images, Company Logos & 1:1 Fidelity
- **Raster Images & Logos (Paper Space Layouts & Model Space)**:
  - `crates/rasd-core/src/cad/parser.rs`, `model.rs`, `qs.rs` (`space_images_dto`), `export.rs`, `pdf.rs`, `src/features/cad/cadBuffer.ts`, `cadRender.ts`:
    - Parsed DXF `IMAGEDEF`/`IMAGE` (external/relative paths) and `OLE2FRAME` (`310` hex embedded PNG/JPEG/BMP/DIB payloads).
    - Projected images through Paper Space `VIEWPORT` transforms and rendered them consistently in Canvas, PNG, and PDF exports.
- **`ACAD_TABLE` & Text Alignment Fidelity**:
  - `crates/rasd-core/src/cad/parser.rs`, `parser/helpers.rs`, `parser/primitives.rs`:
    - Sliced entity group-code pairs prior to `101 Embedded Object` / `1001 XDATA` so AutoCAD 2018+ `MTEXT` embedded `11`/`21` codes never skew horizontal text.
    - Added `process_acad_table` isolating transform codes strictly inside `100 AcDbBlockReference` subclass (fixing 11.8× stretch from `AcDbTable` margin group `41` and restoring all Legend table columns) with grid/cell fallback.
    - Fixed `TEXT` (`72`/`73`), `ATTRIB` (`72`/`74`), `MTEXT` (`71`) justification, mirrored-block `transform_text_basis`, and multiline `\P → \n` conversion.
    - Bumped viewport buffer format `v1 → v2` with Canvas/PNG/PDF parity.
- **Geometry & `HATCH` / `SOLID` / `ELLIPSE` Fixes**:
  - `crates/rasd-core/src/cad/parser/helpers.rs`, `primitives.rs`:
    - Fixed DXF `HATCH` polyline vs edge path flag (`92 & 2`) and complemented angles (`360° - angle`) for clockwise (`73 == 0`) circular & elliptic arcs.
    - Fixed `SOLID`/`TRACE` OCS transform (`comb.apply`) and `ELLIPSE` `-Z` extrusion mirroring.
- **Paper Space `VIEWPORT` Projection & Sheet Extents**:
  - `crates/rasd-core/src/cad/parser.rs`, `model.rs`, `cache.rs`:
    - Handled inactive layout viewports carrying `69 = 0` via geometric `is_paper_sheet` detection.
    - Added `twist_deg`, `target`, `view_center`, `is_paper_sheet` to `ViewportInfo`.
    - Indexed Model Space once with a temporary `rstar::RTree<EntityIndex>`, applied exact DCS + twist projection, emitted visible viewport borders, and computed Paper Space extents from the union of paper entities + active viewport `paper_bbox`es.
- **CAD UI**:
  - `src/features/cad/CadLayoutsSwitcher.tsx`: Changed popover anchor `end-0 → start-0` to prevent left-edge clipping in non-fullscreen windows.
  - `crates/rasd-core/src/cad/osnap.rs`, `mod.rs`: Updated snap handling and document API hooks for block/QS selection.

---

### 3. Explorer Performance, Tabs & Native File/Folder Pickers
- **Sub-Second Startup & Lock-Free Indexing**:
  - `crates/rasd-core/src/indexer.rs`, `src-tauri/src/commands/explorer_cmd.rs`, `src-tauri/src/commands/projects_cmd.rs`:
    - Split `scan_project` into lock-free `walk_project_files` (dropped per-file `canonicalize`) + atomic `apply_walked_project` so `state.db` lock is never held during disk walks.
    - Added thread-local walker buffers, `IN_FLIGHT_SCANS` deduplication, and `async` project commands.
  - `crates/rasd-core/src/tags.rs`, `crates/rasd-core/src/collections.rs`:
    - Added `tags::project_specialty_stats` eliminating redundant full directory enumeration in `get_explorer_overview`.
    - Replaced per-file `lookup_file_row` N+1 queries in `list_directory` with a single directory batch query.
    - Removed hot-path disk `exists()` / `canonicalize()` / `read_dir()` calls from `load_context`, `list_directory`, and `collect_project_folders_fast`.
  - `crates/rasd-core/src/db/mod.rs`:
    - Added 10 additive `CREATE INDEX IF NOT EXISTS` SQLite indexes (fully backward-compatible with Python `v0.46.5`): `idx_files_project_rel`, `idx_files_lower_path`, `idx_files_project_lower_path`, `idx_tags_lower_path`, `idx_folder_tags_project_tag`, `idx_favorites_project_kind`, `idx_activity_project_time`, `idx_activity_project_lower_path`, `idx_activity_project_action_time`, `idx_open_history_project_lower_path`, `idx_recycle_bin_project_deleted`, `idx_tasks_status_due_project`, `idx_tasks_project_status_due`.
  - `src/features/explorer/StrataExplorer.tsx`:
    - Switched cold-paint cache to persistent LRU-bounded `localStorage` (`rasd:explorer-cache:v2:`, max 8 projects) for instant render on launch.
- **Open Folder in New Tab & Tab Pinning**:
  - `src/stores/tabsStore.ts`, `src/components/TabBar.tsx`, `src/components/CommandPalette.tsx`, `src/features/home/ProjectTabView.tsx`, `src/features/explorer/StrataExplorer.tsx`:
    - Added `initialRel` and `openProjectFolderTab` (folder context menu + middle-click).
    - Added `togglePinTab`, `closeOtherTabs`, close guard for pinned tabs, `push_pin` indicator, and persisted pinned state across restarts.
- **Native Browse File & Folder Pickers**:
  - `crates/rasd-platform/src/windows.rs`, `src-tauri/src/commands/platform_cmd.rs`, `src/lib/bridge.ts`:
    - Added Win32 `IFileOpenDialog` (`FOS_PICKFOLDERS`) `pick_folder` command.
    - Added `build_win32_file_filter_pattern` supporting multi-extension semicolon/comma-separated filters (`exe;lnk;bat;cmd;msi`, `png;jpg;webp`, etc.).
  - `src/features/modals/ChangeLogPathModal.tsx`: Added native **Browse** button for selecting the Log root directory.
  - `src/features/modals/BookmarkEditorModal.tsx`: Added native **Browse** buttons for `Application` and `Folder` bookmark kinds.
  - `src/features/home/CoverPickerModal.tsx`: Added native file picker Browse action.
- **Miller Columns & Spatial Log Map Fixes**:
  - `src/features/explorer/MillerColumns.tsx`, `StrataExplorer.tsx`: Separated `data-selected` vs `data-active-folder`, restricted horizontal scroll to column-depth/last-key changes with RTL-safe `scrollTo`, skipped global `scrollIntoView` in Miller mode.
  - `src/features/log-map/logMapEngine.ts`, `SpatialLogMap.tsx`: Fixed deadlock where `miniRef` only mounted after `layout` arrived by accepting nullable `mini` + `setMiniCanvas(...)`, plus `< 1.5px` culling and draw cap (`6000`).

---

### 4. Windows Shell, Live Theme-Reactive Icons, Window Controls & Google Hub
- **`Reveal in Explorer` Unicode Fix (`crates/rasd-platform/src/windows.rs`)**:
  - Added `normalize_win_explorer_path` (strips `\\?\` / `\\?\UNC\`, normalizes `/`, handles drive roots) and switched to Win32 `SHOpenFolderAndSelectItems` (`ILCreateFromPathW`) with quoted `raw_arg` fallback so Arabic/Unicode/spaces/`™` paths never fall back to `Documents`.
- **Taskbar Icon Fix (`crates/rasd-platform/src/windows.rs`, `src-tauri/src/commands/platform_cmd.rs`, `src-tauri/src/lib.rs`, `src-tauri/src/tray.rs`)**:
  - Added `apply_window_taskbar_icon` setting both `WM_SETICON(ICON_BIG)` and `WM_SETICON(ICON_SMALL)` from the generated 7-layer `.ico` at startup and on theme switches.
- **Live Theme-Reactive Desktop, Start Menu & Pinned Taskbar Icons (Zero-UAC, Zero-Duplicate)**:
  - `src-tauri/windows/hooks.nsh`:
    - Added `NSIS_HOOK_PREFINISHPAGE` wrapping `CreateOrUpdateDesktopShortcut` (for fresh interactive per-machine installs) and updated `NSIS_HOOK_POSTINSTALL` (for upgrades & silent/passive installs) to grant `BUILTIN\Users` (`*S-1-5-32-545`) Modify `(M)` ACL on `$DESKTOP\${PRODUCTNAME}.lnk`, `$SMPROGRAMS\${PRODUCTNAME}.lnk`, and `$SMPROGRAMS\${PRODUCTNAME}\${PRODUCTNAME}.lnk`.
  - `crates/rasd-platform/src/windows.rs`:
    - Added `file_is_writable()` and tested individual `.lnk` files instead of parent directory writability for `%PUBLIC%\Desktop` and `%ProgramData%\...\Start Menu\Programs`.
    - Added pinned Taskbar targets under `%APPDATA%\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar\`.
    - Added per-shortcut `SHChangeNotify(SHCNE_UPDATEITEM, SHCNF_PATHW | SHCNF_FLUSH, ...)` plus `SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST | SHCNF_FLUSH, None, None)` for immediate Explorer repaint.
    - Added unit test `file_is_writable_checks_existing_and_missing_files`.
- **Google Calendar & Keep Sign-In (`src-tauri/src/google_hub.rs`, `src/features/google-hub/GoogleHubPage.tsx`)**:
  - Added `on_new_window` handler navigating Google auth/Workspace `target="_blank"`/`window.open` links in-place inside the hub webview.
  - Set modern Chrome desktop User-Agent, enforced strict `https://` + `about:blank` navigation allowlist, and updated Calendar entry URL.
- **Preview / Titlebar Minimize & Maximize Hang Fix (`src-tauri/src/commands/window_cmd.rs`, `src/components/Titlebar.tsx`, `src/features/explorer/PreviewPanel.tsx`)**:
  - Converted window control commands to `async` `spawn_blocking`.
  - Added `no-drag` + `stopPropagation` on Titlebar control buttons.
  - Positioned floating preview backdrop below Titlebar (`top-[58px]`) and set `pointer-events-none` when minimized.

---

### Verification & Release Artifacts
- `cargo test --workspace` (Round 10): **244 passed, 0 failed**, 3 ignored.
- `cargo test -p rasd-platform` (Round 11): **16 passed, 0 failed**, 2 ignored.
- `cargo clippy --workspace --all-targets -- -D warnings`: **0 warnings**.
- `npx tsc --noEmit && vite build`: **0 errors** (`dist/` built cleanly in 4.95s).
- **Local/Published Artifacts (`v1.1.0`)**:
  - `RasdSetup.exe` (`14.19 MB`) — `sha256:4b5db653c141711e8a92a6f58f178dacce14928cc55e3b95d9963a4c152b3e42`
  - `Rasd_v1.1.0_x64-setup.exe` (`14.19 MB`) — `sha256:4b5db653c141711e8a92a6f58f178dacce14928cc55e3b95d9963a4c152b3e42`
  - `Rasd_v1.1.0_portable_x64.zip` (`15.16 MB`, includes `rasd.exe` + `pdfium.dll`) — `sha256:01df2602f39ab7a2417b6061f81f82bfea2328c16606773a72868bc600d7053c`
  - `SHA256SUMS.txt`

---

## [1.0.0] - 2026-12-21

### Baseline (Rust + Tauri v2 Rewrite)
- Full rewrite from Python `v0.46.5` (archived on branch `legacy-python-v0.46.5`) to `Rust + Tauri v2 + React 19` with 100% SQLite/JSON data compatibility and zero writes inside user `Log/` folders.
- OS-agnostic `crates/rasd-core` with OS adapters isolated in `crates/rasd-platform`.
- Bundled `pdfium.dll` (`chromium/7543`) and 13 offline `.woff2` fonts (`IBM Plex Sans Arabic`, `JetBrains Mono`, `Material Symbols Outlined`).
- Fast interactive DXF/DWG viewer supporting 2.5M entities, 21–50+ Paper Space Layouts switcher, Window Export (Vector PDF / Ultra-HD PNG / Print), OSNAP (`END`/`MID`/`CEN`), hidden `accoreconsole.exe` conversion, and dynamic pixel-block `RASD` brand icon generation.
- Bilingual Arabic/English NSIS installer (`installMode: "both"`, `embedBootstrapper`, `lzma`, running-instance guard, safe uninstall prompt) and multi-asset SHA-256 auto-updater.
- Spatial Log Map O(N) packing with background prewarm cache and Office-to-PDF preview with Unicode/Arabic paths + LibreOffice fallback.
