// Phase-6 overlay store: Spatial Log Map, Related Files Tree, Quick Print and
// Selective Backup / Smart Import are full-screen workspace surfaces layered
// above the shell. Kept separate from `app.ts` so existing modals stay intact.

import { create } from 'zustand';
import type { MapScope } from '../lib/types';
import { useAppStore } from './app';
import { useTabsStore } from './tabsStore';

export const MAP_SCOPE_KEY = 'rasd_map_scope';

export function readSavedMapScope(): MapScope {
  try {
    return localStorage.getItem(MAP_SCOPE_KEY) === 'project' ? 'project' : 'global';
  } catch {
    return 'global';
  }
}

/** Resolves the project of the active tab in the active workspace, if any. */
export function activeWorkspaceProject(): string | null {
  try {
    const ws = useAppStore.getState().activeWs;
    const tabs = useTabsStore.getState();
    const list = tabs.tabs[ws] ?? [];
    const active = list.find((t) => t.id === tabs.activeTabs[ws]);
    return active?.project ?? null;
  } catch {
    return null;
  }
}

export interface LogMapOpenOptions {
  scope?: MapScope;
  project?: string | null;
  initialPath?: string | null;
}

export interface LogMapRequest {
  scope: MapScope;
  project: string | null;
  initialPath: string | null;
}

export interface RelationsRequest {
  project: string;
  initialPath: string | null;
}

export interface QuickPrintRequest {
  /** Project name when `paths` are project-relative; null for absolute paths. */
  project: string | null;
  paths: string[];
  currentPage?: number;
}

export type SyncTab = 'export' | 'import';

export interface SyncRequest {
  tab: SyncTab;
  /** Focused project hint (export "project copy" mode / import default target). */
  project: string | null;
}

interface Phase6State {
  logMap: LogMapRequest | null;
  relations: RelationsRequest | null;
  quickPrint: QuickPrintRequest | null;
  sync: SyncRequest | null;
  /** Set while a RelationsView embedded in the Explorer is mounted. */
  embeddedOverlay: 'relations' | null;
  openLogMap: (opts?: LogMapOpenOptions) => void;
  closeLogMap: () => void;
  openRelations: (opts: { project: string; initialPath?: string | null }) => void;
  closeRelations: () => void;
  openQuickPrint: (opts?: Partial<QuickPrintRequest>) => void;
  closeQuickPrint: () => void;
  openSync: (tab?: SyncTab, project?: string | null) => void;
  closeSync: () => void;
  setEmbeddedOverlay: (value: 'relations' | null) => void;
  /** Closes the top-most Phase-6 overlay; returns true if one was closed. */
  closeTop: () => boolean;
  anyOpen: () => boolean;
}

export const usePhase6Store = create<Phase6State>((set, get) => ({
  logMap: null,
  relations: null,
  quickPrint: null,
  sync: null,
  embeddedOverlay: null,

  openLogMap: (opts) => {
    const project = opts?.project?.trim() || activeWorkspaceProject();
    let scope: MapScope = opts?.scope ?? readSavedMapScope();
    if (scope === 'project' && !project) scope = 'global';
    set({
      logMap: { scope, project: project ?? null, initialPath: opts?.initialPath ?? null },
      relations: null,
      quickPrint: null,
      sync: null,
    });
  },
  closeLogMap: () => set({ logMap: null }),

  openRelations: ({ project, initialPath }) =>
    set({
      relations: { project, initialPath: initialPath ?? null },
      logMap: null,
      quickPrint: null,
      sync: null,
    }),
  closeRelations: () => set({ relations: null }),

  openQuickPrint: (opts) =>
    set({
      quickPrint: {
        project: opts?.project ?? null,
        paths: opts?.paths ?? [],
        currentPage: opts?.currentPage ?? 1,
      },
      logMap: null,
      relations: null,
      sync: null,
    }),
  closeQuickPrint: () => set({ quickPrint: null }),

  openSync: (tab = 'export', project) =>
    set({
      sync: { tab, project: project === undefined ? activeWorkspaceProject() : project },
      logMap: null,
      relations: null,
      quickPrint: null,
    }),
  closeSync: () => set({ sync: null }),

  setEmbeddedOverlay: (value) => set({ embeddedOverlay: value }),

  closeTop: () => {
    const s = get();
    if (s.quickPrint) {
      set({ quickPrint: null });
      return true;
    }
    if (s.relations) {
      set({ relations: null });
      return true;
    }
    if (s.sync) {
      set({ sync: null });
      return true;
    }
    if (s.logMap) {
      set({ logMap: null });
      return true;
    }
    return false;
  },

  anyOpen: () => {
    const s = get();
    return Boolean(s.logMap || s.relations || s.quickPrint || s.sync || s.embeddedOverlay);
  },
}));
