// Global shell store (Zustand): language, theme engine state, active workspace,
// screen (welcome | home), global modals, live backend telemetry and toasts.
// Persisted keys mirror the Python/Stitch conventions: rasd_theme, rasd_mode,
// rasd_active_ws, rasd_lang.

import { create } from 'zustand';
import { bridge, isTauri } from '../lib/bridge';
import { applyDocumentLang, isLang, LANG_STORAGE_KEY } from '../lib/i18n';
import {
  ALL_THEME_IDS,
  applyThemeToDocument,
  getThemePreset,
  isHexColor,
  isThemeId,
  normalizeHex,
} from '../lib/theme';
import {
  WORKSPACE_IDS,
  type AppInfo,
  type ConfigMap,
  type DbStatus,
  type KeyboardIndicators,
  type Lang,
  type ModalId,
  type PrinterInfo,
  type ShortcutStatus,
  type SystemSnapshot,
  type ThemeId,
  type ThemeMode,
  type ToastItem,
  type ToastKind,
  type WorkspaceId,
} from '../lib/types';

const LS = {
  theme: 'rasd_theme',
  mode: 'rasd_mode',
  ws: 'rasd_active_ws',
  accent: 'rasd_custom_accent',
  lang: LANG_STORAGE_KEY,
  shortcut: 'rasd_launcher_shortcut',
} as const;

function readLS(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeLS(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    // storage unavailable — preferences stay in memory for this session
  }
}

interface InitialPrefs {
  themeId: ThemeId;
  mode: ThemeMode;
  customAccent: string | null;
  lang: Lang;
  activeWs: WorkspaceId;
}

function readInitialPrefs(): InitialPrefs {
  const rawTheme = readLS(LS.theme);
  const themeId: ThemeId = isThemeId(rawTheme) ? rawTheme : 'rasd-cyber';
  const mode: ThemeMode = readLS(LS.mode) === 'light' ? 'light' : 'dark';
  const rawAccent = readLS(LS.accent);
  const customAccent = isHexColor(rawAccent) ? normalizeHex(rawAccent) : null;
  const rawLang = readLS(LS.lang);
  const lang: Lang = isLang(rawLang) ? rawLang : 'ar';
  const rawWs = readLS(LS.ws);
  const activeWs: WorkspaceId = (WORKSPACE_IDS as readonly string[]).includes(rawWs ?? '')
    ? (rawWs as WorkspaceId)
    : '1';
  return { themeId, mode, customAccent, lang, activeWs };
}

const initialPrefs = readInitialPrefs();
const initialApplied = applyThemeToDocument(
  initialPrefs.themeId,
  initialPrefs.mode,
  initialPrefs.customAccent,
);
applyDocumentLang(initialPrefs.lang);
document.documentElement.dataset.rasdWs = initialPrefs.activeWs;

let toastSeq = 0;

export type BootPhase = 'idle' | 'running';

export interface AppStore {
  // Screen
  screen: 'welcome' | 'home';
  bootPhase: BootPhase;
  passwordEnabled: boolean;

  // Preferences
  lang: Lang;
  themeId: ThemeId;
  mode: ThemeMode;
  customAccent: string | null;
  c1: string;
  c2: string;
  themeLabel: string;
  activeWs: WorkspaceId;

  // Overlays
  launcherOpen: boolean;
  settingsOpen: boolean;
  modal: ModalId | null;
  bookmarksManagerOpen: boolean;
  /** When set, the bookmark editor modal edits this bookmark id. */
  bookmarkEditId: string | null;

  // Backend state
  loading: boolean;
  appInfo: AppInfo | null;
  dbStatus: DbStatus | null;
  snapshot: SystemSnapshot | null;
  keyboard: KeyboardIndicators | null;
  printers: PrinterInfo[];
  shortcut: ShortcutStatus | null;
  config: ConfigMap;
  backendError: string | null;

  // Toasts
  toasts: ToastItem[];

  // Screen actions
  enterHome: () => void;
  goWelcome: () => void;
  startBoot: () => void;
  finishBoot: () => void;
  cancelBoot: () => void;
  setPasswordEnabled: (enabled: boolean) => void;

  // Preference actions
  setLang: (lang: Lang) => void;
  toggleLang: () => void;
  setTheme: (themeId: ThemeId) => void;
  cycleTheme: () => void;
  setMode: (mode: ThemeMode) => void;
  toggleMode: () => void;
  setCustomAccent: (hex: string | null) => void;
  setActiveWs: (ws: WorkspaceId) => void;

  // Overlay actions
  setLauncherOpen: (open: boolean) => void;
  toggleLauncher: () => void;
  setSettingsOpen: (open: boolean) => void;
  setModal: (modal: ModalId | null) => void;
  openBookmarkEditor: (id: string | null) => void;
  closeBookmarkEditor: () => void;
  setBookmarksManagerOpen: (open: boolean) => void;
  closeAllOverlays: () => void;

  // Backend actions
  bootstrap: () => Promise<void>;
  refreshAppInfo: () => Promise<void>;
  refreshConfig: () => Promise<void>;
  saveConfigKey: (key: string, value: unknown) => Promise<boolean>;
  refreshTelemetry: () => Promise<void>;
  refreshPrinters: () => Promise<void>;
  refreshShortcut: () => Promise<void>;
  applyShortcut: (raw: string) => Promise<ShortcutStatus | null>;
  refreshDbStatus: () => Promise<void>;

  // Toasts
  pushToast: (kind: ToastKind, message: string) => void;
  dismissToast: (id: number) => void;
}

function applyAndPersistTheme(themeId: ThemeId, mode: ThemeMode, customAccent: string | null) {
  const applied = applyThemeToDocument(themeId, mode, customAccent);
  writeLS(LS.theme, themeId);
  writeLS(LS.mode, mode);
  writeLS(LS.accent, customAccent);
  return applied;
}

export function parseShortcutInput(
  raw: string,
): { key: string; ctrl: boolean; alt: boolean; shift: boolean; win: boolean } | null {
  const parts = raw
    .split('+')
    .map((p) => p.trim())
    .filter((p) => p.length > 0);
  if (parts.length === 0) return null;
  const key = parts[parts.length - 1];
  const spec = { key, ctrl: false, alt: false, shift: false, win: false };
  for (const mod of parts.slice(0, -1)) {
    switch (mod.toLowerCase()) {
      case 'win':
      case 'windows':
      case 'super':
      case 'meta':
        spec.win = true;
        break;
      case 'ctrl':
      case 'control':
        spec.ctrl = true;
        break;
      case 'alt':
        spec.alt = true;
        break;
      case 'shift':
        spec.shift = true;
        break;
      default:
        return null;
    }
  }
  return spec;
}

/** Persists the chosen launcher combo to config.json + localStorage (best effort). */
export async function persistLauncherShortcut(raw: string): Promise<void> {
  const trimmed = raw.trim();
  if (!trimmed) return;
  writeLS(LS.shortcut, trimmed);
  try {
    await bridge.config.setKey('quick_palette_shortcut', trimmed);
  } catch {
    // config persistence is best effort; the global hook status is reported separately
  }
}

export const useAppStore = create<AppStore>((set, get) => ({
  screen: 'welcome',
  bootPhase: 'idle',
  passwordEnabled: false,

  lang: initialPrefs.lang,
  themeId: initialPrefs.themeId,
  mode: initialPrefs.mode,
  customAccent: initialPrefs.customAccent,
  c1: initialApplied.c1,
  c2: initialApplied.c2,
  themeLabel: initialApplied.label,
  activeWs: initialPrefs.activeWs,

  launcherOpen: false,
  settingsOpen: false,
  modal: null,
  bookmarksManagerOpen: false,
  bookmarkEditId: null,

  loading: true,
  appInfo: null,
  dbStatus: null,
  snapshot: null,
  keyboard: null,
  printers: [],
  shortcut: null,
  config: {},
  backendError: null,

  toasts: [],

  // -------------------------------------------------------------------------
  // Screen
  // -------------------------------------------------------------------------

  enterHome: () => set({ screen: 'home', bootPhase: 'idle', launcherOpen: false }),
  goWelcome: () => set({ screen: 'welcome', bootPhase: 'idle', launcherOpen: false, modal: null }),
  startBoot: () => set({ bootPhase: 'running' }),
  finishBoot: () => set({ screen: 'home', bootPhase: 'idle' }),
  cancelBoot: () => set({ bootPhase: 'idle' }),
  setPasswordEnabled: (enabled) => set({ passwordEnabled: enabled }),

  // -------------------------------------------------------------------------
  // Preferences
  // -------------------------------------------------------------------------

  setLang: (lang) => {
    applyDocumentLang(lang);
    writeLS(LS.lang, lang);
    set({ lang });
  },

  toggleLang: () => {
    const next: Lang = get().lang === 'ar' ? 'en' : 'ar';
    get().setLang(next);
  },

  setTheme: (themeId) => {
    const applied = applyAndPersistTheme(themeId, get().mode, get().customAccent);
    set({ themeId, c1: applied.c1, c2: applied.c2, themeLabel: applied.label });
  },

  cycleTheme: () => {
    const current = get().themeId;
    const idx = ALL_THEME_IDS.indexOf(current);
    const next = ALL_THEME_IDS[(idx + 1) % ALL_THEME_IDS.length];
    get().setTheme(next);
  },

  setMode: (mode) => {
    const applied = applyAndPersistTheme(get().themeId, mode, get().customAccent);
    set({ mode, c1: applied.c1, c2: applied.c2, themeLabel: applied.label });
  },

  toggleMode: () => {
    get().setMode(get().mode === 'dark' ? 'light' : 'dark');
  },

  setCustomAccent: (hex) => {
    const normalized = hex && isHexColor(hex) ? normalizeHex(hex) : null;
    const applied = applyAndPersistTheme(get().themeId, get().mode, normalized);
    set({ customAccent: normalized, c1: applied.c1, c2: applied.c2, themeLabel: applied.label });
  },

  setActiveWs: (ws) => {
    writeLS(LS.ws, ws);
    document.documentElement.dataset.rasdWs = ws;
    set({ activeWs: ws });
  },

  // -------------------------------------------------------------------------
  // Overlays
  // -------------------------------------------------------------------------

  setLauncherOpen: (open) => set({ launcherOpen: open }),
  toggleLauncher: () => set((s) => ({ launcherOpen: !s.launcherOpen })),
  setSettingsOpen: (open) => set({ settingsOpen: open }),
  setModal: (modal) => set({ modal }),
  openBookmarkEditor: (id) => set({ bookmarkEditId: id, modal: 'bookmarkEdit' }),
  closeBookmarkEditor: () => set({ bookmarkEditId: null, modal: null }),
  setBookmarksManagerOpen: (open) => set({ bookmarksManagerOpen: open }),
  closeAllOverlays: () =>
    set((s) => {
      if (s.modal === 'bookmarkEdit') return { modal: null, bookmarkEditId: null };
      return { modal: null, settingsOpen: false, bookmarksManagerOpen: false, launcherOpen: false };
    }),

  // -------------------------------------------------------------------------
  // Backend
  // -------------------------------------------------------------------------

  bootstrap: async () => {
    set({ loading: true });
    const results = await Promise.allSettled([
      bridge.app.info(),
      bridge.app.dbStatus(),
      bridge.config.getAll(),
      bridge.platform.snapshot(),
      bridge.platform.keyboardIndicators(),
      bridge.shortcut.get(),
      bridge.security.passwordEnabled(),
    ]);
    const [infoR, dbR, cfgR, snapR, kbR, scR, pwR] = results;
    let backendError: string | null = null;
    const firstError = results.find((r): r is PromiseRejectedResult => r.status === 'rejected');
    if (firstError) {
      backendError = firstError.reason instanceof Error ? firstError.reason.message : String(firstError.reason);
    }
    set({
      loading: false,
      appInfo: infoR.status === 'fulfilled' ? infoR.value : null,
      dbStatus: dbR.status === 'fulfilled' ? dbR.value : null,
      config: cfgR.status === 'fulfilled' ? cfgR.value : {},
      snapshot: snapR.status === 'fulfilled' ? snapR.value : null,
      keyboard: kbR.status === 'fulfilled' ? kbR.value : null,
      shortcut: scR.status === 'fulfilled' ? scR.value : null,
      passwordEnabled: pwR.status === 'fulfilled' ? pwR.value : false,
      backendError,
    });

    // Restore the persisted launcher combo into the native hook (config.json wins over LS).
    const cfgShortcut =
      cfgR.status === 'fulfilled' && typeof cfgR.value.quick_palette_shortcut === 'string'
        ? cfgR.value.quick_palette_shortcut
        : null;
    const rawShortcut = cfgShortcut ?? readLS(LS.shortcut) ?? 'Win+Space';
    const parsed = parseShortcutInput(rawShortcut);
    if (parsed && isTauri()) {
      try {
        const status = await bridge.shortcut.set({ id: 'launcher', ...parsed });
        set({ shortcut: status });
        if (cfgShortcut) writeLS(LS.shortcut, cfgShortcut);
      } catch {
        // hook install failures are surfaced via refreshShortcut / settings UI
      }
    } else if (rawShortcut && !readLS(LS.shortcut)) {
      writeLS(LS.shortcut, rawShortcut);
    }

    void get().refreshPrinters();
  },

  refreshAppInfo: async () => {
    try {
      const info = await bridge.app.info();
      set({ appInfo: info });
    } catch {
      // keep previous info
    }
  },

  refreshConfig: async () => {
    try {
      const config = await bridge.config.getAll();
      set({ config });
    } catch (e) {
      set({ backendError: e instanceof Error ? e.message : String(e) });
    }
  },

  saveConfigKey: async (key, value) => {
    try {
      const config = await bridge.config.setKey(key, value);
      set({ config });
      return true;
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      set({ backendError: message });
      get().pushToast('error', message);
      return false;
    }
  },

  refreshTelemetry: async () => {
    const [snapR, kbR] = await Promise.allSettled([
      bridge.platform.snapshot(),
      bridge.platform.keyboardIndicators(),
    ]);
    const patch: Partial<AppStore> = {};
    if (snapR.status === 'fulfilled') patch.snapshot = snapR.value;
    if (kbR.status === 'fulfilled') patch.keyboard = kbR.value;
    set(patch);
  },

  refreshPrinters: async () => {
    try {
      const printers = await bridge.platform.listPrinters();
      set({ printers });
    } catch {
      set({ printers: [] });
    }
  },

  refreshShortcut: async () => {
    try {
      const shortcut = await bridge.shortcut.get();
      set({ shortcut });
    } catch {
      // ignore — status stays unknown
    }
  },

  applyShortcut: async (raw) => {
    const parsed = parseShortcutInput(raw);
    if (!parsed) {
      get().pushToast('error', 'Shortcut format is invalid');
      return null;
    }
    try {
      const status = await bridge.shortcut.set({ id: 'launcher', ...parsed });
      set({ shortcut: status });
      await persistLauncherShortcut(raw.trim());
      if (status.active) {
        get().pushToast('success', status.shortcut);
      } else {
        get().pushToast('warning', status.error ?? 'Shortcut hook unavailable');
      }
      return status;
    } catch (e) {
      get().pushToast('error', e instanceof Error ? e.message : String(e));
      return null;
    }
  },

  refreshDbStatus: async () => {
    try {
      const dbStatus = await bridge.app.dbStatus();
      set({ dbStatus });
    } catch {
      // keep previous status
    }
  },

  // -------------------------------------------------------------------------
  // Toasts
  // -------------------------------------------------------------------------

  pushToast: (kind, message) => {
    const id = ++toastSeq;
    set((s) => ({ toasts: [...s.toasts.slice(-3), { id, kind, message }] }));
    window.setTimeout(() => {
      get().dismissToast(id);
    }, 3200);
  },

  dismissToast: (id) => {
    set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) }));
  },
}));

/** Convenience selector used by components that only need the theme preset colors. */
export function currentPreset(themeId: ThemeId) {
  return getThemePreset(themeId);
}

export { isTauri };
