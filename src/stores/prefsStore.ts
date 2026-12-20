// UI preferences store (Zustand): explorer style / Miller columns / motion /
// bookmarks bar visibility (`ui_prefs_v1`) and launcher section toggles
// (`quick_palette_config_v1`). Persisted in the SQLite `app_settings` table through
// `bridge.settings` and mirrored into localStorage for an instant first paint.

import { create } from 'zustand';
import { bridge } from '../lib/bridge';
import type { ExplorerStyle, MillerPreviewMode, PaletteSections, UiPrefs } from '../lib/types';

export const UI_PREFS_KEY = 'ui_prefs_v1';
export const PALETTE_CONFIG_KEY = 'quick_palette_config_v1';

const LS_UI_PREFS = 'rasd_ui_prefs_cache';
const LS_PALETTE = 'rasd_palette_config_cache';

export const DEFAULT_UI_PREFS: UiPrefs = {
  explorerStyle: 'miller',
  millerColumnWidth: 360,
  millerMaxColumns: 4,
  millerPreviewMode: 'floating',
  millerHoverPeek: true,
  reduceMotion: false,
  showBookmarksBar: true,
  openProjectInNewTab: false,
};

export const DEFAULT_PALETTE_SECTIONS: PaletteSections = {
  projects: true,
  apps: true,
  google: true,
  tabs: true,
  system: true,
  themes: true,
  workspace: true,
};

const TIMERS: Record<string, number | undefined> = {};

function scheduleSettingSave(key: string, value: string): void {
  const prev = TIMERS[key];
  if (prev !== undefined) window.clearTimeout(prev);
  TIMERS[key] = window.setTimeout(() => {
    TIMERS[key] = undefined;
    bridge.settings.set(key, value).catch(() => {
      // The localStorage cache remains the session fallback.
    });
  }, 200);
}

function readCache(key: string): Record<string, unknown> | null {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
  } catch {
    // ignore corrupt cache
  }
  return null;
}

function writeCache(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // storage full / unavailable — in-memory state still applies
  }
}

function clampInt(value: unknown, min: number, max: number, fallback: number): number {
  const num = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(num)) return fallback;
  return Math.min(max, Math.max(min, Math.round(num)));
}

export function sanitizeUiPrefs(raw: Record<string, unknown> | null | undefined): UiPrefs {
  if (!raw) return { ...DEFAULT_UI_PREFS };
  const style: ExplorerStyle = raw.explorerStyle === 'classic' ? 'classic' : 'miller';
  const preview: MillerPreviewMode = raw.millerPreviewMode === 'docked' ? 'docked' : 'floating';
  return {
    explorerStyle: style,
    millerColumnWidth: clampInt(raw.millerColumnWidth, 300, 900, DEFAULT_UI_PREFS.millerColumnWidth),
    millerMaxColumns: clampInt(raw.millerMaxColumns, 3, 6, DEFAULT_UI_PREFS.millerMaxColumns),
    millerPreviewMode: preview,
    millerHoverPeek: typeof raw.millerHoverPeek === 'boolean' ? raw.millerHoverPeek : DEFAULT_UI_PREFS.millerHoverPeek,
    reduceMotion: typeof raw.reduceMotion === 'boolean' ? raw.reduceMotion : DEFAULT_UI_PREFS.reduceMotion,
    showBookmarksBar:
      typeof raw.showBookmarksBar === 'boolean' ? raw.showBookmarksBar : DEFAULT_UI_PREFS.showBookmarksBar,
    openProjectInNewTab:
      typeof raw.openProjectInNewTab === 'boolean'
        ? raw.openProjectInNewTab
        : DEFAULT_UI_PREFS.openProjectInNewTab,
  };
}

export function sanitizePaletteSections(raw: Record<string, unknown> | null | undefined): PaletteSections {
  if (!raw) return { ...DEFAULT_PALETTE_SECTIONS };
  const out = { ...DEFAULT_PALETTE_SECTIONS };
  for (const key of Object.keys(DEFAULT_PALETTE_SECTIONS) as Array<keyof PaletteSections>) {
    if (typeof raw[key] === 'boolean') out[key] = raw[key] as boolean;
  }
  return out;
}

function parseJsonObject(text: string | null): Record<string, unknown> | null {
  if (!text) return null;
  try {
    const parsed: unknown = JSON.parse(text);
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
  } catch {
    // corrupt JSON in the DB — fall back to cache/defaults
  }
  return null;
}

const initialUiPrefs = sanitizeUiPrefs(readCache(LS_UI_PREFS));
const initialPalette = sanitizePaletteSections(readCache(LS_PALETTE));

export interface PrefsStore {
  uiPrefs: UiPrefs;
  paletteConfig: PaletteSections;
  loaded: boolean;

  hydrate: () => Promise<void>;
  setUiPref: <K extends keyof UiPrefs>(key: K, value: UiPrefs[K]) => void;
  resetUiPrefs: () => void;
  setPaletteSection: (key: keyof PaletteSections, value: boolean) => void;
  togglePaletteSection: (key: keyof PaletteSections) => void;
  resetPaletteConfig: () => void;
}

export const usePrefsStore = create<PrefsStore>((set, get) => ({
  uiPrefs: initialUiPrefs,
  paletteConfig: initialPalette,
  loaded: false,

  hydrate: async () => {
    const [uiR, palR] = await Promise.allSettled([
      bridge.settings.get(UI_PREFS_KEY),
      bridge.settings.get(PALETTE_CONFIG_KEY),
    ]);
    const uiFromDb = uiR.status === 'fulfilled' ? parseJsonObject(uiR.value) : null;
    const palFromDb = palR.status === 'fulfilled' ? parseJsonObject(palR.value) : null;
    const uiPrefs = uiFromDb ? sanitizeUiPrefs(uiFromDb) : get().uiPrefs;
    const paletteConfig = palFromDb ? sanitizePaletteSections(palFromDb) : get().paletteConfig;
    writeCache(LS_UI_PREFS, uiPrefs);
    writeCache(LS_PALETTE, paletteConfig);
    set({ uiPrefs, paletteConfig, loaded: true });

    // First run: persist defaults so the DB row exists.
    if (uiR.status === 'fulfilled' && uiR.value === null) {
      bridge.settings.set(UI_PREFS_KEY, JSON.stringify(uiPrefs)).catch(() => undefined);
    }
    if (palR.status === 'fulfilled' && palR.value === null) {
      bridge.settings.set(PALETTE_CONFIG_KEY, JSON.stringify(paletteConfig)).catch(() => undefined);
    }
  },

  setUiPref: (key, value) => {
    const next = sanitizeUiPrefs({ ...get().uiPrefs, [key]: value });
    writeCache(LS_UI_PREFS, next);
    scheduleSettingSave(UI_PREFS_KEY, JSON.stringify(next));
    set({ uiPrefs: next });
  },

  resetUiPrefs: () => {
    const next = { ...DEFAULT_UI_PREFS };
    writeCache(LS_UI_PREFS, next);
    scheduleSettingSave(UI_PREFS_KEY, JSON.stringify(next));
    set({ uiPrefs: next });
  },

  setPaletteSection: (key, value) => {
    const next = { ...get().paletteConfig, [key]: value };
    writeCache(LS_PALETTE, next);
    scheduleSettingSave(PALETTE_CONFIG_KEY, JSON.stringify(next));
    set({ paletteConfig: next });
  },

  togglePaletteSection: (key) => {
    get().setPaletteSection(key, !get().paletteConfig[key]);
  },

  resetPaletteConfig: () => {
    const next = { ...DEFAULT_PALETTE_SECTIONS };
    writeCache(LS_PALETTE, next);
    scheduleSettingSave(PALETTE_CONFIG_KEY, JSON.stringify(next));
    set({ paletteConfig: next });
  },
}));
