// Per-workspace browser-style tabs (Zustand): 5 independent Omarchy workspaces, each
// with up to 14 tabs, pinned-first ordering, a 15-entry closed-tab stack and JSON
// persistence in `app_settings['workspace_tabs_v1']` = `{ tabs, activeTabs }`.

import { create } from 'zustand';
import { bridge } from '../lib/bridge';
import { pick } from '../lib/i18n';
import {
  WORKSPACE_IDS,
  type Bookmark,
  type ClosedTabEntry,
  type GoogleHubKind,
  type Lang,
  type TabItem,
  type WorkspaceId,
} from '../lib/types';
import { useAppStore } from './app';

export const TABS_SETTING_KEY = 'workspace_tabs_v1';
export const MAX_TABS = 14;
export const MAX_CLOSED = 15;

const LS_TABS_CACHE = 'rasd_workspace_tabs_cache';

type TabMap = Record<WorkspaceId, TabItem[]>;
type ActiveMap = Record<WorkspaceId, string>;

export interface TabsData {
  tabs: TabMap;
  activeTabs: ActiveMap;
}

export interface OpenToolInput {
  title: string;
  path: string;
  kind: string;
  project?: string;
}

export interface OpenTabOptions {
  ws?: WorkspaceId;
  newTab?: boolean;
}

let seq = 0;
function newTabId(prefix: string): string {
  seq += 1;
  return `${prefix}_${Date.now().toString(36)}_${seq.toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
}

export function homeTabId(ws: WorkspaceId): string {
  return `home_${ws}`;
}

export function makeHomeTab(ws: WorkspaceId): TabItem {
  return {
    id: homeTabId(ws),
    kind: 'home',
    title: 'home',
    icon: 'terminal',
    pinned: true,
    section: 'projects',
  };
}

export function makeNewTab(): TabItem {
  return {
    id: newTabId('newtab'),
    kind: 'newtab',
    title: 'newtab',
    icon: 'tab',
    section: 'newtab',
    createdAt: Date.now(),
  };
}

export function tabDisplayTitle(tab: TabItem, lang: Lang): string {
  if (tab.kind === 'home') return pick(lang, 'الرئيسية', 'Home');
  if (tab.kind === 'newtab') return pick(lang, 'تبويب جديد', 'New Tab');
  if (tab.kind === 'search') {
    const base = pick(lang, 'البحث الفوري', 'Instant Search');
    return tab.project ? `${base} — ${tab.project}` : base;
  }
  return tab.title;
}

export function toolKindIcon(kind: string): string {
  switch (kind) {
    case 'folder':
      return 'folder';
    case 'url':
      return 'link';
    case 'app':
      return 'apps';
    case 'file':
      return 'description';
    case 'command':
      return 'terminal';
    default:
      return 'construction';
  }
}

function sortTabs(list: TabItem[]): TabItem[] {
  const pinned = list.filter((t) => t.pinned);
  const normal = list.filter((t) => !t.pinned);
  // Keep the pinned home tab first among pinned tabs.
  pinned.sort((a, b) => Number(b.kind === 'home') - Number(a.kind === 'home'));
  return [...pinned, ...normal].slice(0, MAX_TABS);
}

function defaultHomeMap(): { tabs: TabMap; activeTabs: ActiveMap } {
  const tabs = {} as TabMap;
  const activeTabs = {} as ActiveMap;
  for (const ws of WORKSPACE_IDS) {
    const home = makeHomeTab(ws);
    tabs[ws] = [home];
    activeTabs[ws] = home.id;
  }
  return { tabs, activeTabs };
}

function isTabItem(value: unknown): value is TabItem {
  if (!value || typeof value !== 'object') return false;
  const t = value as Record<string, unknown>;
  return (
    typeof t.id === 'string' &&
    typeof t.kind === 'string' &&
    ['home', 'project', 'search', 'newtab', 'tool', 'bookmark', 'google'].includes(t.kind) &&
    typeof t.title === 'string'
  );
}

function normalizeWorkspaceList(rawList: unknown, ws: WorkspaceId, rawActive: unknown): { tabs: TabItem[]; active: string } {
  const home = makeHomeTab(ws);
  const seen = new Set<string>();
  const list: TabItem[] = [];
  if (Array.isArray(rawList)) {
    for (const item of rawList) {
      if (!isTabItem(item)) continue;
      if (item.kind === 'home') continue; // home is always re-seeded below
      if (seen.has(item.id)) continue;
      seen.add(item.id);
      list.push(item);
      if (list.length >= MAX_TABS - 1) break;
    }
  }
  const tabs = sortTabs([home, ...list]);
  const active = typeof rawActive === 'string' && tabs.some((t) => t.id === rawActive) ? rawActive : home.id;
  return { tabs, active };
}

function normalizeData(raw: unknown): TabsData | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const obj = raw as Record<string, unknown>;
  const rawTabs = (obj.tabs && typeof obj.tabs === 'object' ? obj.tabs : {}) as Record<string, unknown>;
  const rawActive = (obj.activeTabs && typeof obj.activeTabs === 'object' ? obj.activeTabs : {}) as Record<
    string,
    unknown
  >;
  const tabs = {} as TabMap;
  const activeTabs = {} as ActiveMap;
  for (const ws of WORKSPACE_IDS) {
    const norm = normalizeWorkspaceList(rawTabs[ws], ws, rawActive[ws]);
    tabs[ws] = norm.tabs;
    activeTabs[ws] = norm.active;
  }
  return { tabs, activeTabs };
}

function readCache(): TabsData | null {
  try {
    const raw = localStorage.getItem(LS_TABS_CACHE);
    if (!raw) return null;
    return normalizeData(JSON.parse(raw) as unknown);
  } catch {
    return null;
  }
}

function writeCache(data: TabsData): void {
  try {
    localStorage.setItem(LS_TABS_CACHE, JSON.stringify(data));
  } catch {
    // storage unavailable — DB persistence still runs
  }
}

let persistTimer: number | undefined;
function schedulePersist(data: TabsData): void {
  writeCache(data);
  if (persistTimer !== undefined) window.clearTimeout(persistTimer);
  persistTimer = window.setTimeout(() => {
    persistTimer = undefined;
    bridge.settings
      .set(TABS_SETTING_KEY, JSON.stringify({ tabs: data.tabs, activeTabs: data.activeTabs }))
      .catch(() => undefined);
  }, 250);
}

function persistNow(data: TabsData): void {
  writeCache(data);
  if (persistTimer !== undefined) {
    window.clearTimeout(persistTimer);
    persistTimer = undefined;
  }
  bridge.settings
    .set(TABS_SETTING_KEY, JSON.stringify({ tabs: data.tabs, activeTabs: data.activeTabs }))
    .catch(() => undefined);
}

function tabLimitToast(): void {
  const app = useAppStore.getState();
  app.pushToast(
    'warning',
    pick(app.lang, `الحد الأقصى ${MAX_TABS} تبويبًا في مساحة العمل`, `Tab limit reached (${MAX_TABS} tabs per workspace)`),
  );
}

const initialData: TabsData = readCache() ?? defaultHomeMap();

export interface TabsStore {
  tabs: TabMap;
  activeTabs: ActiveMap;
  closed: ClosedTabEntry[];
  loaded: boolean;

  hydrate: () => Promise<void>;

  openProject: (project: string, opts?: OpenTabOptions) => void;
  openProjectFolderTab: (project: string, rel: string, title?: string, ws?: WorkspaceId) => void;
  openSearchTab: (project: string, opts?: OpenTabOptions) => void;
  openBookmarkTab: (bookmark: Bookmark, opts?: OpenTabOptions) => void;
  openGoogleHubTab: (kind: GoogleHubKind, opts?: OpenTabOptions) => void;
  openToolTab: (tool: OpenToolInput, opts?: OpenTabOptions) => void;
  openNewTab: (opts?: { ws?: WorkspaceId }) => void;
  duplicateActive: () => void;
  closeTab: (id: string, ws?: WorkspaceId) => void;
  closeOtherTabs: (keepId: string, ws?: WorkspaceId) => void;
  closeActive: () => void;
  reopenClosed: () => void;
  cycleTab: (dir: 1 | -1) => void;
  selectTabByIndex: (index: number) => void;
  activateTab: (id: string, ws?: WorkspaceId) => void;
  reorderTabs: (fromId: string, toId: string, ws?: WorkspaceId) => void;
  togglePin: (id: string, ws?: WorkspaceId) => void;
  togglePinTab: (ws: WorkspaceId, tabId: string) => void;
  closeTabsForProject: (project: string) => void;
  updateTabTitle: (project: string, title: string) => void;
}

export const useTabsStore = create<TabsStore>((set, get) => {
  const commit = (next: TabsData, closed?: ClosedTabEntry[]) => {
    if (closed) set({ ...next, closed });
    else set(next);
    schedulePersist(next);
  };

  const addTab = (ws: WorkspaceId, tab: TabItem, activate = true): boolean => {
    const state = get();
    const list = state.tabs[ws];
    if (list.length >= MAX_TABS) {
      tabLimitToast();
      return false;
    }
    const nextList = sortTabs([...list, tab]);
    commit({
      tabs: { ...state.tabs, [ws]: nextList },
      activeTabs: activate ? { ...state.activeTabs, [ws]: tab.id } : state.activeTabs,
    });
    return true;
  };

  return {
    tabs: initialData.tabs,
    activeTabs: initialData.activeTabs,
    closed: [],
    loaded: false,

    hydrate: async () => {
      let data: TabsData | null = null;
      try {
        const rawText = await bridge.settings.get(TABS_SETTING_KEY);
        if (rawText) {
          try {
            data = normalizeData(JSON.parse(rawText) as unknown);
          } catch {
            data = null;
          }
        }
      } catch {
        data = null;
      }
      if (!data) {
        data = readCache() ?? defaultHomeMap();
        // Persist the seeded state so the backend has a row from first launch.
        bridge.settings.set(TABS_SETTING_KEY, JSON.stringify(data)).catch(() => undefined);
      }
      writeCache(data);
      set({ tabs: data.tabs, activeTabs: data.activeTabs, loaded: true });
    },

    openProject: (project, opts) => {
      const ws = opts?.ws ?? useAppStore.getState().activeWs;
      const state = get();
      const list = state.tabs[ws];
      const existing = list.find((t) => t.kind === 'project' && t.project === project && !t.initialRel);
      if (existing && !opts?.newTab) {
        commit({
          tabs: state.tabs,
          activeTabs: { ...state.activeTabs, [ws]: existing.id },
        });
        return;
      }
      const tab: TabItem = {
        id: newTabId('project'),
        kind: 'project',
        title: project,
        project,
        icon: 'architecture',
        section: 'files',
        createdAt: Date.now(),
      };
      const activeIdx = list.findIndex((t) => t.id === state.activeTabs[ws]);
      const activeTab = activeIdx >= 0 ? list[activeIdx] : null;
      const canReplace = !opts?.newTab && activeTab != null && !activeTab.pinned && activeTab.kind !== 'home';
      if (canReplace && activeIdx >= 0) {
        const nextList = [...list];
        nextList[activeIdx] = tab;
        commit({
          tabs: { ...state.tabs, [ws]: sortTabs(nextList) },
          activeTabs: { ...state.activeTabs, [ws]: tab.id },
        });
        return;
      }
      addTab(ws, tab);
    },

    openProjectFolderTab: (project, rel, title, wsArg) => {
      const ws = wsArg ?? useAppStore.getState().activeWs;
      const cleanRel = rel
        .trim()
        .replace(/\\/g, '/')
        .replace(/^\/+|\/+$/g, '');
      const folderName = cleanRel ? cleanRel.split('/').filter(Boolean).pop() || project : project;
      const tab: TabItem = {
        id: newTabId('project'),
        kind: 'project',
        title: title?.trim() || folderName,
        project,
        initialRel: cleanRel || undefined,
        icon: cleanRel ? 'folder' : 'architecture',
        section: 'files',
        createdAt: Date.now(),
      };
      addTab(ws, tab, true);
    },

    openSearchTab: (project, opts) => {
      const ws = opts?.ws ?? useAppStore.getState().activeWs;
      const state = get();
      const list = state.tabs[ws];
      const existing = list.find((t) => t.kind === 'search' && t.project === project);
      if (existing && !opts?.newTab) {
        commit({
          tabs: state.tabs,
          activeTabs: { ...state.activeTabs, [ws]: existing.id },
        });
        return;
      }
      const tab: TabItem = {
        id: newTabId('search'),
        kind: 'search',
        title: `search:${project}`,
        project,
        icon: 'search',
        section: 'search',
        createdAt: Date.now(),
      };
      addTab(ws, tab);
    },

    openBookmarkTab: (bookmark, opts) => {
      const ws = opts?.ws ?? useAppStore.getState().activeWs;
      const state = get();
      const list = state.tabs[ws];
      const existing = list.find((t) => t.kind === 'bookmark' && t.bookmarkId === bookmark.id);
      if (existing && !opts?.newTab) {
        commit({ tabs: state.tabs, activeTabs: { ...state.activeTabs, [ws]: existing.id } });
        return;
      }
      const tab: TabItem = {
        id: newTabId('bookmark'),
        kind: 'bookmark',
        title: bookmark.title,
        target: bookmark.target,
        toolKind: bookmark.kind,
        bookmarkId: bookmark.id,
        icon: bookmark.icon || 'bookmark',
        section: 'bookmark',
        createdAt: Date.now(),
      };
      addTab(ws, tab);
    },

    openGoogleHubTab: (kind, opts) => {
      const ws = opts?.ws ?? useAppStore.getState().activeWs;
      const state = get();
      const list = state.tabs[ws];
      const existing = list.find((t) => t.kind === 'google' && t.hubKind === kind);
      if (existing && !opts?.newTab) {
        commit({ tabs: state.tabs, activeTabs: { ...state.activeTabs, [ws]: existing.id } });
        return;
      }
      const isCalendar = kind === 'calendar';
      const tab: TabItem = {
        id: newTabId('google'),
        kind: 'google',
        hubKind: kind,
        title: isCalendar ? 'Google Calendar' : 'Google Keep',
        target: isCalendar ? 'https://calendar.google.com/calendar/u/0/r' : 'https://keep.google.com/',
        icon: isCalendar ? 'calendar_today' : 'lightbulb',
        section: 'google',
        createdAt: Date.now(),
      };
      addTab(ws, tab);
    },

    openToolTab: (tool, opts) => {
      const ws = opts?.ws ?? useAppStore.getState().activeWs;
      const state = get();
      const list = state.tabs[ws];
      const existing = list.find(
        (t) => t.kind === 'tool' && t.target === tool.path && t.toolKind === tool.kind,
      );
      if (existing && !opts?.newTab) {
        commit({ tabs: state.tabs, activeTabs: { ...state.activeTabs, [ws]: existing.id } });
        return;
      }
      const tab: TabItem = {
        id: newTabId('tool'),
        kind: 'tool',
        title: tool.title,
        target: tool.path,
        toolKind: tool.kind,
        project: tool.project,
        icon: toolKindIcon(tool.kind),
        section: 'tool',
        createdAt: Date.now(),
      };
      addTab(ws, tab);
    },

    openNewTab: (opts) => {
      const ws = opts?.ws ?? useAppStore.getState().activeWs;
      addTab(ws, makeNewTab());
    },

    duplicateActive: () => {
      const ws = useAppStore.getState().activeWs;
      const state = get();
      const list = state.tabs[ws];
      const idx = list.findIndex((t) => t.id === state.activeTabs[ws]);
      const active = idx >= 0 ? list[idx] : null;
      if (!active || active.kind === 'home') {
        get().openNewTab({ ws });
        return;
      }
      if (list.length >= MAX_TABS) {
        tabLimitToast();
        return;
      }
      const copy: TabItem = {
        ...active,
        id: newTabId(active.kind),
        pinned: false,
        createdAt: Date.now(),
      };
      const nextList = [...list];
      nextList.splice(idx + 1, 0, copy);
      commit({
        tabs: { ...state.tabs, [ws]: sortTabs(nextList) },
        activeTabs: { ...state.activeTabs, [ws]: copy.id },
      });
    },

    closeTab: (id, wsArg) => {
      const ws = wsArg ?? useAppStore.getState().activeWs;
      const state = get();
      const list = state.tabs[ws];
      const idx = list.findIndex((t) => t.id === id);
      if (idx < 0) return;
      const tab = list[idx];
      // Pinned tabs (including the permanent home tab) cannot be closed without unpinning first.
      if (tab.pinned || tab.kind === 'home') return;
      let remaining = list.filter((t) => t.id !== id);
      let activeId = state.activeTabs[ws];
      if (activeId === id) {
        const neighbor = remaining[Math.min(idx, remaining.length - 1)] ?? remaining[remaining.length - 1];
        activeId = neighbor?.id ?? '';
      }
      if (!remaining.some((t) => t.kind === 'home')) {
        const home = makeHomeTab(ws);
        remaining = [home, ...remaining.filter((t) => t.id !== home.id)];
        if (!activeId) activeId = home.id;
      }
      const sorted = sortTabs(remaining);
      if (!sorted.some((t) => t.id === activeId)) activeId = sorted[0]?.id ?? '';
      const closed = [...state.closed, { tab, ws }].slice(-MAX_CLOSED);
      commit(
        {
          tabs: { ...state.tabs, [ws]: sorted },
          activeTabs: { ...state.activeTabs, [ws]: activeId },
        },
        closed,
      );
    },

    closeOtherTabs: (keepId, wsArg) => {
      const ws = wsArg ?? useAppStore.getState().activeWs;
      const state = get();
      const list = state.tabs[ws];
      const toClose = list.filter((t) => t.id !== keepId && !t.pinned && t.kind !== 'home');
      if (toClose.length === 0) return;
      const remaining = sortTabs(list.filter((t) => t.id === keepId || t.pinned || t.kind === 'home'));
      let activeId = state.activeTabs[ws];
      if (!remaining.some((t) => t.id === activeId)) {
        activeId = remaining.some((t) => t.id === keepId) ? keepId : (remaining[0]?.id ?? homeTabId(ws));
      }
      const closed = [...state.closed, ...toClose.map((tab) => ({ tab, ws }))].slice(-MAX_CLOSED);
      commit(
        {
          tabs: { ...state.tabs, [ws]: remaining },
          activeTabs: { ...state.activeTabs, [ws]: activeId },
        },
        closed,
      );
    },

    closeActive: () => {
      const ws = useAppStore.getState().activeWs;
      const activeId = get().activeTabs[ws];
      if (activeId) get().closeTab(activeId, ws);
    },

    reopenClosed: () => {
      const state = get();
      const stack = state.closed;
      if (stack.length === 0) return;
      const entry = stack[stack.length - 1];
      const rest = stack.slice(0, -1);
      const ws = entry.ws;
      const list = state.tabs[ws];
      let nextList = list;
      let nextActive = state.activeTabs[ws];
      if (entry.tab.kind === 'home') {
        const home = list.find((t) => t.kind === 'home') ?? makeHomeTab(ws);
        nextActive = home.id;
        if (!list.some((t) => t.kind === 'home')) nextList = sortTabs([home, ...list]);
      } else if (list.some((t) => t.id === entry.tab.id)) {
        nextActive = entry.tab.id;
      } else {
        if (list.length >= MAX_TABS) {
          tabLimitToast();
          return;
        }
        nextList = sortTabs([...list, { ...entry.tab, pinned: false }]);
        nextActive = entry.tab.id;
      }
      if (useAppStore.getState().activeWs !== ws) useAppStore.getState().setActiveWs(ws);
      commit(
        {
          tabs: { ...state.tabs, [ws]: nextList },
          activeTabs: { ...state.activeTabs, [ws]: nextActive },
        },
        rest,
      );
    },

    cycleTab: (dir) => {
      const ws = useAppStore.getState().activeWs;
      const state = get();
      const list = state.tabs[ws];
      if (list.length < 2) return;
      const idx = list.findIndex((t) => t.id === state.activeTabs[ws]);
      const next = list[(idx + dir + list.length) % list.length];
      commit({ tabs: state.tabs, activeTabs: { ...state.activeTabs, [ws]: next.id } });
    },

    selectTabByIndex: (index) => {
      const ws = useAppStore.getState().activeWs;
      const state = get();
      const list = state.tabs[ws];
      const tab = list[index];
      if (!tab) return;
      commit({ tabs: state.tabs, activeTabs: { ...state.activeTabs, [ws]: tab.id } });
    },

    activateTab: (id, wsArg) => {
      const ws = wsArg ?? useAppStore.getState().activeWs;
      const state = get();
      if (!state.tabs[ws].some((t) => t.id === id)) return;
      if (state.activeTabs[ws] === id) return;
      commit({ tabs: state.tabs, activeTabs: { ...state.activeTabs, [ws]: id } });
    },

    reorderTabs: (fromId, toId, wsArg) => {
      if (fromId === toId) return;
      const ws = wsArg ?? useAppStore.getState().activeWs;
      const state = get();
      const list = state.tabs[ws];
      const fromIdx = list.findIndex((t) => t.id === fromId);
      const toIdx = list.findIndex((t) => t.id === toId);
      if (fromIdx < 0 || toIdx < 0) return;
      const nextList = [...list];
      const [moved] = nextList.splice(fromIdx, 1);
      nextList.splice(toIdx, 0, moved);
      commit({ tabs: { ...state.tabs, [ws]: sortTabs(nextList) }, activeTabs: state.activeTabs });
    },

    togglePinTab: (ws, tabId) => {
      const state = get();
      const list = state.tabs[ws];
      const target = list.find((t) => t.id === tabId);
      if (!target) return;
      if (target.kind === 'home') return; // home stays permanently pinned
      const nextList = sortTabs(list.map((t) => (t.id === tabId ? { ...t, pinned: !t.pinned } : t)));
      const next: TabsData = {
        tabs: { ...state.tabs, [ws]: nextList },
        activeTabs: state.activeTabs,
      };
      set(next);
      persistNow(next);
    },

    togglePin: (id, wsArg) => {
      const ws = wsArg ?? useAppStore.getState().activeWs;
      get().togglePinTab(ws, id);
    },

    closeTabsForProject: (project) => {
      const state = get();
      const nextTabs = { ...state.tabs };
      const nextActive = { ...state.activeTabs };
      let changed = false;
      for (const ws of WORKSPACE_IDS) {
        const list = state.tabs[ws];
        const filtered = list.filter(
          (t) => !((t.kind === 'project' || t.kind === 'search') && t.project === project),
        );
        if (filtered.length === list.length) continue;
        changed = true;
        nextTabs[ws] = filtered;
        if (!filtered.some((t) => t.id === nextActive[ws])) {
          nextActive[ws] = filtered[0]?.id ?? homeTabId(ws);
        }
      }
      if (changed) commit({ tabs: nextTabs, activeTabs: nextActive });
    },

    updateTabTitle: (project, title) => {
      const state = get();
      let changed = false;
      const nextTabs = { ...state.tabs };
      for (const ws of WORKSPACE_IDS) {
        const list = state.tabs[ws];
        if (list.some((t) => t.kind === 'project' && t.project === project && t.title !== title)) {
          changed = true;
          nextTabs[ws] = list.map((t) =>
            t.kind === 'project' && t.project === project ? { ...t, title } : t,
          );
        }
      }
      if (changed) commit({ tabs: nextTabs, activeTabs: state.activeTabs });
    },
  };
});
