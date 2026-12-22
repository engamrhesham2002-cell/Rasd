// SINGLE typed IPC gateway between the React shell and the Rust Tauri core.
// Every backend call in the UI goes through `bridge.*`; no component invokes Tauri directly.
// Outside Tauri (plain browser preview) the bridge degrades honestly instead of crashing.

import type {
  CadBlockScheduleRequest,
  CadBlockScheduleResult,
  CadLegendMatchResult,
  CadPickBlockRequest,
  CadPickedBlockDto,
  CadQsExportRequest,
  CadSelectSimilarRequest,
  CadSelectSimilarResult,
  CadSpaceImageDto,
} from '../features/cad/cadQsTypes';
import type {
  AppInfo,
  ArchiveExtractResult,
  ArchiveListing,
  BackupEntry,
  Bookmark,
  CadConverterStatus,
  CadExportOptions,
  CadExportResult,
  CadFastPreview,
  CadLoadState,
  CadMarkup,
  CadOpenViewerResult,
  CadPrewarmStatus,
  CadResourceMode,
  CadSnapRequest,
  CadSnapResult,
  CadViewportRequest,
  CadWindowContext,
  ChangeLogPathResult,
  CloseRequestedPayload,
  ConfigMap,
  DbStatus,
  DeleteResult,
  ExcelPage,
  ExplorerItem,
  ExplorerOverview,
  ExportResult,
  ExportSelection,
  ExportTree,
  FavoriteOutcome,
  FileOpOutcome,
  FilesChangedPayload,
  FolderSpecialtiesMatrix,
  GoogleClientStatus,
  GoogleHubKind,
  GoogleHubStatus,
  HibernateResult,
  HubBounds,
  ImagePreview,
  ImportInspection,
  ImportOptions,
  ImportResult,
  ImportSelection,
  KeyboardIndicators,
  LogMapChangedPayload,
  MapLayout,
  OfficePdfResult,
  PdfPageRender,
  PreviewDetails,
  PrinterInfo,
  PrintJobResult,
  PrintOptions,
  PrintPlan,
  ProfileDto,
  ProjectCoverResult,
  ProjectFileEntry,
  ProjectListResult,
  RelationTreeDto,
  RelationsViewDto,
  SyncExportOptions,
  SyncProgressPayload,
  SyncRescanDonePayload,
  ProjectMap,
  ProjectSearchState,
  ProjectSummary,
  ProjectViewState,
  ProjectViewStateInput,
  ProjectWorkspaceData,
  QuestStateDto,
  QuestTask,
  RenameOutcome,
  SavedSearch,
  ScanProgressPayload,
  ScanReport,
  SearchHistoryItem,
  SearchResponse,
  ShortcutSpec,
  ShortcutStatus,
  SystemSnapshot,
  TagStat,
  TextPreview,
  UpdateCheckDto,
  UpdateDownloadDto,
  UpdateProgressPayload,
  UpdaterStateDto,
  VideoInfo,
  WordText,
  WorkspaceTool,
} from './types';

interface TauriInternals {
  invoke: (cmd: string, args?: Record<string, unknown>) => Promise<unknown>;
}

declare global {
  interface Window {
    __TAURI_INTERNALS__?: TauriInternals;
  }
}

export function isTauri(): boolean {
  return typeof window !== 'undefined' && typeof window.__TAURI_INTERNALS__?.invoke === 'function';
}

function invoke<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  if (isTauri()) {
    return window.__TAURI_INTERNALS__!.invoke(cmd, args) as Promise<T>;
  }
  return browserFallback<T>(cmd, args);
}

// ---------------------------------------------------------------------------
// Browser preview fallback (explicitly non-Tauri; keeps the preview usable)
// ---------------------------------------------------------------------------

const BROWSER_CONFIG_KEY = 'rasd_browser_config';
const BROWSER_BOOKMARKS_KEY = 'rasd_browser_bookmarks';
const BROWSER_SETTING_PREFIX = 'rasd_browser_setting_';
const DESKTOP_ONLY = 'Requires the Rasd desktop runtime.';
let browserMaximized = false;

function readBrowserConfig(): ConfigMap {
  try {
    const raw = localStorage.getItem(BROWSER_CONFIG_KEY);
    if (raw) {
      const parsed: unknown = JSON.parse(raw);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        return parsed as ConfigMap;
      }
    }
  } catch {
    // ignore corrupt preview storage
  }
  return {};
}

function defaultBrowserBookmarks(): Bookmark[] {
  const now = new Date().toISOString();
  return [
    {
      id: 'bm_google_calendar',
      title: 'Google Calendar',
      kind: 'url',
      target: 'https://calendar.google.com',
      icon: 'calendar_today',
      color: 'secondary',
      scope: '__GLOBAL__',
      createdAt: now,
      iconRoute: null,
    },
    {
      id: 'bm_google_keep',
      title: 'Google Keep',
      kind: 'url',
      target: 'https://keep.google.com',
      icon: 'lightbulb',
      color: 'warning',
      scope: '__GLOBAL__',
      createdAt: now,
      iconRoute: null,
    },
    {
      id: 'bm_autocad',
      title: 'AutoCAD 2024',
      kind: 'app',
      target: 'acad.exe',
      icon: 'design_services',
      color: 'error',
      scope: '__GLOBAL__',
      createdAt: now,
      iconRoute: null,
    },
    {
      id: 'bm_gemini',
      title: 'Gemini',
      kind: 'url',
      target: 'https://gemini.google.com',
      icon: 'auto_awesome',
      color: 'primary',
      scope: '__GLOBAL__',
      createdAt: now,
      iconRoute: null,
    },
    {
      id: 'bm_whatsapp',
      title: 'WhatsApp Web',
      kind: 'url',
      target: 'https://web.whatsapp.com',
      icon: 'chat',
      color: 'primary',
      scope: '__GLOBAL__',
      createdAt: now,
      iconRoute: null,
    },
  ];
}

function readBrowserBookmarks(): Bookmark[] {
  try {
    const raw = localStorage.getItem(BROWSER_BOOKMARKS_KEY);
    if (raw) {
      const parsed: unknown = JSON.parse(raw);
      if (Array.isArray(parsed)) return parsed as Bookmark[];
    }
  } catch {
    // ignore corrupt preview storage
  }
  const seeded = defaultBrowserBookmarks();
  writeBrowserBookmarks(seeded);
  return seeded;
}

function writeBrowserBookmarks(items: Bookmark[]): void {
  try {
    localStorage.setItem(BROWSER_BOOKMARKS_KEY, JSON.stringify(items));
  } catch {
    // ignore storage quota errors in preview
  }
}

function previewScopeFilter(items: Bookmark[], scope: string): Bookmark[] {
  return items.filter((b) => b.scope === '__GLOBAL__' || b.scope === scope);
}

function newPreviewId(prefix: string): string {
  const rand = Math.random().toString(36).slice(2, 10);
  return `${prefix}_${Date.now().toString(36)}_${rand}`;
}

// --- Phase 7 browser-preview helpers (honest local-only persistence) ---------

const BROWSER_PROFILE_KEY = 'rasd_browser_profile';
const BROWSER_QUESTS_KEY = 'rasd_browser_daily_quests';
const BROWSER_PREVIEW_VERSION = 'v1.1.0';
const GENERAL_PROJECT = 'عام';

interface BrowserProfile {
  name: string | null;
  onboarded: boolean;
}

interface BrowserQuestStore {
  date: string;
  tasks: QuestTask[];
}

interface BrowserQuestUpdatedDetail {
  state: QuestStateDto;
  profile?: ProfileDto;
}

function browserToday(): string {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function readBrowserProfile(): BrowserProfile {
  try {
    const raw = localStorage.getItem(BROWSER_PROFILE_KEY);
    if (raw) {
      const parsed: unknown = JSON.parse(raw);
      if (parsed && typeof parsed === 'object') {
        const obj = parsed as Record<string, unknown>;
        const name = typeof obj.name === 'string' && obj.name.trim() ? obj.name.trim() : null;
        return { name, onboarded: obj.onboarded === true };
      }
    }
  } catch {
    // ignore corrupt preview storage
  }
  return { name: null, onboarded: false };
}

function writeBrowserProfile(profile: BrowserProfile): void {
  try {
    localStorage.setItem(BROWSER_PROFILE_KEY, JSON.stringify(profile));
  } catch {
    // ignore storage quota errors in preview
  }
}

function browserSyncMode(): string {
  const raw = readBrowserConfig().sync_mode;
  if (raw === 'ics' || raw === 'google_oauth' || raw === 'local') return raw;
  return 'local';
}

function readBrowserQuests(): BrowserQuestStore {
  const today = browserToday();
  try {
    const raw = localStorage.getItem(BROWSER_QUESTS_KEY);
    if (raw) {
      const parsed: unknown = JSON.parse(raw);
      if (parsed && typeof parsed === 'object') {
        const obj = parsed as Record<string, unknown>;
        if (obj.date === today && Array.isArray(obj.tasks)) {
          return { date: today, tasks: (obj.tasks as QuestTask[]).filter((t) => t && typeof t.id === 'string') };
        }
      }
    }
  } catch {
    // ignore corrupt preview storage
  }
  return { date: today, tasks: [] };
}

function writeBrowserQuests(store: BrowserQuestStore): void {
  try {
    localStorage.setItem(BROWSER_QUESTS_KEY, JSON.stringify(store));
  } catch {
    // ignore storage quota errors in preview
  }
}

function buildBrowserQuestState(): QuestStateDto {
  const store = readBrowserQuests();
  const tasks = store.tasks.map((t) => ({
    ...t,
    project: t.project?.trim() ? t.project : GENERAL_PROJECT,
    source: t.source || 'local',
    remoteId: t.remoteId ?? null,
    remoteListId: t.remoteListId ?? null,
    completedAt: t.completedAt ?? null,
  }));
  const doneCount = tasks.filter((t) => t.done).length;
  const totalCount = tasks.length;
  const mode = browserSyncMode();
  const rawIcs = readBrowserConfig().ics_url;
  const icsUrl = typeof rawIcs === 'string' && rawIcs.trim() ? rawIcs.trim() : '';
  const desktopOnly = 'Requires the Rasd desktop runtime.';
  const calendarError =
    mode === 'ics'
      ? icsUrl
        ? desktopOnly
        : null
      : mode === 'google_oauth'
        ? desktopOnly
        : null;
  return {
    date: store.date,
    tasks,
    updatedAt: tasks.length > 0 ? new Date().toISOString() : '',
    doneCount,
    totalCount,
    xp: doneCount * 25,
    xpGoal: totalCount * 25,
    syncMode: mode,
    calendar: [],
    calendarSource: mode === 'ics' ? 'ics' : mode === 'google_oauth' ? 'google' : 'none',
    calendarUpdatedAt: null,
    calendarError,
    googleConnected: false,
    googleEmail: null,
    googleLastSyncAt: null,
    googleLastError: null,
    icsConfigured: icsUrl.length > 0,
    icsUrl: icsUrl || null,
    icsCacheUpdatedAt: null,
  };
}

function emitBrowserQuestUpdated(profile?: ProfileDto): void {
  const detail: BrowserQuestUpdatedDetail = { state: buildBrowserQuestState(), profile };
  window.dispatchEvent(new CustomEvent('rasd-browser-quest-updated', { detail }));
}

function browserFallback<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  const ok = (value: unknown) => Promise.resolve(value as T);
  const fail = (message: string) => Promise.reject(new Error(message));
  switch (cmd) {
    case 'get_app_info':
      return ok({
        name: 'RASD',
        version: BROWSER_PREVIEW_VERSION,
        appDataDir: '%LOCALAPPDATA%\\Rasd\\.rasd_data',
        logRoot: '%LOCALAPPDATA%\\Rasd\\Log',
        configFile: '%LOCALAPPDATA%\\Rasd\\.rasd_data\\config.json',
        dbFile: '%LOCALAPPDATA%\\Rasd\\.rasd_data\\.office_index.db',
        os: 'web',
        arch: 'web',
        customLogPath: null,
        tauri: false,
      } satisfies AppInfo);
    case 'get_db_status':
      return ok({
        dbPath: '',
        tables: [],
        tableCount: 0,
        journalMode: '—',
        synchronous: 0,
        busyTimeout: 0,
        hasFilesFts: false,
        hasTaskFts: false,
        passwordEnabled: false,
      } satisfies DbStatus);
    case 'get_config':
      return ok(readBrowserConfig());
    case 'set_config_key': {
      const key = String(args?.key ?? '');
      const map = readBrowserConfig();
      map[key] = args?.value;
      try {
        localStorage.setItem(BROWSER_CONFIG_KEY, JSON.stringify(map));
      } catch {
        // ignore storage quota errors in preview
      }
      return ok(map);
    }
    case 'password_enabled':
      return ok(false);
    case 'verify_password':
      return ok(false);
    case 'store_password':
    case 'clear_password':
      return fail('Password protection requires the Rasd desktop runtime.');
    case 'get_system_snapshot': {
      const nav = typeof navigator !== 'undefined' ? navigator : undefined;
      return ok({
        os: 'web',
        arch: 'web',
        cpuCores: nav?.hardwareConcurrency ?? 1,
        totalMemoryBytes: 0,
        availableMemoryBytes: 0,
        memoryPercent: 0,
        onBattery: false,
        batteryPercent: null,
        cpuPercent: null,
        batterySaver: false,
        idleSeconds: null,
        capturedAt: new Date().toISOString().slice(0, 19).replace('T', ' '),
      } satisfies SystemSnapshot);
    }
    case 'read_keyboard_indicators':
      return ok({ language: 'EN', capsLock: false } satisfies KeyboardIndicators);
    case 'list_printers':
      return ok([] satisfies PrinterInfo[]);
    case 'open_external': {
      const target = String(args?.target ?? '');
      if (/^https?:\/\//i.test(target)) window.open(target, '_blank', 'noopener,noreferrer');
      return ok(undefined);
    }
    case 'reveal_in_file_manager':
      return fail('Revealing files requires the Rasd desktop runtime.');
    case 'open_printer_properties':
      return fail('Printer properties require the Rasd desktop runtime.');
    case 'set_theme_app_icon':
      return ok('');
    case 'window_minimize':
      return ok(undefined);
    case 'window_toggle_maximize':
      browserMaximized = !browserMaximized;
      return ok(browserMaximized);
    case 'window_is_maximized':
      return ok(browserMaximized);
    case 'window_close': {
      // Desktop runtime intercepts the main window close into `rasd://close-requested`.
      window.dispatchEvent(
        new CustomEvent<CloseRequestedPayload>('rasd-browser-close-requested', {
          detail: { busyTasks: [] },
        }),
      );
      return ok(undefined);
    }
    case 'window_hide_to_tray':
    case 'app_exit':
      return fail(DESKTOP_ONLY);
    case 'window_start_dragging':
      return ok(undefined);
    case 'set_workspace_shortcut': {
      const spec = (args?.spec ?? null) as ShortcutSpec | null;
      if (spec && spec.key) {
        if (spec.key.includes('+')) {
          return ok({
            shortcut: spec.key,
            active: false,
            error: 'Global shortcut hook requires the Rasd desktop runtime.',
          } satisfies ShortcutStatus);
        }
        const parts: string[] = [];
        if (spec.win) parts.push('Win');
        if (spec.ctrl) parts.push('Ctrl');
        if (spec.alt) parts.push('Alt');
        if (spec.shift) parts.push('Shift');
        parts.push(spec.key.trim());
        return ok({
          shortcut: parts.join('+'),
          active: false,
          error: 'Global shortcut hook requires the Rasd desktop runtime.',
        } satisfies ShortcutStatus);
      }
      return ok({ shortcut: 'Win+Space', active: false, error: null } satisfies ShortcutStatus);
    }
    case 'get_workspace_shortcut':
      return ok({ shortcut: 'Win+Space', active: false, error: null } satisfies ShortcutStatus);

    // --- Projects -----------------------------------------------------------
    case 'list_projects':
      return ok({
        projects: [],
        totalFiles: 0,
        favoriteCount: 0,
        logRoot: '%LOCALAPPDATA%\\Rasd\\Log',
        coversDir: '%LOCALAPPDATA%\\Rasd\\.rasd_data\\.project_covers',
      } satisfies ProjectListResult);
    case 'create_project':
    case 'set_project_cover':
    case 'clear_project_cover':
    case 'toggle_project_favorite':
    case 'hibernate_project':
    case 'delete_projects':
    case 'change_log_path':
    case 'list_project_images':
    case 'get_project_workspace_data':
    case 'add_project_specialty':
    case 'remove_project_specialty':
    case 'empty_project_trash':
    case 'export_project_backup':
    case 'clear_all_relations':
      return fail(DESKTOP_ONLY);

    // --- Workspace tools ----------------------------------------------------
    case 'list_workspace_tools':
    case 'list_merged_workspace_tools':
      return ok([] satisfies WorkspaceTool[]);
    case 'create_workspace_tool':
    case 'update_workspace_tool':
    case 'delete_workspace_tool':
    case 'import_workspace_tools':
      return fail(DESKTOP_ONLY);

    // --- Bookmarks ----------------------------------------------------------
    case 'list_bookmarks': {
      const scope = String(args?.scope ?? '__GLOBAL__');
      return ok(previewScopeFilter(readBrowserBookmarks(), scope));
    }
    case 'list_all_bookmarks':
      return ok(readBrowserBookmarks());
    case 'create_bookmark': {
      const items = readBrowserBookmarks();
      const created: Bookmark = {
        id: newPreviewId('bm'),
        title: String(args?.title ?? 'Bookmark'),
        kind: String(args?.kind ?? 'url'),
        target: String(args?.target ?? ''),
        icon: String(args?.icon ?? 'bookmark'),
        color: String(args?.color ?? 'secondary'),
        scope: String(args?.scope ?? '__GLOBAL__'),
        createdAt: new Date().toISOString(),
        iconRoute: null,
      };
      writeBrowserBookmarks([...items, created]);
      return ok(created);
    }
    case 'update_bookmark': {
      const id = String(args?.id ?? '');
      const items = readBrowserBookmarks();
      const idx = items.findIndex((b) => b.id === id);
      if (idx < 0) return fail('Bookmark not found.');
      const prev = items[idx];
      const next: Bookmark = {
        ...prev,
        title: args?.title != null ? String(args.title) : prev.title,
        kind: args?.kind != null ? String(args.kind) : prev.kind,
        target: args?.target != null ? String(args.target) : prev.target,
        icon: args?.icon != null ? String(args.icon) : prev.icon,
        color: args?.color != null ? String(args.color) : prev.color,
        scope: args?.scope != null ? String(args.scope) : prev.scope,
      };
      const copy = [...items];
      copy[idx] = next;
      writeBrowserBookmarks(copy);
      return ok(next);
    }
    case 'delete_bookmark': {
      const id = String(args?.id ?? '');
      const items = readBrowserBookmarks();
      const next = items.filter((b) => b.id !== id);
      writeBrowserBookmarks(next);
      return ok(next.length !== items.length);
    }
    case 'reorder_bookmarks': {
      const ordered = Array.isArray(args?.orderedIds) ? (args?.orderedIds as string[]) : [];
      const items = readBrowserBookmarks();
      const byId = new Map(items.map((b) => [b.id, b]));
      const next: Bookmark[] = [];
      for (const id of ordered) {
        const hit = byId.get(id);
        if (hit) {
          next.push(hit);
          byId.delete(id);
        }
      }
      for (const rest of items) {
        if (byId.has(rest.id)) next.push(rest);
      }
      writeBrowserBookmarks(next);
      return ok(next);
    }
    case 'resolve_bookmark_icon': {
      const id = String(args?.id ?? '');
      const hit = readBrowserBookmarks().find((b) => b.id === id) ?? null;
      return ok(hit);
    }

    // --- Generic app settings ----------------------------------------------
    case 'get_app_setting': {
      const key = String(args?.key ?? '');
      try {
        return ok(localStorage.getItem(BROWSER_SETTING_PREFIX + key));
      } catch {
        return ok(null);
      }
    }
    case 'set_app_setting': {
      const key = String(args?.key ?? '');
      const value = String(args?.value ?? '');
      try {
        localStorage.setItem(BROWSER_SETTING_PREFIX + key, value);
      } catch {
        return fail('Browser storage is unavailable.');
      }
      return ok(true);
    }

    // --- Backups ------------------------------------------------------------
    case 'list_app_backups':
      return ok([] satisfies BackupEntry[]);
    case 'create_app_backup':
    case 'restore_app_backup':
      return fail(DESKTOP_ONLY);

    // --- Phase 3 explorer: indexing, watcher, file ops, tags, collections --
    // Every explorer command reads or mutates the real project folder and SQLite
    // index, so the plain browser preview degrades honestly instead of faking data.
    case 'scan_project_files':
    case 'start_project_watch':
    case 'stop_project_watch':
    case 'list_explorer_items':
    case 'get_item_preview':
    case 'get_explorer_overview':
    case 'get_project_map':
    case 'get_project_tags':
    case 'apply_tags_to_paths':
    case 'set_project_tags':
    case 'get_folder_specialties_matrix':
    case 'add_folder_specialty':
    case 'set_folder_specialties':
    case 'remove_folder_specialty':
    case 'toggle_item_favorite':
    case 'create_folder':
    case 'add_external_files':
    case 'copy_move_items':
    case 'rename_item':
    case 'soft_delete_items':
    case 'restore_recycled_items':
    case 'empty_recycle_bin_items':
    case 'open_file_record':
    case 'print_explorer_item':
    case 'delete_activity_log':
    case 'get_view_state':
    case 'save_view_state':
      return fail(DESKTOP_ONLY);

    // --- Phase 4: instant search, real preview engines, Excel, video, archives
    // All of these read real project files / SQLite / native engines, so the
    // plain browser preview degrades honestly instead of fabricating data.
    case 'search_files':
    case 'get_search_state':
    case 'save_search_state':
    case 'list_saved_searches':
    case 'save_search':
    case 'delete_saved_search':
    case 'list_search_history':
    case 'record_search_history':
    case 'clear_search_history':
    case 'preview_pdf_page':
    case 'preview_image':
    case 'preview_text':
    case 'preview_word_text':
    case 'export_office_pdf':
    case 'excel_page':
    case 'video_info':
    case 'extract_video_poster':
    case 'archive_list':
    case 'archive_extract':
      return fail(DESKTOP_ONLY);

    // --- Phase 5: interactive CAD viewer -----------------------------------
    // `?cad=<path>` opens the standalone viewer shell in the browser preview so
    // its desktop-only state can be shown honestly; every engine call needs Tauri.
    case 'cad_window_context': {
      const path = new URLSearchParams(window.location.search).get('cad')?.trim() ?? '';
      return ok(
        path ? ({ label: 'browser', path, sha1: null } satisfies CadWindowContext) : null,
      );
    }
    case 'cad_open_viewer':
    case 'cad_close_viewer':
    case 'cad_load_document':
    case 'cad_clear_cache_reload':
    case 'cad_viewport_buffer':
    case 'cad_osnap':
    case 'cad_load_markups':
    case 'cad_save_markups':
    case 'cad_clear_markups':
    case 'cad_export_pdf':
    case 'cad_export_png':
    case 'cad_print':
    case 'cad_open_in_autocad':
    case 'cad_converter_status':
    case 'cad_set_converter_path':
    case 'cad_fast_preview':
    case 'cad_prewarm_status':
    case 'cad_set_resource_mode':
    // Phase 6 — desktop-only engines (spatial map, relations graph, print, sync)
    case 'pick_file':
    case 'pick_folder':
    case 'log_map_layout':
    case 'log_map_cached':
    case 'log_map_watch':
    case 'log_map_unwatch':
    case 'relations_list':
    case 'relations_get':
    case 'relations_project_files':
    case 'relations_create_tree':
    case 'relations_update_tree':
    case 'relations_delete_tree':
    case 'relations_add_node':
    case 'relations_remove_node':
    case 'relations_set_root':
    case 'relations_update_node':
    case 'relations_relocate_node':
    case 'relations_add_edge':
    case 'relations_update_edge':
    case 'relations_delete_edge':
    case 'relations_link_files':
    case 'relations_export_json':
    case 'relations_import_json':
    case 'print_files_plan':
    case 'print_files_job':
    case 'sync_export_tree':
    case 'sync_list_exports':
    case 'sync_cancel':
    case 'sync_export':
    case 'sync_inspect_zip':
    case 'sync_import':
      return fail(DESKTOP_ONLY);

    // --- Phase 7: profile/onboarding + Daily Quest HUD ---------------------
    // Local tasks and the profile persist in browser storage so the preview can
    // exercise the HUD, drawer and onboarding; ICS/Google/updater/hub engines are
    // desktop-only and degrade honestly.
    case 'profile_get': {
      const profile = readBrowserProfile();
      return ok({ name: profile.name, onboarded: profile.onboarded } satisfies ProfileDto);
    }
    case 'profile_set': {
      const trimmed = String(args?.name ?? '').trim();
      if (!trimmed) return fail('اكتب اسمك أولاً.');
      if ([...trimmed].length > 60) return fail('الاسم طويل جداً (60 حرفاً كحد أقصى).');
      const profile: ProfileDto = { name: trimmed, onboarded: true };
      writeBrowserProfile({ name: trimmed, onboarded: true });
      emitBrowserQuestUpdated(profile);
      return ok(profile);
    }
    case 'quest_get_state':
      return ok(buildBrowserQuestState());
    case 'quest_add_task': {
      const title = String(args?.title ?? '').trim();
      if (!title) return fail('عنوان المهمة مطلوب.');
      if ([...title].length > 200) return fail('عنوان المهمة طويل جداً (200 حرف كحد أقصى).');
      const projectRaw = String(args?.project ?? '').trim();
      const store = readBrowserQuests();
      const today = browserToday();
      store.tasks.push({
        id: newPreviewId('q'),
        title,
        project: projectRaw || GENERAL_PROJECT,
        urgent: Boolean(args?.urgent),
        done: false,
        source: 'local',
        remoteId: null,
        remoteListId: null,
        createdAt: new Date().toISOString(),
        completedAt: null,
        date: today,
      });
      writeBrowserQuests(store);
      emitBrowserQuestUpdated();
      return ok(buildBrowserQuestState());
    }
    case 'quest_toggle_task': {
      const id = String(args?.id ?? '');
      const store = readBrowserQuests();
      const task = store.tasks.find((t) => t.id === id);
      if (!task) return fail('المهمة غير موجودة.');
      task.done = !task.done;
      task.completedAt = task.done ? new Date().toISOString() : null;
      writeBrowserQuests(store);
      emitBrowserQuestUpdated();
      return ok(buildBrowserQuestState());
    }
    case 'quest_delete_task': {
      const id = String(args?.id ?? '');
      const store = readBrowserQuests();
      const before = store.tasks.length;
      store.tasks = store.tasks.filter((t) => t.id !== id);
      if (store.tasks.length !== before) writeBrowserQuests(store);
      emitBrowserQuestUpdated();
      return ok(buildBrowserQuestState());
    }
    case 'quest_clear_completed': {
      const store = readBrowserQuests();
      store.tasks = store.tasks.filter((t) => !t.done);
      writeBrowserQuests(store);
      emitBrowserQuestUpdated();
      return ok(buildBrowserQuestState());
    }
    case 'quest_refresh_calendar': {
      const mode = browserSyncMode();
      if (mode === 'local') return ok(buildBrowserQuestState());
      return fail(DESKTOP_ONLY);
    }

    // --- Phase 7: Google OAuth + Google Workspace Hub ----------------------
    case 'google_client_status':
      return ok({
        configured: false,
        clientId: null,
        source: null,
        savedAt: null,
        connected: false,
        email: null,
        connecting: false,
        syncMode: browserSyncMode(),
      } satisfies GoogleClientStatus);
    case 'google_cancel_connect':
      return ok(false);
    case 'google_save_client':
    case 'google_import_credentials_text':
    case 'google_import_credentials_file':
    case 'google_connect':
    case 'google_disconnect':
    case 'google_sync_now':
      return fail(DESKTOP_ONLY);
    case 'google_hub_status':
      return ok({
        desktop: false,
        visibleKind: null,
        created: [],
        profileDir: null,
      } satisfies GoogleHubStatus);
    case 'google_hub_open':
    case 'google_hub_sync_bounds':
    case 'google_hub_hide':
    case 'google_hub_back':
    case 'google_hub_reload':
    case 'google_hub_focus':
      return fail(DESKTOP_ONLY);

    // --- Phase 7: GitHub updater -----------------------------------------
    case 'updater_state':
      return ok({
        currentVersion: BROWSER_PREVIEW_VERSION,
        release: null,
        snoozedUntil: null,
        snoozeActive: false,
      } satisfies UpdaterStateDto);
    case 'updater_check':
    case 'updater_download':
    case 'updater_snooze':
      return fail(DESKTOP_ONLY);

    default:
      return fail(`Unknown RASD command: ${cmd}`);
  }
}

// ---------------------------------------------------------------------------
// Typed bridge surface
// ---------------------------------------------------------------------------

export interface BookmarkCreateInput {
  title: string;
  kind: string;
  target: string;
  icon?: string | null;
  color?: string | null;
  scope?: string | null;
}

export interface BookmarkUpdateInput {
  title?: string | null;
  kind?: string | null;
  target?: string | null;
  icon?: string | null;
  color?: string | null;
  scope?: string | null;
}

export const bridge = {
  isTauri,

  app: {
    info: () => invoke<AppInfo>('get_app_info'),
    dbStatus: () => invoke<DbStatus>('get_db_status'),
  },

  config: {
    getAll: () => invoke<ConfigMap>('get_config'),
    setKey: (key: string, value: unknown) => invoke<ConfigMap>('set_config_key', { key, value }),
  },

  security: {
    passwordEnabled: () => invoke<boolean>('password_enabled'),
    verify: (password: string) => invoke<boolean>('verify_password', { password }),
    store: (password: string) => invoke<boolean>('store_password', { password }),
    clear: () => invoke<boolean>('clear_password'),
  },

  platform: {
    snapshot: () => invoke<SystemSnapshot>('get_system_snapshot'),
    keyboardIndicators: () => invoke<KeyboardIndicators>('read_keyboard_indicators'),
    openExternal: (target: string) => invoke<void>('open_external', { target }),
    revealInFileManager: (path: string) => invoke<void>('reveal_in_file_manager', { path }),
    listPrinters: () => invoke<PrinterInfo[]>('list_printers'),
    openPrinterProperties: (printer: string) =>
      invoke<void>('open_printer_properties', { printer }),
    pickFile: (title: string, filterName: string, filterExt: string) =>
      invoke<string | null>('pick_file', { title, filterName, filterExt }),
    pickFolder: (title: string, initialDir?: string | null) =>
      invoke<string | null>('pick_folder', { title, initialDir: initialDir ?? null }),
    setThemeAppIcon: (themeKey: string, c1: string, c2: string, bg: string) =>
      invoke<string>('set_theme_app_icon', { themeKey, c1, c2, bg }),
  },

  window: {
    minimize: () => invoke<void>('window_minimize'),
    toggleMaximize: () => invoke<boolean>('window_toggle_maximize'),
    isMaximized: () => invoke<boolean>('window_is_maximized'),
    close: () => invoke<void>('window_close'),
    hideToTray: () => invoke<void>('window_hide_to_tray'),
    appExit: () => invoke<void>('app_exit'),
    startDragging: () => invoke<void>('window_start_dragging'),
  },

  profile: {
    get: () => invoke<ProfileDto>('profile_get'),
    set: (name: string) => invoke<ProfileDto>('profile_set', { name }),
  },

  quest: {
    getState: () => invoke<QuestStateDto>('quest_get_state'),
    addTask: (title: string, project: string, urgent: boolean) =>
      invoke<QuestStateDto>('quest_add_task', { title, project, urgent }),
    toggleTask: (id: string) => invoke<QuestStateDto>('quest_toggle_task', { id }),
    deleteTask: (id: string) => invoke<QuestStateDto>('quest_delete_task', { id }),
    clearCompleted: () => invoke<QuestStateDto>('quest_clear_completed'),
    refreshCalendar: () => invoke<QuestStateDto>('quest_refresh_calendar'),
  },

  google: {
    clientStatus: () => invoke<GoogleClientStatus>('google_client_status'),
    saveClient: (clientId: string, clientSecret: string) =>
      invoke<GoogleClientStatus>('google_save_client', { clientId, clientSecret }),
    importCredentialsText: (text: string) =>
      invoke<GoogleClientStatus>('google_import_credentials_text', { text }),
    importCredentialsFile: (path: string) =>
      invoke<GoogleClientStatus>('google_import_credentials_file', { path }),
    connect: () => invoke<QuestStateDto>('google_connect'),
    cancelConnect: () => invoke<boolean>('google_cancel_connect'),
    disconnect: () => invoke<QuestStateDto>('google_disconnect'),
    syncNow: () => invoke<QuestStateDto>('google_sync_now'),
  },

  updater: {
    state: () => invoke<UpdaterStateDto>('updater_state'),
    check: (force: boolean) => invoke<UpdateCheckDto>('updater_check', { force }),
    download: (mode: 'now' | 'next_launch') =>
      invoke<UpdateDownloadDto>('updater_download', { mode }),
    snooze: (hours?: number) =>
      invoke<UpdaterStateDto>('updater_snooze', { hours: hours ?? null }),
  },

  hub: {
    open: (kind: GoogleHubKind, bounds: HubBounds) =>
      invoke<GoogleHubStatus>('google_hub_open', {
        kind,
        x: bounds.x,
        y: bounds.y,
        width: bounds.width,
        height: bounds.height,
      }),
    syncBounds: (kind: GoogleHubKind, bounds: HubBounds) =>
      invoke<GoogleHubStatus>('google_hub_sync_bounds', {
        kind,
        x: bounds.x,
        y: bounds.y,
        width: bounds.width,
        height: bounds.height,
      }),
    hide: (kind?: GoogleHubKind) =>
      invoke<GoogleHubStatus>('google_hub_hide', { kind: kind ?? null }),
    back: (kind: GoogleHubKind) => invoke<void>('google_hub_back', { kind }),
    reload: (kind: GoogleHubKind) => invoke<void>('google_hub_reload', { kind }),
    focus: (kind: GoogleHubKind) => invoke<void>('google_hub_focus', { kind }),
    status: () => invoke<GoogleHubStatus>('google_hub_status'),
  },

  shortcut: {
    set: (spec: ShortcutSpec) => invoke<ShortcutStatus>('set_workspace_shortcut', { spec }),
    get: () => invoke<ShortcutStatus>('get_workspace_shortcut'),
  },

  projects: {
    list: () => invoke<ProjectListResult>('list_projects'),
    create: (name: string) => invoke<ProjectSummary>('create_project', { name }),
    setCover: (project: string, sourcePath: string) =>
      invoke<ProjectCoverResult>('set_project_cover', { project, sourcePath }),
    clearCover: (project: string) => invoke<boolean>('clear_project_cover', { project }),
    toggleFavorite: (project: string, favorite?: boolean) =>
      invoke<boolean>('toggle_project_favorite', { project, favorite: favorite ?? null }),
    hibernate: (project: string) => invoke<HibernateResult>('hibernate_project', { project }),
    remove: (projects: string[]) => invoke<DeleteResult>('delete_projects', { projects }),
    changeLogPath: (newPath: string) =>
      invoke<ChangeLogPathResult>('change_log_path', { newPath }),
    listImages: (project: string, limit?: number) =>
      invoke<string[]>('list_project_images', { project, limit: limit ?? null }),
    workspaceData: (project: string) =>
      invoke<ProjectWorkspaceData>('get_project_workspace_data', { project }),
    addSpecialty: (project: string, tag: string) =>
      invoke<void>('add_project_specialty', { project, tag }),
    removeSpecialty: (project: string, tag: string) =>
      invoke<boolean>('remove_project_specialty', { project, tag }),
    emptyTrash: (project: string) => invoke<number>('empty_project_trash', { project }),
    exportBackup: (project: string) => invoke<string>('export_project_backup', { project }),
    clearAllRelations: () => invoke<number>('clear_all_relations'),
  },

  tools: {
    list: (scope: string) => invoke<WorkspaceTool[]>('list_workspace_tools', { scope }),
    listMerged: (project: string) =>
      invoke<WorkspaceTool[]>('list_merged_workspace_tools', { project }),
    create: (scope: string, title: string, kind: string, path: string) =>
      invoke<WorkspaceTool>('create_workspace_tool', { scope, title, kind, path }),
    update: (id: number, title: string, kind: string, path: string) =>
      invoke<WorkspaceTool>('update_workspace_tool', { id, title, kind, path }),
    remove: (id: number) => invoke<boolean>('delete_workspace_tool', { id }),
    importFrom: (fromScope: string, toScope: string) =>
      invoke<number>('import_workspace_tools', { fromScope, toScope }),
  },

  bookmarks: {
    list: (scope: string) => invoke<Bookmark[]>('list_bookmarks', { scope }),
    listAll: () => invoke<Bookmark[]>('list_all_bookmarks'),
    create: (input: BookmarkCreateInput) =>
      invoke<Bookmark>('create_bookmark', {
        title: input.title,
        kind: input.kind,
        target: input.target,
        icon: input.icon ?? null,
        color: input.color ?? null,
        scope: input.scope ?? null,
      }),
    update: (id: string, patch: BookmarkUpdateInput) =>
      invoke<Bookmark>('update_bookmark', {
        id,
        title: patch.title ?? null,
        kind: patch.kind ?? null,
        target: patch.target ?? null,
        icon: patch.icon ?? null,
        color: patch.color ?? null,
        scope: patch.scope ?? null,
      }),
    remove: (id: string) => invoke<boolean>('delete_bookmark', { id }),
    reorder: (orderedIds: string[]) =>
      invoke<Bookmark[]>('reorder_bookmarks', { orderedIds }),
    resolveIcon: (id: string) => invoke<Bookmark | null>('resolve_bookmark_icon', { id }),
  },

  settings: {
    get: (key: string) => invoke<string | null>('get_app_setting', { key }),
    set: (key: string, value: string) => invoke<boolean>('set_app_setting', { key, value }),
  },

  backups: {
    createFull: () => invoke<BackupEntry>('create_app_backup'),
    list: () => invoke<BackupEntry[]>('list_app_backups'),
    restore: (path: string) => invoke<Record<string, unknown>>('restore_app_backup', { path }),
  },

  explorer: {
    scan: (project: string) => invoke<ScanReport>('scan_project_files', { project }),
    startWatch: (project: string) => invoke<void>('start_project_watch', { project }),
    stopWatch: (project: string) => invoke<void>('stop_project_watch', { project }),
    listItems: (
      project: string,
      collection: string,
      opts?: { currentRel?: string; scope?: string; date?: string; limit?: number },
    ) =>
      invoke<ExplorerItem[]>('list_explorer_items', {
        project,
        collection,
        currentRel: opts?.currentRel ?? null,
        scope: opts?.scope ?? null,
        date: opts?.date ?? null,
        limit: opts?.limit ?? null,
      }),
    preview: (project: string, path: string) =>
      invoke<PreviewDetails>('get_item_preview', { project, path }),
    overview: (project: string) => invoke<ExplorerOverview>('get_explorer_overview', { project }),
    projectMap: (project: string) => invoke<ProjectMap>('get_project_map', { project }),
    tags: (project: string) => invoke<TagStat[]>('get_project_tags', { project }),
    applyTags: (project: string, paths: string[], tagsIn: string[]) =>
      invoke<number>('apply_tags_to_paths', { project, paths, tagsIn }),
    setProjectTags: (project: string, tagsIn: string[]) =>
      invoke<string[]>('set_project_tags', { project, tagsIn }),
    folderMatrix: (project: string) =>
      invoke<FolderSpecialtiesMatrix>('get_folder_specialties_matrix', { project }),
    addFolderSpecialty: (project: string, tag: string) =>
      invoke<string>('add_folder_specialty', { project, tag }),
    setFolderSpecialties: (project: string, relPaths: string[], tagsIn: string[]) =>
      invoke<number>('set_folder_specialties', { project, relPaths, tagsIn }),
    removeFolderSpecialty: (project: string, tag: string) =>
      invoke<boolean>('remove_folder_specialty', { project, tag }),
    toggleFavorite: (project: string, paths: string[], favorite?: boolean) =>
      invoke<FavoriteOutcome>('toggle_item_favorite', {
        project,
        paths,
        favorite: favorite ?? null,
      }),
    createFolder: (project: string, targetRel: string, name: string) =>
      invoke<FileOpOutcome>('create_folder', { project, targetRel, name }),
    addExternalFiles: (project: string, targetRel: string, sources: string[]) =>
      invoke<FileOpOutcome>('add_external_files', { project, targetRel, sources }),
    copyMove: (project: string, paths: string[], targetRel: string, cut: boolean) =>
      invoke<FileOpOutcome>('copy_move_items', { project, paths, targetRel, cut }),
    rename: (project: string, path: string, newName: string) =>
      invoke<RenameOutcome>('rename_item', { project, path, newName }),
    softDelete: (project: string, paths: string[]) =>
      invoke<FileOpOutcome>('soft_delete_items', { project, paths }),
    restore: (project: string, binPaths: string[]) =>
      invoke<FileOpOutcome>('restore_recycled_items', { project, binPaths }),
    emptyRecycleBin: (project: string, binPaths?: string[]) =>
      invoke<FileOpOutcome>('empty_recycle_bin_items', { project, binPaths: binPaths ?? null }),
    openFile: (project: string, path: string, action?: 'open' | 'reveal') =>
      invoke<string | null>('open_file_record', { project, path, action: action ?? null }),
    printItem: (project: string, path: string) =>
      invoke<boolean>('print_explorer_item', { project, path }),
    deleteActivity: (project: string, opts: { ids?: number[]; clearAll?: boolean }) =>
      invoke<number>('delete_activity_log', {
        project,
        ids: opts.ids ?? null,
        clearAll: opts.clearAll ?? null,
      }),
    getViewState: (project: string) => invoke<ProjectViewState>('get_view_state', { project }),
    saveViewState: (input: ProjectViewStateInput) =>
      invoke<ProjectViewState>('save_view_state', { input }),
  },

  search: {
    run: (project: string, query: string, mode: string, fileType: string, limit?: number) =>
      invoke<SearchResponse>('search_files', {
        project,
        query,
        mode,
        fileType,
        limit: limit ?? null,
      }),
    getState: (project: string) =>
      invoke<ProjectSearchState>('get_search_state', { project }),
    saveState: (project: string, query: string, mode: string, fileType: string) =>
      invoke<ProjectSearchState>('save_search_state', { project, query, mode, fileType }),
    listSaved: (project: string) =>
      invoke<SavedSearch[]>('list_saved_searches', { project }),
    save: (project: string, query: string, mode: string) =>
      invoke<SavedSearch[]>('save_search', { project, query, mode }),
    deleteSaved: (project: string, query: string, mode: string) =>
      invoke<SavedSearch[]>('delete_saved_search', { project, query, mode }),
    history: (project: string, limit?: number) =>
      invoke<SearchHistoryItem[]>('list_search_history', { project, limit: limit ?? null }),
    recordHistory: (project: string, query: string, mode: string) =>
      invoke<SearchHistoryItem[]>('record_search_history', { project, query, mode }),
    clearHistory: (project: string) =>
      invoke<number>('clear_search_history', { project }),
  },

  preview: {
    pdfPage: (path: string, page: number, maxSide?: number) =>
      invoke<PdfPageRender>('preview_pdf_page', { path, page, maxSide: maxSide ?? null }),
    image: (path: string) => invoke<ImagePreview>('preview_image', { path }),
    text: (path: string, maxBytes?: number) =>
      invoke<TextPreview>('preview_text', { path, maxBytes: maxBytes ?? null }),
    wordText: (path: string) => invoke<WordText>('preview_word_text', { path }),
    exportPdf: (path: string) => invoke<OfficePdfResult>('export_office_pdf', { path }),
    excelPage: (path: string, sheet: string | null, startRow: number, rowCount: number) =>
      invoke<ExcelPage>('excel_page', { path, sheet, startRow, rowCount }),
    videoInfo: (path: string) => invoke<VideoInfo>('video_info', { path }),
    extractPoster: (path: string) =>
      invoke<string | null>('extract_video_poster', { path }),
  },

  archive: {
    list: (path: string, password?: string) =>
      invoke<ArchiveListing>('archive_list', { path, password: password ?? null }),
    extract: (path: string, entries?: string[] | null, password?: string) =>
      invoke<ArchiveExtractResult>('archive_extract', {
        path,
        entries: entries && entries.length > 0 ? entries : null,
        password: password ?? null,
      }),
  },

  cad: {
    windowContext: () => invoke<CadWindowContext | null>('cad_window_context'),
    openViewer: (path: string) => invoke<CadOpenViewerResult>('cad_open_viewer', { path }),
    closeViewer: () => invoke<void>('cad_close_viewer'),
    loadDocument: (path: string, forceReload?: boolean) =>
      invoke<CadLoadState>('cad_load_document', {
        path,
        forceReload: forceReload ?? null,
      }),
    clearCacheReload: (path: string) =>
      invoke<CadLoadState>('cad_clear_cache_reload', { path }),
    viewportBuffer: (sha1: string, req: CadViewportRequest) =>
      invoke<CadViewportBytes>('cad_viewport_buffer', { sha1, req }),
    osnap: (sha1: string, req: CadSnapRequest) =>
      invoke<CadSnapResult | null>('cad_osnap', { sha1, req }),
    pickBlock: (sha1: string, req: CadPickBlockRequest) =>
      invoke<CadPickedBlockDto | null>('cad_pick_block', { sha1, req }),
    selectSimilar: (sha1: string, req: CadSelectSimilarRequest) =>
      invoke<CadSelectSimilarResult>('cad_select_similar', { sha1, req }),
    blockSchedule: (sha1: string, req: CadBlockScheduleRequest) =>
      invoke<CadBlockScheduleResult>('cad_block_schedule', { sha1, req }),
    matchLegend: (sha1: string, visibleLayers?: string[] | null) =>
      invoke<CadLegendMatchResult>('cad_match_legend', {
        sha1,
        visibleLayers: visibleLayers ?? null,
      }),
    exportQsSchedule: (sha1: string, req: CadQsExportRequest) =>
      invoke<CadExportResult>('cad_export_qs_schedule', { sha1, req }),
    spaceImages: (sha1: string, space?: string | null, visibleLayers?: string[] | null) =>
      invoke<CadSpaceImageDto[]>('cad_space_images', {
        sha1,
        space: space ?? null,
        visibleLayers: visibleLayers ?? null,
      }),
    loadMarkups: (sha1: string) => invoke<CadMarkup[]>('cad_load_markups', { sha1 }),
    saveMarkups: (sha1: string, defaultSpace: string, markups: CadMarkup[]) =>
      invoke<CadMarkup[]>('cad_save_markups', { sha1, defaultSpace, markups }),
    clearMarkups: (sha1: string) => invoke<boolean>('cad_clear_markups', { sha1 }),
    exportPdf: (sha1: string, options: CadExportOptions) =>
      invoke<CadExportResult>('cad_export_pdf', { sha1, options }),
    exportPng: (sha1: string, options: CadExportOptions) =>
      invoke<CadExportResult>('cad_export_png', { sha1, options }),
    print: (sha1: string, options: CadExportOptions) =>
      invoke<CadExportResult>('cad_print', { sha1, options }),
    openInAutoCad: (path: string) => invoke<void>('cad_open_in_autocad', { path }),
    converterStatus: () => invoke<CadConverterStatus>('cad_converter_status'),
    setConverterPath: (path: string) =>
      invoke<CadConverterStatus>('cad_set_converter_path', { path }),
    fastPreview: (path: string) => invoke<CadFastPreview>('cad_fast_preview', { path }),
    prewarmStatus: () => invoke<CadPrewarmStatus>('cad_prewarm_status'),
    setResourceMode: (mode: CadResourceMode) =>
      invoke<CadPrewarmStatus>('cad_set_resource_mode', { mode }),
  },

  logMap: {
    layout: (scope: string, project?: string | null) =>
      invoke<MapLayout>('log_map_layout', { scope, project: project ?? null }),
    cached: (scope: string, project?: string | null) =>
      invoke<MapLayout | null>('log_map_cached', { scope, project: project ?? null }),
    watch: (scope: string, project?: string | null) =>
      invoke<string>('log_map_watch', { scope, project: project ?? null }),
    unwatch: (scope: string, project?: string | null) =>
      invoke<void>('log_map_unwatch', { scope, project: project ?? null }),
  },

  relations: {
    list: (project: string) => invoke<RelationsViewDto>('relations_list', { project }),
    get: (project: string, treeId: string) =>
      invoke<RelationTreeDto>('relations_get', { project, treeId }),
    projectFiles: (project: string) =>
      invoke<ProjectFileEntry[]>('relations_project_files', { project }),
    createTree: (project: string, name: string, description?: string | null) =>
      invoke<RelationTreeDto>('relations_create_tree', {
        project,
        name,
        description: description ?? null,
      }),
    updateTree: (
      project: string,
      treeId: string,
      patch: { name?: string | null; description?: string | null; layoutMode?: string | null },
    ) =>
      invoke<RelationTreeDto>('relations_update_tree', {
        project,
        treeId,
        name: patch.name ?? null,
        description: patch.description ?? null,
        layoutMode: patch.layoutMode ?? null,
      }),
    deleteTree: (project: string, treeId: string) =>
      invoke<void>('relations_delete_tree', { project, treeId }),
    addNode: (project: string, treeId: string, path: string, label?: string | null) =>
      invoke<RelationTreeDto>('relations_add_node', {
        project,
        treeId,
        path,
        label: label ?? null,
      }),
    removeNode: (project: string, treeId: string, nodeId: string) =>
      invoke<RelationTreeDto>('relations_remove_node', { project, treeId, nodeId }),
    setRoot: (project: string, treeId: string, nodeId: string) =>
      invoke<RelationTreeDto>('relations_set_root', { project, treeId, nodeId }),
    updateNode: (
      project: string,
      treeId: string,
      nodeId: string,
      patch: {
        label?: string | null;
        note?: string | null;
        x?: number | null;
        y?: number | null;
      },
    ) =>
      invoke<RelationTreeDto>('relations_update_node', {
        project,
        treeId,
        nodeId,
        label: patch.label ?? null,
        note: patch.note ?? null,
        x: patch.x ?? null,
        y: patch.y ?? null,
      }),
    relocateNode: (project: string, treeId: string, nodeId: string, newPath: string) =>
      invoke<RelationTreeDto>('relations_relocate_node', {
        project,
        treeId,
        nodeId,
        newPath,
      }),
    addEdge: (
      project: string,
      treeId: string,
      sourceId: string,
      targetId: string,
      relationType: string,
      note?: string | null,
    ) =>
      invoke<RelationTreeDto>('relations_add_edge', {
        project,
        treeId,
        sourceId,
        targetId,
        relationType,
        note: note ?? null,
      }),
    updateEdge: (
      project: string,
      treeId: string,
      edgeId: string,
      relationType: string,
      note?: string | null,
      reverse?: boolean,
    ) =>
      invoke<RelationTreeDto>('relations_update_edge', {
        project,
        treeId,
        edgeId,
        relationType,
        note: note ?? null,
        reverse: reverse ?? false,
      }),
    deleteEdge: (project: string, treeId: string, edgeId: string) =>
      invoke<RelationTreeDto>('relations_delete_edge', { project, treeId, edgeId }),
    linkFiles: (
      project: string,
      pathA: string,
      pathB: string,
      relationType?: string | null,
      note?: string | null,
    ) =>
      invoke<RelationTreeDto>('relations_link_files', {
        project,
        pathA,
        pathB,
        relationType: relationType ?? null,
        note: note ?? null,
      }),
    exportJson: (project: string, treeId?: string | null) =>
      invoke<string>('relations_export_json', { project, treeId: treeId ?? null }),
    importJson: (project: string, jsonText: string) =>
      invoke<RelationsViewDto>('relations_import_json', { project, jsonText }),
  },

  print: {
    plan: (paths: string[], opts: PrintOptions, project?: string | null) =>
      invoke<PrintPlan>('print_files_plan', { project: project ?? null, paths, opts }),
    job: (paths: string[], opts: PrintOptions, project?: string | null) =>
      invoke<PrintJobResult>('print_files_job', { project: project ?? null, paths, opts }),
  },

  sync: {
    exportTree: (project?: string | null) =>
      invoke<ExportTree>('sync_export_tree', { project: project ?? null }),
    listExports: () => invoke<string[]>('sync_list_exports'),
    cancel: (jobId: string) => invoke<boolean>('sync_cancel', { jobId }),
    export: (
      jobId: string,
      selection: ExportSelection,
      options: SyncExportOptions,
      password?: string | null,
    ) => invoke<ExportResult>('sync_export', { jobId, selection, options, password: password ?? null }),
    inspectZip: (zipPath: string) =>
      invoke<ImportInspection>('sync_inspect_zip', { zipPath }),
    import: (
      jobId: string,
      zipPath: string,
      selection: ImportSelection,
      options: ImportOptions,
    ) => invoke<ImportResult>('sync_import', { jobId, zipPath, selection, options }),
  },

  /**
   * Subscribes to the global launcher hotkey event emitted by the Rust platform hook.
   * The Rust side emits `rasd://toggle-palette`; the legacy `rasd://toggle-launcher`
   * name is also observed for forward/backward compatibility.
   */
  async onToggleLauncher(handler: () => void): Promise<() => void> {
    if (!isTauri()) return () => undefined;
    try {
      const { listen } = await import('@tauri-apps/api/event');
      const disposers: Array<() => void> = [];
      for (const eventName of ['rasd://toggle-palette', 'rasd://toggle-launcher']) {
        try {
          const unlisten = await listen(eventName, () => handler());
          disposers.push(() => {
            try {
              unlisten();
            } catch {
              // listener already disposed
            }
          });
        } catch {
          // this event name is unavailable — keep the other one
        }
      }
      return () => {
        for (const dispose of disposers) dispose();
      };
    } catch {
      return () => undefined;
    }
  },

  /** Subscribes to debounced watcher / manual scan completion batches for a project. */
  async onFilesChanged(handler: (payload: FilesChangedPayload) => void): Promise<() => void> {
    if (!isTauri()) return () => undefined;
    try {
      const { listen } = await import('@tauri-apps/api/event');
      const unlisten = await listen<FilesChangedPayload>('rasd://project-files-changed', (event) =>
        handler(event.payload),
      );
      return () => {
        try {
          unlisten();
        } catch {
          // listener already disposed
        }
      };
    } catch {
      return () => undefined;
    }
  },

  /** Subscribes to periodic scan progress while the parallel indexer walks a project. */
  async onScanProgress(handler: (payload: ScanProgressPayload) => void): Promise<() => void> {
    if (!isTauri()) return () => undefined;
    try {
      const { listen } = await import('@tauri-apps/api/event');
      const unlisten = await listen<ScanProgressPayload>('rasd://scan-progress', (event) =>
        handler(event.payload),
      );
      return () => {
        try {
          unlisten();
        } catch {
          // listener already disposed
        }
      };
    } catch {
      return () => undefined;
    }
  },

  async onLogMapChanged(handler: (payload: LogMapChangedPayload) => void): Promise<() => void> {
    if (!isTauri()) return () => undefined;
    try {
      const { listen } = await import('@tauri-apps/api/event');
      const unlisten = await listen<LogMapChangedPayload>('rasd://log-map-changed', (event) =>
        handler(event.payload),
      );
      return () => {
        try {
          unlisten();
        } catch {
          // listener already disposed
        }
      };
    } catch {
      return () => undefined;
    }
  },

  async onSyncProgress(handler: (payload: SyncProgressPayload) => void): Promise<() => void> {
    if (!isTauri()) return () => undefined;
    try {
      const { listen } = await import('@tauri-apps/api/event');
      const unlisten = await listen<SyncProgressPayload>('rasd://sync-progress', (event) =>
        handler(event.payload),
      );
      return () => {
        try {
          unlisten();
        } catch {
          // listener already disposed
        }
      };
    } catch {
      return () => undefined;
    }
  },

  async onSyncRescanDone(handler: (payload: SyncRescanDonePayload) => void): Promise<() => void> {
    if (!isTauri()) return () => undefined;
    try {
      const { listen } = await import('@tauri-apps/api/event');
      const unlisten = await listen<SyncRescanDonePayload>('rasd://sync-rescan-done', (event) =>
        handler(event.payload),
      );
      return () => {
        try {
          unlisten();
        } catch {
          // listener already disposed
        }
      };
    } catch {
      return () => undefined;
    }
  },

  /** Subscribes to every quest/profile/calendar/sync state emission. */
  async onQuestUpdated(handler: (payload: QuestStateDto) => void): Promise<() => void> {
    if (!isTauri()) {
      const listener = (event: Event) => {
        const detail = (event as CustomEvent<BrowserQuestUpdatedDetail>).detail;
        if (detail?.state) handler(detail.state);
      };
      window.addEventListener('rasd-browser-quest-updated', listener);
      return () => window.removeEventListener('rasd-browser-quest-updated', listener);
    }
    try {
      const { listen } = await import('@tauri-apps/api/event');
      const unlisten = await listen<QuestStateDto>('rasd://quest-updated', (event) =>
        handler(event.payload),
      );
      return () => {
        try {
          unlisten();
        } catch {
          // listener already disposed
        }
      };
    } catch {
      return () => undefined;
    }
  },

  /** Subscribes to verified installer download progress (desktop only). */
  async onUpdaterProgress(handler: (payload: UpdateProgressPayload) => void): Promise<() => void> {
    if (!isTauri()) return () => undefined;
    try {
      const { listen } = await import('@tauri-apps/api/event');
      const unlisten = await listen<UpdateProgressPayload>('rasd://update-progress', (event) =>
        handler(event.payload),
      );
      return () => {
        try {
          unlisten();
        } catch {
          // listener already disposed
        }
      };
    } catch {
      return () => undefined;
    }
  },

  /** Subscribes to main-window close requests (tray / full exit modal). */
  async onCloseRequested(handler: (payload: CloseRequestedPayload) => void): Promise<() => void> {
    if (!isTauri()) {
      const listener = (event: Event) => {
        const detail = (event as CustomEvent<CloseRequestedPayload>).detail;
        handler({ busyTasks: Array.isArray(detail?.busyTasks) ? detail.busyTasks : [] });
      };
      window.addEventListener('rasd-browser-close-requested', listener);
      return () => window.removeEventListener('rasd-browser-close-requested', listener);
    }
    try {
      const { listen } = await import('@tauri-apps/api/event');
      const unlisten = await listen<CloseRequestedPayload>('rasd://close-requested', (event) =>
        handler({ busyTasks: Array.isArray(event.payload?.busyTasks) ? event.payload.busyTasks : [] }),
      );
      return () => {
        try {
          unlisten();
        } catch {
          // listener already disposed
        }
      };
    } catch {
      return () => undefined;
    }
  },
};

export type RasdBridge = typeof bridge;

/** Raw little-endian `RASD` viewport frame returned by `cad_viewport_buffer`. */
export type CadViewportBytes = ArrayBuffer | Uint8Array | number[];
