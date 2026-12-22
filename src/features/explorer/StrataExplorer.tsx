// Phase 3 — Strata File Explorer (Hyprland tiled workspace shell).
// Real local files + SQLite index via `bridge.explorer`:
// - 3 view modes (virtualized sliding Miller columns / tiled icon grid / classic table)
// - Unified filter strip (scope, type pills with live counts, tag capsules, clear)
// - Floating (Space) and Docked preview with related-files jump box + DWG CTA
// - Full keyboard navigation, context menus, clipboard copy/cut/paste
// - Multi-tags modal, tag catalog manager, folder specialties matrix, scoped file picker,
//   project map, related-files tree and per-item activity history.
// In the plain browser preview every backend call degrades honestly (no fake data).

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
} from 'react';
import { bridge } from '../../lib/bridge';
import { formatInt } from '../../lib/format';
import { pick } from '../../lib/i18n';
import type {
  ExplorerActivityRow,
  ExplorerItem,
  ExplorerOverview,
  PreviewDetails,
  RelatedFile,
  ScanReport,
} from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { usePhase6Store } from '../../stores/phase6Store';
import { usePrefsStore } from '../../stores/prefsStore';
import { useProjectsStore } from '../../stores/projectsStore';
import { useTabsStore } from '../../stores/tabsStore';
import { ContextMenu, type ContextMenuItem } from '../../components/ContextMenu';
import { Icon } from '../../components/Icon';
import { ClassicTable } from './ClassicTable';
import { ExplorerFilterStrip, WorkspaceSidebar, type FilterTagCapsule } from './ExplorerChrome';
import {
  ActivityHistoryModal,
  ConfirmModal,
  FolderSpecialtiesMatrixModal,
  MultiTagModal,
  PromptModal,
  RelationsPanel,
  ScopedFilePickerModal,
  TagsManagerModal,
} from './ExplorerModals';
import { IconsGrid } from './IconsGrid';
import { MillerColumns, type MillerColumnSpec } from './MillerColumns';
import { PreviewPanel, type FloatingPreviewState, type PreviewActions } from './PreviewPanel';
import { ArchiveBrowserModal, type ExtractedFileInfo } from '../archive/ArchiveBrowserModal';
import { isArchiveName, isCadName } from '../preview/PreviewContent';
import {
  clampColumnWidth,
  collectionIcon,
  collectionLabel,
  effectiveMaxColumns,
  errorText,
  filterItems,
  isDesktopOnlyError,
  itemDisplaySize,
  itemKey,
  normalizeRel,
  parentRel,
  relName,
  relSegments,
  relToAbs,
  relToChain,
  sortItems,
  tagEq,
  typeCountsFor,
  type FilterState,
  type TypeFilter,
  type ViewMode,
} from './model';

type PromptKind = 'newFolder' | 'rename' | 'addFiles';

interface PromptState {
  kind: PromptKind;
  targetItem?: ExplorerItem;
  targetRel?: string;
  busy: boolean;
  error: string | null;
}

interface ConfirmState {
  title: string;
  message: string;
  confirmLabel: string;
  danger?: boolean;
  icon?: string;
  run: () => Promise<void> | void;
}

interface TagModalState {
  paths: string[];
  initialTags: string[];
  subtitle: string;
}

interface ActivityModalState {
  title: string;
  subtitle?: string;
  rows: ExplorerActivityRow[];
  scope: 'item' | 'global';
}

interface NavEntry {
  collection: string;
  chain: string[];
}

const BTN_TOOL =
  'inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high hover:border-secondary font-label text-label-md transition-colors duration-state-change whitespace-nowrap';

const BTN_ICON =
  'inline-flex items-center justify-center w-8 h-8 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors duration-state-change shrink-0';

const BTN_BULK =
  'inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-sm transition-colors whitespace-nowrap disabled:opacity-40 disabled:cursor-not-allowed';

interface ExplorerMemoryCacheEntry {
  overview: ExplorerOverview;
  chain: string[];
  colItems: Record<string, ExplorerItem[]>;
}

const explorerMemoryCache = new Map<string, ExplorerMemoryCacheEntry>();
const EXPLORER_CACHE_PREFIX = 'rasd:explorer-cache:v2:';
const EXPLORER_CACHE_INDEX_KEY = 'rasd:explorer-cache:v2:__lru__';
const EXPLORER_CACHE_MAX_PROJECTS = 8;
const EXPLORER_CACHE_MAX_ITEMS_PER_COL = 400;
const EXPLORER_CACHE_MAX_FOLDERS = 500;

// Module-level deduplication for concurrent `scan_project_files` calls across tabs/remounts.
const inFlightProjectScans = new Map<string, Promise<ScanReport>>();
const lastProjectScanAt = new Map<string, number>();
const SCAN_COOLDOWN_MS = 5000;

function runDeduplicatedScan(project: string): Promise<ScanReport> | null {
  const key = project.toLowerCase();
  const existing = inFlightProjectScans.get(key);
  if (existing) return existing;
  const last = lastProjectScanAt.get(key) ?? 0;
  if (Date.now() - last < SCAN_COOLDOWN_MS) return null;
  const promise = bridge.explorer
    .scan(project)
    .then((report) => {
      lastProjectScanAt.set(key, Date.now());
      return report;
    })
    .finally(() => {
      if (inFlightProjectScans.get(key) === promise) {
        inFlightProjectScans.delete(key);
      }
    });
  inFlightProjectScans.set(key, promise);
  return promise;
}

function compactCacheEntry(entry: ExplorerMemoryCacheEntry): ExplorerMemoryCacheEntry {
  const activeChain = entry.chain.length > 0 ? entry.chain.slice(0, 8) : [''];
  const keepCols = new Set<string>(['', ...activeChain]);
  const colItems: Record<string, ExplorerItem[]> = {};
  for (const rel of keepCols) {
    const rows = entry.colItems[rel];
    if (Array.isArray(rows)) {
      colItems[rel] = rows.slice(0, EXPLORER_CACHE_MAX_ITEMS_PER_COL);
    }
  }
  const overview: ExplorerOverview = {
    ...entry.overview,
    folders: entry.overview.folders.slice(0, EXPLORER_CACHE_MAX_FOLDERS),
  };
  return { overview, chain: activeChain, colItems };
}

function touchCacheLru(project: string): void {
  try {
    const raw = window.localStorage.getItem(EXPLORER_CACHE_INDEX_KEY);
    const list: string[] = raw ? (JSON.parse(raw) as string[]) : [];
    const next = [project, ...list.filter((p) => p !== project)];
    while (next.length > EXPLORER_CACHE_MAX_PROJECTS) {
      const evicted = next.pop();
      if (evicted) window.localStorage.removeItem(EXPLORER_CACHE_PREFIX + evicted);
    }
    window.localStorage.setItem(EXPLORER_CACHE_INDEX_KEY, JSON.stringify(next));
  } catch {
    // ignore storage failures
  }
}

function readExplorerCache(project: string): ExplorerMemoryCacheEntry | null {
  const mem = explorerMemoryCache.get(project);
  if (mem) return mem;
  try {
    const raw = window.localStorage.getItem(EXPLORER_CACHE_PREFIX + project);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as ExplorerMemoryCacheEntry;
    if (parsed && parsed.overview && Array.isArray(parsed.chain) && parsed.colItems) {
      explorerMemoryCache.set(project, parsed);
      return parsed;
    }
  } catch {
    // ignore storage failures
  }
  return null;
}

function writeExplorerCache(project: string, entry: ExplorerMemoryCacheEntry): void {
  explorerMemoryCache.set(project, entry);
  try {
    const compact = compactCacheEntry(entry);
    window.localStorage.setItem(EXPLORER_CACHE_PREFIX + project, JSON.stringify(compact));
    touchCacheLru(project);
  } catch {
    // quota full — evict oldest cached project and retry once
    try {
      const raw = window.localStorage.getItem(EXPLORER_CACHE_INDEX_KEY);
      const list: string[] = raw ? (JSON.parse(raw) as string[]) : [];
      const oldest = list.pop();
      if (oldest && oldest !== project) {
        window.localStorage.removeItem(EXPLORER_CACHE_PREFIX + oldest);
        window.localStorage.setItem(EXPLORER_CACHE_INDEX_KEY, JSON.stringify(list));
        const compact = compactCacheEntry(entry);
        window.localStorage.setItem(EXPLORER_CACHE_PREFIX + project, JSON.stringify(compact));
        touchCacheLru(project);
      }
    } catch {
      // in-memory cache still works
    }
  }
}

function isFolderItem(item: ExplorerItem): boolean {
  return item.isDir || item.kind === 'folder';
}

function isRegularItem(item: ExplorerItem): boolean {
  return item.kind === 'file' || item.kind === 'folder';
}

function isTypeFilterValue(value: string | null | undefined): value is TypeFilter {
  return value === 'all' || value === 'pdf' || value === 'cad' || value === 'excel' || value === 'word' || value === 'image' || value === 'other';
}

function defaultSortFor(collection: string): { col: string; desc: boolean } {
  if (collection === 'opened' || collection === 'changes' || collection === 'recycle_bin') {
    return { col: 'lastOpen', desc: true };
  }
  if (collection === 'added') return { col: 'mtime', desc: true };
  return { col: 'name', desc: false };
}

export function StrataExplorer({ project, initialRel }: { project: string; initialRel?: string }) {
  const normalizedInitialRel = useMemo(() => normalizeRel(initialRel ?? ''), [initialRel]);
  const lang = useAppStore((s) => s.lang);
  const pushToast = useAppStore((s) => s.pushToast);
  const setModal = useAppStore((s) => s.setModal);
  const toggleLauncher = useAppStore((s) => s.toggleLauncher);
  const uiPrefs = usePrefsStore((s) => s.uiPrefs);
  const projectFavorite = useProjectsStore(
    (s) => s.projects.find((p) => p.project === project)?.favorite ?? false,
  );
  const toggleProjectFavorite = useProjectsStore((s) => s.toggleFavorite);
  const focusRequest = useProjectsStore((s) => s.focusRequest);
  const clearFocusRequest = useProjectsStore((s) => s.clearFocusRequest);

  // -------------------------------------------------------------------------
  // Core data + navigation state
  // -------------------------------------------------------------------------
  const [reloadKey, setReloadKey] = useState(0);
  const [overview, setOverview] = useState<ExplorerOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [fatalError, setFatalError] = useState<string | null>(null);

  const [collection, setCollection] = useState('files');
  const [collectionItems, setCollectionItems] = useState<ExplorerItem[]>([]);
  const [collectionLoading, setCollectionLoading] = useState(false);
  const [projectItems, setProjectItems] = useState<ExplorerItem[]>([]);
  const [projectLoading, setProjectLoading] = useState(false);
  const [colItems, setColItems] = useState<Record<string, ExplorerItem[]>>({});
  const [colLoading, setColLoading] = useState<Record<string, boolean>>({});

  const [viewMode, setViewMode] = useState<ViewMode>(() =>
    usePrefsStore.getState().uiPrefs.explorerStyle === 'classic' ? 'list' : 'columns',
  );
  const [chain, setChain] = useState<string[]>(['']);
  const [navHistory, setNavHistory] = useState<NavEntry[]>([]);
  const [scope, setScope] = useState<'folder' | 'project'>('folder');
  const [selected, setSelected] = useState<ExplorerItem | null>(null);
  const [checked, setChecked] = useState<Record<string, ExplorerItem>>({});
  const [clipboard, setClipboard] = useState<{ mode: 'copy' | 'cut'; paths: string[] } | null>(null);
  const [filterText, setFilterText] = useState('');
  const [typeFilter, setTypeFilter] = useState<TypeFilter>('all');
  const [otherExt, setOtherExt] = useState<string | null>(null);
  const [activeTags, setActiveTags] = useState<string[]>([]);
  const [sortCol, setSortCol] = useState('name');
  const [sortDesc, setSortDesc] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [pendingSelect, setPendingSelect] = useState<string | null>(null);
  const [contentWidth, setContentWidth] = useState(1200);

  // Preview + scan state
  const [previewOpen, setPreviewOpen] = useState(false);
  const [previewWindowState, setPreviewWindowState] = useState<FloatingPreviewState>('normal');
  const [previewItem, setPreviewItem] = useState<ExplorerItem | null>(null);
  const [archiveBrowser, setArchiveBrowser] = useState<{ path: string; name: string } | null>(null);
  const [previewDetails, setPreviewDetails] = useState<PreviewDetails | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewTick, setPreviewTick] = useState(0);
  const [scanning, setScanning] = useState(false);
  const [scanProgress, setScanProgress] = useState(0);

  // Local dialogs
  const [prompt, setPrompt] = useState<PromptState | null>(null);
  const [confirm, setConfirm] = useState<ConfirmState | null>(null);
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [tagModal, setTagModal] = useState<TagModalState | null>(null);
  const [tagBusy, setTagBusy] = useState(false);
  const [tagsManagerOpen, setTagsManagerOpen] = useState(false);
  const [tagsManagerBusy, setTagsManagerBusy] = useState(false);
  const [matrixOpen, setMatrixOpen] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [activityModal, setActivityModal] = useState<ActivityModalState | null>(null);
  const [activityBusy, setActivityBusy] = useState(false);
  const [relations, setRelations] = useState<{ initialPath: string | null } | null>(null);
  const [contextMenu, setContextMenu] = useState<{
    x: number;
    y: number;
    items: ContextMenuItem[];
  } | null>(null);

  // Refs
  const aliveRef = useRef(true);
  const readyRef = useRef(false);
  const loadedColsRef = useRef<Set<string>>(new Set());
  const filterRef = useRef<HTMLInputElement | null>(null);
  const mainAreaRef = useRef<HTMLDivElement | null>(null);
  const refreshRef = useRef<
    (opts?: { collection?: string; chain?: string[]; scope?: 'folder' | 'project' }) => Promise<void>
  >(async () => undefined);
  const keyHandlerRef = useRef<(e: KeyboardEvent) => void>(() => undefined);

  const activeRel = chain[chain.length - 1] ?? '';
  const docked = uiPrefs.millerPreviewMode === 'docked';
  const maxCols = effectiveMaxColumns(uiPrefs.millerPreviewMode, uiPrefs.millerMaxColumns);
  const isMiller = viewMode === 'columns' && collection === 'files' && scope === 'folder';
  const showIcons = viewMode === 'icons';

  const rawActive = useMemo(() => {
    if (collection !== 'files') return collectionItems;
    if (scope === 'project') return projectItems;
    return colItems[activeRel] ?? [];
  }, [collection, scope, projectItems, colItems, activeRel, collectionItems]);

  const activeLoading =
    collection === 'files'
      ? scope === 'project'
        ? projectLoading
        : Boolean(colLoading[activeRel])
      : collectionLoading;

  const filters: FilterState = useMemo(
    () => ({ text: filterText, type: typeFilter, otherExt, tags: activeTags }),
    [filterText, typeFilter, otherExt, activeTags],
  );

  const activeItems = useMemo(
    () => sortItems(filterItems(rawActive, filters), sortCol, sortDesc),
    [rawActive, filters, sortCol, sortDesc],
  );

  const millerColumns = useMemo<MillerColumnSpec[]>(() => {
    if (!isMiller) return [];
    return chain.map((rel, absIdx) => {
      const isLast = absIdx === chain.length - 1;
      const raw = colItems[rel] ?? [];
      const colFilters: FilterState = {
        text: isLast ? filterText : '',
        type: typeFilter,
        otherExt,
        tags: activeTags,
      };
      const items = sortItems(filterItems(raw, colFilters), sortCol, sortDesc);
      const childRel = !isLast ? chain[absIdx + 1] ?? null : null;
      const emptyLabel =
        raw.length > 0
          ? pick(lang, 'لا توجد عناصر مطابقة للفلاتر.', 'No items match the filters.')
          : pick(lang, 'هذا المجلد فارغ.', 'This folder is empty.');
      return {
        key: rel || '__root__',
        rel,
        title: rel ? relName(rel) : project,
        items,
        loading: Boolean(colLoading[rel]),
        isLast,
        activeChildRel: childRel ? normalizeRel(childRel) : null,
        emptyLabel,
      };
    });
  }, [isMiller, chain, colItems, colLoading, filterText, typeFilter, otherExt, activeTags, sortCol, sortDesc, lang, project]);

  const visibleItems = isMiller ? millerColumns[millerColumns.length - 1]?.items ?? [] : activeItems;
  const counts = useMemo(() => typeCountsFor(rawActive, filters, true), [rawActive, filters]);

  const tagCapsules = useMemo<FilterTagCapsule[]>(() => {
    const map = new Map<string, FilterTagCapsule>();
    for (const t of overview?.tags ?? []) {
      const key = t.tag.trim().toLowerCase();
      if (key) map.set(key, { tag: t.tag, count: t.count });
    }
    for (const s of overview?.specialties ?? []) {
      const key = s.tag.trim().toLowerCase();
      if (!key) continue;
      const existing = map.get(key);
      if (existing) existing.count += s.count;
      else map.set(key, { tag: s.tag, count: s.count, specialty: true });
    }
    for (const a of activeTags) {
      const key = a.trim().toLowerCase();
      if (key && !map.has(key)) map.set(key, { tag: a, count: 0 });
    }
    return [...map.values()];
  }, [overview, activeTags]);

  const checkedList = useMemo(() => Object.values(checked), [checked]);
  const checkedKeys = useMemo(() => new Set(Object.keys(checked)), [checked]);
  const selectedKey = selected ? itemKey(selected) : null;
  const filtersActive =
    filterText.trim() !== '' ||
    typeFilter !== 'all' ||
    activeTags.length > 0 ||
    (collection === 'files' && scope !== 'folder');

  const collectionText = collection === 'files' ? null : collectionLabel(collection, lang);

  const selectionSummary = useMemo(() => {
    if (checkedList.length === 1) {
      const it = checkedList[0];
      return `1 item selected · ${it.name} (${itemDisplaySize(it)})`;
    }
    if (checkedList.length > 1) return `${checkedList.length} items selected`;
    if (selected) return `1 item selected · ${selected.name} (${itemDisplaySize(selected)})`;
    if (collection !== 'files') {
      return `0 items selected · ${collectionLabel(collection, lang)}`;
    }
    return `0 items selected · ${activeRel ? `/${activeRel}` : `${project}/`}`;
  }, [checkedList, selected, collection, activeRel, project, lang]);

  const emptyLabel = useMemo(() => {
    if (collection === 'recycle_bin') return pick(lang, 'سلة المحذوفات فارغة.', 'The Recycle Bin is empty.');
    if (collection === 'changes') return pick(lang, 'لا يوجد سجل نشاط بعد.', 'No activity recorded yet.');
    if (collection === 'favorites') return pick(lang, 'لا توجد عناصر مفضلة بعد.', 'No favorites yet.');
    if (collection === 'opened') return pick(lang, 'لم تُفتح أي ملفات بعد.', 'No files opened yet.');
    if (collection === 'added') return pick(lang, 'لا توجد ملفات مضافة حديثًا.', 'No newly added files yet.');
    if (filtersActive) return pick(lang, 'لا توجد عناصر مطابقة للفلاتر.', 'No items match the filters.');
    return pick(lang, 'هذا المجلد فارغ.', 'This folder is empty.');
  }, [collection, filtersActive, lang]);

  // -------------------------------------------------------------------------
  // Loaders
  // -------------------------------------------------------------------------
  const refreshOverview = useCallback(async () => {
    try {
      const ov = await bridge.explorer.overview(project);
      if (aliveRef.current) setOverview(ov);
    } catch {
      // keep the previous overview if a background refresh fails
    }
  }, [project]);

  const loadColumn = useCallback(
    async (rel: string) => {
      setColLoading((prev) => ({ ...prev, [rel]: true }));
      try {
        const rows = await bridge.explorer.listItems(project, 'files', { currentRel: rel, limit: 5000 });
        if (!aliveRef.current) return;
        setColItems((prev) => ({ ...prev, [rel]: rows }));
      } catch (e) {
        if (aliveRef.current) {
          const l = useAppStore.getState().lang;
          pushToast('error', `${pick(l, 'تعذّر تحميل المجلد', 'Could not load folder')}: ${errorText(e)}`);
        }
      } finally {
        if (aliveRef.current) setColLoading((prev) => ({ ...prev, [rel]: false }));
      }
    },
    [project, pushToast],
  );

  const loadCollectionItems = useCallback(
    async (coll: string) => {
      if (coll === 'files') {
        setCollectionLoading(false);
        return;
      }
      setCollectionLoading(true);
      try {
        const rows = await bridge.explorer.listItems(project, coll, { limit: 2000 });
        if (!aliveRef.current) return;
        setCollectionItems(rows);
      } catch (e) {
        if (aliveRef.current) {
          setCollectionItems([]);
          const l = useAppStore.getState().lang;
          pushToast('error', `${pick(l, 'تعذّر تحميل المجموعة', 'Could not load collection')}: ${errorText(e)}`);
        }
      } finally {
        if (aliveRef.current) setCollectionLoading(false);
      }
    },
    [project, pushToast],
  );

  const loadProjectItems = useCallback(async () => {
    setProjectLoading(true);
    try {
      const rows = await bridge.explorer.listItems(project, 'files', { scope: 'project', limit: 20000 });
      if (!aliveRef.current) return;
      setProjectItems(rows);
    } catch (e) {
      if (aliveRef.current) {
        setProjectItems([]);
        const l = useAppStore.getState().lang;
        pushToast('error', `${pick(l, 'تعذّر تحميل ملفات المشروع', 'Could not load project files')}: ${errorText(e)}`);
      }
    } finally {
      if (aliveRef.current) setProjectLoading(false);
    }
  }, [project, pushToast]);

  const refreshAll = useCallback(
    async (opts?: { collection?: string; chain?: string[]; scope?: 'folder' | 'project' }) => {
      const coll = opts?.collection ?? collection;
      const ch = opts?.chain ?? chain;
      const sc = opts?.scope ?? scope;
      const jobs: Array<Promise<unknown>> = [refreshOverview()];
      for (const rel of ch) {
        loadedColsRef.current.add(rel);
        jobs.push(loadColumn(rel));
      }
      if (coll !== 'files') jobs.push(loadCollectionItems(coll));
      if (coll === 'files' && sc === 'project') jobs.push(loadProjectItems());
      await Promise.allSettled(jobs);
      if (aliveRef.current) setPreviewTick((t) => t + 1);
    },
    [collection, chain, scope, refreshOverview, loadColumn, loadCollectionItems, loadProjectItems],
  );

  useEffect(() => {
    refreshRef.current = refreshAll;
  }, [refreshAll]);

  // -------------------------------------------------------------------------
  // Initial load + scan + watcher subscriptions (per project / retry)
  // -------------------------------------------------------------------------
  useEffect(() => {
    aliveRef.current = true;
    let disposed = false;
    let timer: number | undefined;
    let scanTimer: number | undefined;
    let unsubFiles: (() => void) | null = null;
    let unsubProgress: (() => void) | null = null;

    const cached = readExplorerCache(project);
    const preferredChain = normalizedInitialRel
      ? relToChain(normalizedInitialRel)
      : cached?.chain?.length
        ? cached.chain
        : [''];
    const cacheHasPreferred =
      Boolean(cached) && preferredChain.every((rel) => Boolean(cached?.colItems[rel]));
    readyRef.current = Boolean(cached);
    loadedColsRef.current = new Set(cached ? Object.keys(cached.colItems) : []);
    setLoading(!cacheHasPreferred);
    setFatalError(null);
    setOverview(cached?.overview ?? null);
    setColItems(cached?.colItems ?? {});
    setColLoading({});
    setCollectionItems([]);
    setProjectItems([]);
    setCollection('files');
    setScope('folder');
    setChain(preferredChain);
    if (cached?.overview?.viewState) {
      const cvs = cached.overview.viewState;
      if (cvs.mode === 'columns' || cvs.mode === 'icons' || cvs.mode === 'list') setViewMode(cvs.mode);
      if (cvs.sortCol) setSortCol(cvs.sortCol);
      setSortDesc(Boolean(cvs.sortDesc));
    }
    setNavHistory([]);
    setSelected(null);
    setChecked({});
    setPreviewOpen(false);
    setPreviewWindowState('normal');
    setPreviewItem(null);
    setPreviewDetails(null);
    setPreviewError(null);
    setFilterText('');
    setTypeFilter('all');
    setOtherExt(null);
    setActiveTags([]);
    setPendingSelect(null);
    setContextMenu(null);
    setScanning(false);
    setScanProgress(0);

    const scheduleRefresh = () => {
      if (timer !== undefined) window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        timer = undefined;
        void refreshRef.current();
      }, 350);
    };

    const init = async () => {
      try {
        // Subscribe to events AND fetch overview + root column in parallel for sub-second cold start.
        const rootPreload = !cached ? loadColumn('') : null;
        if (rootPreload) loadedColsRef.current.add('');

        const [unsubF, unsubP, ov] = await Promise.all([
          bridge.onFilesChanged((payload) => {
            if (disposed || payload.project !== project) return;
            if (payload.kind === 'scan') {
              setScanning(false);
            }
            if (payload.error) {
              const l = useAppStore.getState().lang;
              pushToast('warning', `${pick(l, 'تغيّر مجلد المشروع', 'Project folder changed')}: ${payload.error}`);
            }
            scheduleRefresh();
          }),
          bridge.onScanProgress((payload) => {
            if (disposed || payload.project !== project) return;
            setScanning(true);
            setScanProgress(payload.scanned);
          }),
          bridge.explorer.overview(project),
        ]);
        unsubFiles = unsubF;
        unsubProgress = unsubP;
        if (disposed) {
          unsubFiles?.();
          unsubProgress?.();
          return;
        }
        setOverview(ov);

        const vs = ov.viewState;
        let initialChain: string[] = normalizedInitialRel ? relToChain(normalizedInitialRel) : [''];
        if (vs) {
          if (vs.mode === 'columns' || vs.mode === 'icons' || vs.mode === 'list') setViewMode(vs.mode);
          if (!normalizedInitialRel) {
            const rel = normalizeRel(vs.currentRel);
            initialChain = rel ? relToChain(rel) : [''];
          }
          setChain(initialChain);
          if (vs.sortCol) setSortCol(vs.sortCol);
          setSortDesc(Boolean(vs.sortDesc));
          const tags = String(vs.tagFilter || '')
            .split(',')
            .map((t) => t.trim())
            .filter((t) => t && t !== 'الكل' && t.toLowerCase() !== 'all');
          if (tags.length > 0) setActiveTags(tags);
          if (isTypeFilterValue(vs.folderFilter)) setTypeFilter(vs.folderFilter);
        } else if (normalizedInitialRel) {
          setChain(initialChain);
        }

        const jobs: Array<Promise<unknown>> = [];
        if (rootPreload) jobs.push(rootPreload);
        for (const rel of initialChain) {
          if (rel === '' && rootPreload) continue;
          loadedColsRef.current.add(rel);
          jobs.push(loadColumn(rel));
        }
        await Promise.allSettled(jobs);
        if (disposed) return;

        readyRef.current = true;
        setLoading(false);
        setColItems((latest) => {
          writeExplorerCache(project, {
            overview: ov,
            chain: initialChain,
            colItems: latest,
          });
          return latest;
        });

        // Start the watcher + deferred, deduplicated background differential scan
        // so initial paint and user interaction stay 100% unblocked.
        void bridge.explorer.startWatch(project).catch(() => undefined);
        scanTimer = window.setTimeout(() => {
          scanTimer = undefined;
          if (disposed) return;
          const scanPromise = runDeduplicatedScan(project);
          if (!scanPromise) return;
          setScanning(true);
          setScanProgress(0);
          void scanPromise
            .then((report) => {
              if (disposed) return;
              setScanning(false);
              setScanProgress(report.scanned);
              if (!report.firstScan && report.added + report.modified + report.removed > 0) {
                const l = useAppStore.getState().lang;
                useAppStore.getState().pushToast(
                  'info',
                  pick(
                    l,
                    `اكتملت الفهرسة: ${report.added} جديد، ${report.modified} معدّل، ${report.removed} محذوف`,
                    `Index updated: ${report.added} new, ${report.modified} modified, ${report.removed} removed`,
                  ),
                );
              }
              if (!disposed) void refreshRef.current();
            })
            .catch((e) => {
              if (disposed) return;
              setScanning(false);
              const msg = errorText(e);
              if (!isDesktopOnlyError(msg)) {
                const l = useAppStore.getState().lang;
                useAppStore.getState().pushToast('error', `${pick(l, 'تعذّرت فهرسة المشروع', 'Project scan failed')}: ${msg}`);
              }
            });
        }, 150);
      } catch (e) {
        if (disposed) return;
        setFatalError(errorText(e));
        setLoading(false);
      }
    };

    void init();

    return () => {
      disposed = true;
      aliveRef.current = false;
      readyRef.current = false;
      if (timer !== undefined) window.clearTimeout(timer);
      if (scanTimer !== undefined) window.clearTimeout(scanTimer);
      unsubFiles?.();
      unsubProgress?.();
      void bridge.explorer.stopWatch(project).catch(() => undefined);
    };
  }, [project, normalizedInitialRel, reloadKey, loadColumn, pushToast]);

  // Keep the persistent localStorage cache fresh as the user navigates or refreshes.
  useEffect(() => {
    if (!readyRef.current || !overview || loading || fatalError) return;
    const t = window.setTimeout(() => {
      writeExplorerCache(project, { overview, chain, colItems });
    }, 800);
    return () => window.clearTimeout(t);
  }, [project, overview, chain, colItems, loading, fatalError]);

  // Safety guard: never allow previewWindowState to stay stuck after floating preview closes.
  useEffect(() => {
    if (!previewOpen) {
      if (previewWindowState !== 'normal') setPreviewWindowState('normal');
      if (previewItem !== null) setPreviewItem(null);
    }
  }, [previewOpen, previewWindowState, previewItem]);

  // Load newly navigated Miller columns as the chain grows.
  useEffect(() => {
    if (loading || fatalError) return;
    for (const rel of chain) {
      if (!loadedColsRef.current.has(rel)) {
        loadedColsRef.current.add(rel);
        void loadColumn(rel);
      }
    }
  }, [chain, loading, fatalError, loadColumn]);

  // Collection changes.
  useEffect(() => {
    if (loading || fatalError || collection === 'files') return;
    void loadCollectionItems(collection);
  }, [collection, loading, fatalError, loadCollectionItems]);

  // Project-wide scope.
  useEffect(() => {
    if (loading || fatalError) return;
    if (collection === 'files' && scope === 'project') void loadProjectItems();
  }, [collection, scope, loading, fatalError, loadProjectItems]);

  // Preview loader (docked = follows selection, floating = explicit modal).
  const previewTarget: ExplorerItem | null = docked
    ? selected && selected.kind !== 'activity'
      ? selected
      : null
    : previewOpen && previewItem && previewItem.kind !== 'activity'
      ? previewItem
      : null;
  const previewTargetPath = previewTarget ? previewTarget.path : null;

  useEffect(() => {
    if (!previewTargetPath) {
      setPreviewDetails(null);
      setPreviewError(null);
      setPreviewLoading(false);
      return;
    }
    let alive = true;
    setPreviewLoading(true);
    setPreviewError(null);
    setPreviewDetails((prev) =>
      prev && prev.item.path.toLowerCase() === previewTargetPath.toLowerCase() ? prev : null,
    );
    bridge.explorer
      .preview(project, previewTargetPath)
      .then((d) => {
        if (!alive) return;
        setPreviewDetails(d);
      })
      .catch((e) => {
        if (!alive) return;
        setPreviewDetails(null);
        setPreviewError(errorText(e));
      })
      .finally(() => {
        if (alive) setPreviewLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [project, previewTargetPath, previewTick]);

  // Late selection (after rename / related jump / new folder).
  useEffect(() => {
    if (!pendingSelect) return;
    const wanted = pendingSelect.toLowerCase();
    const pool: ExplorerItem[] = [
      ...activeItems,
      ...rawActive,
      ...collectionItems,
      ...projectItems,
      ...Object.values(colItems).flat(),
    ];
    const target = pool.find((it) => it.path.toLowerCase() === wanted);
    if (target) {
      setSelected(target);
      setPendingSelect(null);
      return;
    }
    const t = window.setTimeout(() => setPendingSelect(null), 5000);
    return () => window.clearTimeout(t);
  }, [pendingSelect, activeItems, rawActive, collectionItems, projectItems, colItems]);

  // Keep the selected object in sync with freshly loaded rows (rename, tags, favorite…).
  useEffect(() => {
    if (!selected) return;
    const k = itemKey(selected);
    const pools: ExplorerItem[][] =
      collection === 'files'
        ? scope === 'folder'
          ? [rawActive, ...Object.values(colItems)]
          : [rawActive]
        : [collectionItems];
    for (const pool of pools) {
      const fresh = pool.find((it) => itemKey(it) === k);
      if (fresh && fresh !== selected) {
        setSelected(fresh);
        return;
      }
    }
  }, [selected, rawActive, collectionItems, colItems, collection, scope]);

  // Persisted view state (debounced).
  useEffect(() => {
    if (!readyRef.current || loading || fatalError) return;
    const t = window.setTimeout(() => {
      void bridge.explorer
        .saveViewState({
          project,
          currentRel: activeRel,
          mode: viewMode,
          folderFilter: scope === 'folder' ? typeFilter : 'all',
          projectFilter: scope === 'project' ? typeFilter : 'all',
          tagFilter: activeTags.join(','),
          sortCol,
          sortDesc,
        })
        .catch(() => undefined);
    }, 500);
    return () => window.clearTimeout(t);
  }, [project, activeRel, viewMode, scope, typeFilter, activeTags, sortCol, sortDesc, loading, fatalError]);

  // Measure the main content area for deterministic column width lending.
  useEffect(() => {
    const el = mainAreaRef.current;
    if (!el) return;
    const update = () => setContentWidth(el.clientWidth);
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [loading, fatalError]);

  const colWidth = clampColumnWidth(contentWidth, maxCols, uiPrefs.millerColumnWidth);

  // Focus requests coming from the launcher // WORKSPACE rows.
  useEffect(() => {
    if (!focusRequest || focusRequest.project !== project || loading || fatalError) return;
    const section = focusRequest.section;
    clearFocusRequest();
    if (section === 'relations') {
      setRelations({ initialPath: null });
      return;
    }
    if (section === 'map') {
      openProjectMap();
      return;
    }
    if (section === 'specialties') {
      setMatrixOpen(true);
      return;
    }
    const map: Record<string, string> = {
      files: 'files',
      favorites: 'favorites',
      history: 'opened',
      recent: 'added',
      changes: 'changes',
      trash: 'recycle_bin',
    };
    selectCollection(map[section] ?? 'files');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusRequest, project, loading, fatalError, clearFocusRequest]);

  // -------------------------------------------------------------------------
  // Navigation + selection actions
  // -------------------------------------------------------------------------
  function selectCollection(coll: string) {
    setContextMenu(null);
    if (coll === collection) {
      void refreshAll();
      return;
    }
    setNavHistory((h) => [...h.slice(-30), { collection, chain }]);
    setCollection(coll);
    setChecked({});
    setSelected(null);
    if (previewWindowState !== 'minimized') {
      setPreviewOpen(false);
      setPreviewWindowState('normal');
    }
    setFilterText('');
    setTypeFilter('all');
    setOtherExt(null);
    const def = defaultSortFor(coll);
    setSortCol(def.col);
    setSortDesc(def.desc);
  }

  function goToChain(newChain: string[], push = true) {
    const clean = (newChain.length ? newChain : ['']).map((r) => normalizeRel(r));
    if (push) setNavHistory((h) => [...h.slice(-30), { collection, chain }]);
    setCollection('files');
    setScope('folder');
    setChain(clean);
    setSelected(null);
    if (previewWindowState !== 'minimized') {
      setPreviewOpen(false);
      setPreviewWindowState('normal');
    }
    setChecked({});
    setContextMenu(null);
  }

  function openFolder(rel: string) {
    goToChain(relToChain(rel), true);
  }

  function goBack(): boolean {
    if (navHistory.length > 0) {
      const prev = navHistory[navHistory.length - 1];
      setNavHistory((h) => h.slice(0, -1));
      setCollection(prev.collection);
      setChain((prev.chain.length ? prev.chain : ['']).map(normalizeRel));
      if (prev.collection === 'files') setScope('folder');
      setSelected(null);
      if (previewWindowState !== 'minimized') {
        setPreviewOpen(false);
        setPreviewWindowState('normal');
      }
      setChecked({});
      setContextMenu(null);
      return true;
    }
    if (collection !== 'files') {
      setCollection('files');
      setSelected(null);
      if (previewWindowState !== 'minimized') {
        setPreviewOpen(false);
        setPreviewWindowState('normal');
      }
      setChecked({});
      return true;
    }
    if (chain.length > 1) {
      setChain(chain.slice(0, -1));
      setSelected(null);
      if (previewWindowState !== 'minimized') {
        setPreviewOpen(false);
        setPreviewWindowState('normal');
      }
      setChecked({});
      return true;
    }
    return false;
  }

  function goUp() {
    if (collection !== 'files') {
      goToChain(chain, false);
      return;
    }
    if (chain.length > 1) goToChain(chain.slice(0, -1), false);
  }

  function toggleCheck(item: ExplorerItem) {
    setChecked((prev) => {
      const k = itemKey(item);
      const next = { ...prev };
      if (next[k]) delete next[k];
      else next[k] = item;
      return next;
    });
  }

  function toggleCheckAll() {
    const allChecked =
      activeItems.length > 0 && activeItems.every((it) => Boolean(checked[itemKey(it)]));
    setChecked((prev) => {
      const next = { ...prev };
      if (allChecked) {
        for (const it of activeItems) delete next[itemKey(it)];
      } else {
        for (const it of activeItems) next[itemKey(it)] = it;
      }
      return next;
    });
  }

  function handleSelect(item: ExplorerItem) {
    setSelected(item);
  }

  function handleMillerClick(colIndex: number, item: ExplorerItem, event: ReactMouseEvent) {
    if (event.ctrlKey || event.metaKey) {
      toggleCheck(item);
      return;
    }
    const absIdx = Math.max(0, Math.min(chain.length - 1, colIndex));
    if (isFolderItem(item)) {
      const targetRel = normalizeRel(item.rel);
      if (chain[absIdx + 1] === targetRel) return;
      setNavHistory((h) => [...h.slice(-30), { collection: 'files', chain }]);
      const prefix = chain.slice(0, absIdx + 1);
      setChain([...prefix, targetRel]);
      setSelected(null);
      if (previewWindowState !== 'minimized') {
        setPreviewOpen(false);
        setPreviewWindowState('normal');
      }
      setContextMenu(null);
      return;
    }
    if (absIdx < chain.length - 1) setChain(chain.slice(0, absIdx + 1));
    setSelected(item);
  }

  function handleMillerEmptyClick(colIndex: number) {
    const absIdx = Math.max(0, Math.min(chain.length - 1, colIndex));
    setContextMenu(null);
    if (absIdx < chain.length - 1) {
      setNavHistory((h) => [...h.slice(-30), { collection: 'files', chain }]);
      setChain(chain.slice(0, absIdx + 1));
      setSelected(null);
      if (previewWindowState !== 'minimized') {
        setPreviewOpen(false);
        setPreviewWindowState('normal');
      }
      return;
    }
    setSelected(null);
  }

  function handleMillerDoubleClick(_colIndex: number, item: ExplorerItem) {
    if (isFolderItem(item)) return; // single click already navigates into the folder
    activateItem(item);
  }

  function openPreviewModal(item: ExplorerItem) {
    setSelected(item);
    setPreviewItem(item);
    setPreviewWindowState('normal');
    setPreviewOpen(true);
  }

  function openFolderExternal(path: string, name: string) {
    void bridge.platform.openExternal(path).catch((e) => {
      pushToast('error', `${pick(lang, 'تعذّر الفتح', 'Could not open')} «${name}»: ${errorText(e)}`);
    });
  }

  function openFileExternal(item: ExplorerItem) {
    void bridge.explorer
      .openFile(project, item.path)
      .then(() => {
        setPreviewTick((t) => t + 1);
        window.setTimeout(() => {
          void refreshRef.current();
        }, 500);
      })
      .catch((e) => {
        pushToast('error', `${pick(lang, 'تعذّر فتح الملف', 'Could not open file')} «${item.name}»: ${errorText(e)}`);
      });
  }

  function openCadViewer(path: string, name: string) {
    void bridge.cad
      .openViewer(path)
      .then(() => {
        pushToast(
          'success',
          pick(
            lang,
            `فُتح «${name}» في عارض CAD التفاعلي.`,
            `"${name}" opened in the interactive CAD viewer.`,
          ),
        );
      })
      .catch((e) => {
        pushToast(
          'error',
          `${pick(lang, 'تعذّر فتح عارض CAD', 'Could not open the CAD viewer')} «${name}»: ${errorText(e)}`,
        );
      });
  }

  function handleExtractedFile(f: ExtractedFileInfo) {
    setArchiveBrowser(null);
    if (isCadName(f.fullPath) || isCadName(f.name)) {
      openCadViewer(f.fullPath, f.name);
      return;
    }
    void bridge.platform
      .openExternal(f.fullPath)
      .then(() => {
        pushToast(
          'info',
          pick(lang, `فُتح «${f.name}» في التطبيق الافتراضي`, `"${f.name}" opened in the default app`),
        );
      })
      .catch((e) =>
        pushToast(
          'error',
          `${pick(lang, 'تعذّر فتح الملف', 'Could not open the file')} «${f.name}»: ${errorText(e)}`,
        ),
      );
  }

  function handleOpenExternal(item: ExplorerItem) {
    if (item.kind === 'activity') return;
    if (item.kind === 'recycle_item') {
      openFolderExternal(item.path, item.name);
      return;
    }
    if (isFolderItem(item)) {
      openFolderExternal(item.path, item.name);
      return;
    }
    openFileExternal(item);
  }

  function activateItem(item: ExplorerItem) {
    if (item.kind === 'activity') {
      openActivityForItem(item);
      return;
    }
    if (item.kind === 'recycle_item') {
      openPreviewModal(item);
      return;
    }
    if (isFolderItem(item)) {
      openFolder(item.rel);
      return;
    }
    if (item.kind === 'file' && isCadName(item.name)) {
      openCadViewer(item.path, item.name);
      return;
    }
    if (item.kind === 'file' && isArchiveName(item.name)) {
      setArchiveBrowser({ path: item.path, name: item.name });
      return;
    }
    openFileExternal(item);
  }

  function togglePreview() {
    if (selected) {
      if (selected.kind === 'activity') {
        openActivityForItem(selected);
        return;
      }
      if (docked) {
        setPreviewTick((t) => t + 1);
        return;
      }
      if (previewOpen && previewItem && itemKey(previewItem) === itemKey(selected)) {
        if (previewWindowState === 'minimized') {
          setPreviewWindowState('normal');
          return;
        }
        setPreviewOpen(false);
        setPreviewWindowState('normal');
        return;
      }
      setPreviewItem(selected);
      setPreviewWindowState('normal');
      setPreviewOpen(true);
      return;
    }
    if (!docked && previewOpen) {
      if (previewWindowState === 'minimized') {
        setPreviewWindowState('normal');
      } else {
        setPreviewOpen(false);
        setPreviewWindowState('normal');
      }
    }
  }

  function copyPath(item: ExplorerItem) {
    if (!item.path) {
      pushToast('info', pick(lang, 'لا يوجد مسار لهذا السطر.', 'This row has no path.'));
      return;
    }
    if (!navigator.clipboard || !navigator.clipboard.writeText) {
      pushToast('error', pick(lang, 'الحافظة غير متاحة في هذه البيئة.', 'Clipboard is unavailable in this environment.'));
      return;
    }
    void navigator.clipboard
      .writeText(item.path)
      .then(() => pushToast('success', pick(lang, 'تم نسخ المسار', 'Path copied')))
      .catch(() => pushToast('error', pick(lang, 'تعذّر النسخ إلى الحافظة', 'Could not copy to clipboard')));
  }

  function revealItem(item: ExplorerItem) {
    void bridge.platform.revealInFileManager(item.path).catch((e) => {
      pushToast('error', `${pick(lang, 'تعذّر الإظهار في المستكشف', 'Could not reveal in file manager')}: ${errorText(e)}`);
    });
  }

  function quickPrint(item: ExplorerItem) {
    if (item.kind === 'recycle_item' || isFolderItem(item)) return;
    // Opens the full Quick Print Suite with this file pre-selected. The dialog
    // lets the user add more files, pick a printer and tune every option.
    usePhase6Store.getState().openQuickPrint({
      project: null,
      paths: [item.path],
      currentPage: 1,
    });
  }

  function openProjectMap() {
    usePhase6Store.getState().openLogMap({ scope: 'project', project });
  }

  function handleDwg(item: ExplorerItem) {
    openCadViewer(item.path, item.name);
  }

  // -------------------------------------------------------------------------
  // Tags, favorites, recycle bin, clipboard, prompts
  // -------------------------------------------------------------------------
  function toastOutcome(
    outcome: { completed: number; failed: string[] },
    arDone: (n: number) => string,
    enDone: (n: number) => string,
  ) {
    if (outcome.completed > 0 || outcome.failed.length === 0) {
      pushToast(
        outcome.failed.length > 0 ? 'warning' : 'success',
        pick(lang, arDone(outcome.completed), enDone(outcome.completed)),
      );
    }
    if (outcome.failed.length > 0) {
      pushToast(
        'error',
        `${pick(lang, 'فشل', 'Failed')} ${outcome.failed.length}: ${outcome.failed[0]}`,
      );
    }
  }

  function openTagModalFor(items: ExplorerItem[]) {
    const targets = items.filter((it) => it.kind === 'file' || it.kind === 'folder');
    if (targets.length === 0) {
      pushToast('info', pick(lang, 'لا توجد عناصر قابلة للوسم.', 'No taggable items selected.'));
      return;
    }
    const first = targets[0].tags;
    const common = first.filter((t) => targets.every((it) => it.tags.some((x) => tagEq(x, t))));
    setTagModal({
      paths: targets.map((it) => it.path),
      initialTags: common,
      subtitle: pick(lang, `${targets.length} عنصر محدد`, `${targets.length} selected item(s)`),
    });
  }

  function saveTags(tags: string[]) {
    if (!tagModal || tagBusy) return;
    setTagBusy(true);
    void bridge.explorer
      .applyTags(project, tagModal.paths, tags)
      .then(async (n) => {
        pushToast('success', pick(lang, `تم تحديث وسوم ${n} عنصر`, `Tags updated on ${n} item(s)`));
        setTagModal(null);
        await refreshAll();
      })
      .catch((e) => pushToast('error', `${pick(lang, 'تعذّر حفظ الوسوم', 'Could not save tags')}: ${errorText(e)}`))
      .finally(() => setTagBusy(false));
  }

  function saveCatalog(tags: string[]) {
    if (tagsManagerBusy) return;
    setTagsManagerBusy(true);
    void bridge.explorer
      .setProjectTags(project, tags)
      .then(async (saved) => {
        pushToast('success', pick(lang, `تم حفظ كتالوج الوسوم (${saved.length})`, `Tag catalog saved (${saved.length})`));
        setTagsManagerOpen(false);
        await refreshAll();
      })
      .catch((e) => pushToast('error', `${pick(lang, 'تعذّر حفظ الكتالوج', 'Could not save catalog')}: ${errorText(e)}`))
      .finally(() => setTagsManagerBusy(false));
  }

  function toggleFavoriteFor(items: ExplorerItem[], favorite?: boolean) {
    const targets = items.filter(isRegularItem);
    if (targets.length === 0) {
      pushToast('info', pick(lang, 'لا توجد عناصر مفضلة قابلة للتحديث.', 'No favorite-capable items selected.'));
      return;
    }
    void bridge.explorer
      .toggleFavorite(project, targets.map((t) => t.path), favorite)
      .then(async (out) => {
        pushToast(
          'success',
          out.favorited
            ? pick(lang, `أُضيف ${out.count} إلى المفضلة`, `Added ${out.count} to favorites`)
            : pick(lang, `أُزيل ${out.count} من المفضلة`, `Removed ${out.count} from favorites`),
        );
        await refreshAll();
      })
      .catch((e) => pushToast('error', `${pick(lang, 'تعذّر تحديث المفضلة', 'Could not update favorites')}: ${errorText(e)}`));
  }

  function setClipboardFrom(items: ExplorerItem[], mode: 'copy' | 'cut') {
    const targets = items.filter(isRegularItem);
    if (targets.length === 0) {
      pushToast('info', pick(lang, 'لا توجد عناصر قابلة للنسخ أو النقل.', 'No copyable items selected.'));
      return;
    }
    setClipboard({ mode, paths: targets.map((t) => t.path) });
    pushToast(
      'info',
      mode === 'copy'
        ? pick(lang, `نُسخ ${targets.length} عنصر إلى الحافظة`, `${targets.length} item(s) copied to clipboard`)
        : pick(lang, `قُصّ ${targets.length} عنصر إلى الحافظة`, `${targets.length} item(s) cut to clipboard`),
    );
  }

  function pasteInto(targetRel?: string) {
    if (!clipboard || clipboard.paths.length === 0) {
      pushToast('info', pick(lang, 'الحافظة فارغة.', 'Clipboard is empty.'));
      return;
    }
    const target = targetRel ?? activeRel;
    const cut = clipboard.mode === 'cut';
    void bridge.explorer
      .copyMove(project, clipboard.paths, target, cut)
      .then(async (out) => {
        toastOutcome(
          out,
          (n) => (cut ? `نُقل ${n} عنصر إلى /${target}` : `نُسخ ${n} عنصر إلى /${target}`),
          (n) => (cut ? `Moved ${n} item(s) to /${target}` : `Copied ${n} item(s) to /${target}`),
        );
        let nextChain = chain;
        if (cut && out.completed > 0) {
          const movedRels = clipboard.paths
            .map((p) => relForPath(p))
            .filter((r): r is string => Boolean(r));
          const cutIdx = chain.findIndex(
            (rel) => rel !== '' && movedRels.some((mr) => rel === mr || rel.startsWith(`${mr}/`)),
          );
          if (cutIdx > 0) {
            nextChain = chain.slice(0, cutIdx);
            setChain(nextChain);
            setSelected(null);
            setPreviewOpen(false);
          }
          setClipboard(null);
        }
        if (out.completed > 0) await refreshAll({ chain: nextChain });
      })
      .catch((e) => pushToast('error', `${pick(lang, 'تعذّر اللصق', 'Paste failed')}: ${errorText(e)}`));
  }

  function openNewFolderPrompt(targetRel?: string) {
    setPrompt({ kind: 'newFolder', targetRel: targetRel ?? activeRel, busy: false, error: null });
  }

  function openRenamePrompt(item: ExplorerItem) {
    if (item.kind !== 'file' && item.kind !== 'folder') {
      pushToast('info', pick(lang, 'إعادة التسمية متاحة لملفات ومجلدات المشروع فقط.', 'Rename is only available for project files and folders.'));
      return;
    }
    setPrompt({ kind: 'rename', targetItem: item, busy: false, error: null });
  }

  function openAddFilesPrompt(targetRel?: string) {
    setPrompt({ kind: 'addFiles', targetRel: targetRel ?? activeRel, busy: false, error: null });
  }

  function submitPrompt(value: string) {
    if (!prompt || prompt.busy) return;
    const current = prompt;
    setPrompt({ ...current, busy: true, error: null });
    void (async () => {
      try {
        if (current.kind === 'newFolder') {
          const out = await bridge.explorer.createFolder(project, current.targetRel ?? '', value);
          if (out.completed === 0 && out.failed.length > 0) throw new Error(out.failed[0]);
          pushToast('success', pick(lang, `تم إنشاء المجلد «${value}»`, `Folder "${value}" created`));
          setPrompt(null);
          if (out.paths.length > 0) setPendingSelect(out.paths[0]);
          await refreshAll();
        } else if (current.kind === 'rename' && current.targetItem) {
          const item = current.targetItem;
          const out = await bridge.explorer.rename(project, item.path, value);
          pushToast(
            'success',
            pick(
              lang,
              `تمت إعادة التسمية إلى «${out.newName}» (${out.updatedRows} سجل محدّث)`,
              `Renamed to "${out.newName}" (${out.updatedRows} row(s) updated)`,
            ),
          );
          setPrompt(null);
          let nextChain = chain;
          if (isFolderItem(item)) {
            const oldRel = normalizeRel(item.rel);
            const newRel = normalizeRel(out.newRel);
            nextChain = chain.map((rel) =>
              rel === oldRel || rel.startsWith(`${oldRel}/`) ? `${newRel}${rel.slice(oldRel.length)}` : rel,
            );
            if (nextChain.join('/') !== chain.join('/')) {
              setChain(nextChain);
              setNavHistory((h) =>
                h.map((entry) => ({
                  ...entry,
                  chain: entry.chain.map((rel) =>
                    rel === oldRel || rel.startsWith(`${oldRel}/`) ? `${newRel}${rel.slice(oldRel.length)}` : rel,
                  ),
                })),
              );
            }
          }
          setPendingSelect(out.newPath);
          await refreshAll({ chain: nextChain });
        } else if (current.kind === 'addFiles') {
          const sources = value
            .split(/\r?\n/)
            .map((s) => s.trim().replace(/^"(.*)"$/, '$1').replace(/^'(.*)'$/, '$1'))
            .filter(Boolean);
          if (sources.length === 0) {
            throw new Error(pick(lang, 'أدخل مسارًا واحدًا على الأقل.', 'Enter at least one path.'));
          }
          const out = await bridge.explorer.addExternalFiles(project, current.targetRel ?? '', sources);
          if (out.completed > 0) {
            pushToast(
              'success',
              pick(lang, `أُضيف ${out.completed} ملف إلى المشروع`, `Added ${out.completed} file(s) to the project`),
            );
          }
          if (out.failed.length > 0) {
            pushToast(
              'warning',
              pick(lang, `فشل ${out.failed.length} مسار: ${out.failed[0]}`, `Failed ${out.failed.length} path(s): ${out.failed[0]}`),
            );
          }
          if (out.completed === 0 && out.failed.length > 0) throw new Error(out.failed[0]);
          setPrompt(null);
          await refreshAll();
        }
      } catch (e) {
        setPrompt((p) => (p ? { ...p, busy: false, error: errorText(e) } : p));
      }
    })();
  }

  function softDeleteItems(items: ExplorerItem[]) {
    const regular = items.filter(isRegularItem);
    if (regular.length === 0) return;
    const names = regular.slice(0, 3).map((r) => r.name).join('، ');
    setConfirm({
      title: pick(lang, 'نقل إلى سلة المحذوفات', 'Move to Recycle Bin'),
      message: pick(
        lang,
        `سيتم نقل ${regular.length} عنصر إلى سلة المحذوفات الداخلية (${names}${regular.length > 3 ? '…' : ''}). يمكنك استعادتها لاحقًا من سلة المحذوفات.`,
        `${regular.length} item(s) will be moved to the internal Recycle Bin (${names}${regular.length > 3 ? '…' : ''}). You can restore them later from the Recycle Bin.`,
      ),
      confirmLabel: pick(lang, 'نقل إلى السلة', 'Move to Recycle Bin'),
      icon: 'delete',
      danger: true,
      run: async () => {
        const out = await bridge.explorer.softDelete(project, regular.map((r) => r.path));
        toastOutcome(out, (n) => `نُقل ${n} عنصر إلى سلة المحذوفات`, (n) => `Moved ${n} item(s) to the Recycle Bin`);
        const keys = new Set(regular.map((r) => itemKey(r)));
        setChecked((prev) => {
          const next = { ...prev };
          for (const k of keys) delete next[k];
          return next;
        });
        const folderRels = regular.filter(isFolderItem).map((r) => normalizeRel(r.rel));
        let nextChain = chain;
        if (folderRels.length > 0) {
          const cutIdx = chain.findIndex(
            (rel) => rel !== '' && folderRels.some((fr) => rel === fr || rel.startsWith(`${fr}/`)),
          );
          if (cutIdx > 0) {
            nextChain = chain.slice(0, cutIdx);
            setChain(nextChain);
          }
        }
        if (selected && keys.has(itemKey(selected))) {
          setSelected(null);
          setPreviewOpen(false);
        }
        await refreshAll({ chain: nextChain });
      },
    });
  }

  function restoreItems(items: ExplorerItem[]) {
    const rec = items.filter((it) => it.kind === 'recycle_item');
    if (rec.length === 0) return;
    void bridge.explorer
      .restore(project, rec.map((r) => r.path))
      .then(async (out) => {
        toastOutcome(out, (n) => `استُعيد ${n} عنصر إلى موضعه الأصلي`, (n) => `Restored ${n} item(s) to the original location`);
        const keys = new Set(rec.map((r) => itemKey(r)));
        setChecked((prev) => {
          const next = { ...prev };
          for (const k of keys) delete next[k];
          return next;
        });
        if (selected && keys.has(itemKey(selected))) {
          setSelected(null);
          setPreviewOpen(false);
        }
        await refreshAll();
      })
      .catch((e) => pushToast('error', `${pick(lang, 'تعذّرت الاستعادة', 'Restore failed')}: ${errorText(e)}`));
  }

  function permanentDeleteItems(items: ExplorerItem[]) {
    const rec = items.filter((it) => it.kind === 'recycle_item');
    if (rec.length === 0) return;
    setConfirm({
      title: pick(lang, 'حذف نهائي', 'Delete Permanently'),
      message: pick(
        lang,
        `سيتم حذف ${rec.length} عنصر نهائيًا من سلة المحذوفات ولا يمكن التراجع عن ذلك.`,
        `${rec.length} item(s) will be permanently deleted from the Recycle Bin. This cannot be undone.`,
      ),
      confirmLabel: pick(lang, 'حذف نهائي', 'Delete Permanently'),
      icon: 'delete_forever',
      danger: true,
      run: async () => {
        const out = await bridge.explorer.emptyRecycleBin(project, rec.map((r) => r.path));
        toastOutcome(out, (n) => `حُذف ${n} عنصر نهائيًا`, (n) => `Permanently deleted ${n} item(s)`);
        const keys = new Set(rec.map((r) => itemKey(r)));
        setChecked((prev) => {
          const next = { ...prev };
          for (const k of keys) delete next[k];
          return next;
        });
        if (selected && keys.has(itemKey(selected))) {
          setSelected(null);
          setPreviewOpen(false);
        }
        await refreshAll();
      },
    });
  }

  function confirmEmptyRecycleBin() {
    setConfirm({
      title: pick(lang, 'تفريغ سلة المحذوفات', 'Empty Recycle Bin'),
      message: pick(
        lang,
        'سيتم حذف جميع العناصر الموجودة في سلة المحذوفات الداخلية لهذا المشروع نهائيًا.',
        'Every item in this project\'s internal Recycle Bin will be permanently deleted.',
      ),
      confirmLabel: pick(lang, 'تفريغ السلة', 'Empty Recycle Bin'),
      icon: 'delete_sweep',
      danger: true,
      run: async () => {
        const out = await bridge.explorer.emptyRecycleBin(project);
        toastOutcome(out, (n) => `تم تفريغ السلة (${n} عنصر)`, (n) => `Recycle Bin emptied (${n} item(s))`);
        setChecked({});
        if (selected && selected.kind === 'recycle_item') {
          setSelected(null);
          setPreviewOpen(false);
        }
        await refreshAll();
      },
    });
  }

  function deleteActivityItems(items: ExplorerItem[], clearAll = false) {
    const ids = items
      .map((it) => it.activityId)
      .filter((n): n is number => typeof n === 'number');
    if (!clearAll && ids.length === 0) return;
    const run = async () => {
      const n = await bridge.explorer.deleteActivity(project, clearAll ? { clearAll: true } : { ids });
      pushToast('success', pick(lang, `حُذف ${n} سجل نشاط`, `Deleted ${n} activity row(s)`));
      const keys = new Set(items.map((it) => itemKey(it)));
      setChecked((prev) => {
        const next = { ...prev };
        for (const k of keys) delete next[k];
        return next;
      });
      if (!clearAll && selected && keys.has(itemKey(selected))) setSelected(null);
      await refreshAll();
    };
    setConfirm({
      title: clearAll
        ? pick(lang, 'حذف كل سجل النشاط', 'Clear Entire Activity Log')
        : pick(lang, 'حذف سجلات النشاط', 'Delete Activity Rows'),
      message: clearAll
        ? pick(lang, 'سيتم حذف جميع سجلات النشاط لهذا المشروع نهائيًا.', 'Every activity row for this project will be permanently deleted.')
        : pick(lang, `سيتم حذف ${ids.length} سجل نشاط نهائيًا.`, `${ids.length} activity row(s) will be permanently deleted.`),
      confirmLabel: pick(lang, 'حذف', 'Delete'),
      icon: 'delete_sweep',
      danger: true,
      run,
    });
  }

  function triggerDelete(items: ExplorerItem[]) {
    if (items.length === 0) return;
    const rec = items.filter((it) => it.kind === 'recycle_item');
    if (rec.length > 0) {
      permanentDeleteItems(rec);
      return;
    }
    const act = items.filter((it) => it.kind === 'activity');
    if (act.length > 0) {
      deleteActivityItems(act);
      return;
    }
    softDeleteItems(items);
  }

  function runDeleteSelection() {
    const items = checkedList.length > 0 ? checkedList : selected ? [selected] : [];
    triggerDelete(items);
  }

  function itToActivityRow(it: ExplorerItem): ExplorerActivityRow {
    return {
      id: it.activityId ?? 0,
      action: it.action ?? it.name,
      details: it.details ?? '',
      path: it.path,
      occurredAt: it.occurredAt ?? it.lastOpen ?? '',
    };
  }

  function openActivityForItem(item: ExplorerItem) {
    if (item.kind === 'activity') {
      setActivityModal({
        title: pick(lang, 'سجل النشاط', 'Activity History'),
        subtitle: item.action ?? item.name,
        rows: [itToActivityRow(item)],
        scope: 'item',
      });
      return;
    }
    if (!item.path) return;
    if (previewDetails && previewDetails.item.path.toLowerCase() === item.path.toLowerCase()) {
      setActivityModal({
        title: `${item.name} — ${pick(lang, 'سجل النشاط', 'Activity History')}`,
        subtitle: item.rel || item.path,
        rows: previewDetails.activityHistory,
        scope: 'item',
      });
      return;
    }
    void bridge.explorer
      .preview(project, item.path)
      .then((d) => {
        setActivityModal({
          title: `${item.name} — ${pick(lang, 'سجل النشاط', 'Activity History')}`,
          subtitle: item.rel || item.path,
          rows: d.activityHistory,
          scope: 'item',
        });
      })
      .catch((e) => pushToast('error', `${pick(lang, 'تعذّر تحميل سجل النشاط', 'Could not load activity history')}: ${errorText(e)}`));
  }

  function handleDeleteActivityRow(id: number) {
    if (activityBusy || id <= 0) return;
    setActivityBusy(true);
    void bridge.explorer
      .deleteActivity(project, { ids: [id] })
      .then(async (n) => {
        pushToast('success', pick(lang, `حُذف ${n} سجل نشاط`, `Deleted ${n} activity row(s)`));
        setActivityModal((m) => (m ? { ...m, rows: m.rows.filter((r) => r.id !== id) } : m));
        await refreshAll();
      })
      .catch((e) => pushToast('error', `${pick(lang, 'تعذّر حذف السجل', 'Could not delete activity row')}: ${errorText(e)}`))
      .finally(() => setActivityBusy(false));
  }

  function handleClearActivityModal() {
    if (activityBusy || !activityModal) return;
    const rows = activityModal.rows;
    const ids = rows.map((r) => r.id).filter((n) => n > 0);
    setActivityBusy(true);
    void bridge.explorer
      .deleteActivity(project, activityModal.scope === 'global' ? { clearAll: true } : { ids })
      .then(async (n) => {
        pushToast('success', pick(lang, `حُذف ${n} سجل نشاط`, `Deleted ${n} activity row(s)`));
        setActivityModal(null);
        await refreshAll();
      })
      .catch((e) => pushToast('error', `${pick(lang, 'تعذّر حذف السجل', 'Could not delete activity')}: ${errorText(e)}`))
      .finally(() => setActivityBusy(false));
  }

  function relForPath(abs: string): string | null {
    const root = overview?.root ?? '';
    if (!root) return null;
    const a = abs.replace(/\\/g, '/');
    const r = root.replace(/\\/g, '/').replace(/\/+$/, '');
    if (a.toLowerCase().startsWith(`${r.toLowerCase()}/`)) {
      return normalizeRel(a.slice(r.length + 1));
    }
    return null;
  }

  function handleJumpRelated(rf: RelatedFile) {
    setRelations(null);
    const rel = relForPath(rf.path) ?? (rf.rel && !rf.rel.includes(':') ? normalizeRel(rf.rel) : '');
    if (!rel) {
      pushToast('warning', pick(lang, 'الملف المرتبط خارج مجلد المشروع.', 'The linked file is outside the project folder.'));
      return;
    }
    try {
      localStorage.setItem('rasd_focus_tree_node', rf.treeId);
    } catch {
      // storage unavailable — navigation still works
    }
    setPendingSelect(rf.path);
    goToChain(relToChain(parentRel(rel)), true);
  }

  function clearFilters() {
    setFilterText('');
    setTypeFilter('all');
    setOtherExt(null);
    setActiveTags([]);
    if (collection === 'files') setScope('folder');
  }

  function changeScope(next: 'folder' | 'project') {
    if (next === scope) return;
    setScope(next);
    setSelected(null);
    setChecked({});
    setPreviewOpen(false);
    setContextMenu(null);
  }

  function toggleTagFilter(tag: string) {
    setActiveTags((prev) =>
      prev.some((t) => tagEq(t, tag)) ? prev.filter((t) => !tagEq(t, tag)) : [...prev, tag],
    );
  }

  function handleSort(col: string) {
    if (sortCol === col) setSortDesc((d) => !d);
    else {
      setSortCol(col);
      setSortDesc(false);
    }
  }

  function scanNow() {
    if (scanning) return;
    setScanning(true);
    setScanProgress(0);
    void bridge.explorer
      .scan(project)
      .then(async (report) => {
        setScanning(false);
        setScanProgress(report.scanned);
        pushToast(
          'success',
          pick(
            lang,
            `اكتملت الفهرسة: ${report.scanned} ملف (${report.added} جديد، ${report.modified} معدّل، ${report.removed} محذوف)`,
            `Index complete: ${report.scanned} files (${report.added} new, ${report.modified} modified, ${report.removed} removed)`,
          ),
        );
        await refreshAll();
        if (report.errors > 0) {
          pushToast('warning', pick(lang, `تخطّت الفهرسة ${report.errors} مسارًا غير قابل للقراءة.`, `Scan skipped ${report.errors} unreadable path(s).`));
        }
      })
      .catch((e) => {
        setScanning(false);
        pushToast('error', `${pick(lang, 'تعذّرت الفهرسة', 'Scan failed')}: ${errorText(e)}`);
      });
  }

  function exportBackup() {
    void bridge.projects
      .exportBackup(project)
      .then((path) => pushToast('success', pick(lang, `تم تصدير النسخة الاحتياطية: ${path}`, `Backup exported: ${path}`)))
      .catch((e) => pushToast('error', `${pick(lang, 'تعذّر تصدير النسخة', 'Could not export backup')}: ${errorText(e)}`));
  }

  // -------------------------------------------------------------------------
  // Context menus (items, empty space, Miller columns)
  // -------------------------------------------------------------------------
  function openItemContext(event: ReactMouseEvent, item: ExplorerItem) {
    event.preventDefault();
    event.stopPropagation();
    const key = itemKey(item);
    if (!checked[key]) setSelected(item);
    setContextMenu({ x: event.clientX, y: event.clientY, items: buildItemMenu(item) });
  }

  function buildItemMenu(item: ExplorerItem): ContextMenuItem[] {
    const folder = isFolderItem(item);
    const preview = () => {
      if (docked) setSelected(item);
      else if (previewOpen && previewItem && itemKey(previewItem) === itemKey(item)) setPreviewOpen(false);
      else openPreviewModal(item);
    };

    if (item.kind === 'activity') {
      return [
        {
          label: pick(lang, 'عرض تفاصيل النشاط', 'View activity details'),
          icon: 'info',
          onClick: () => openActivityForItem(item),
        },
        {
          label: pick(lang, 'نسخ المسار', 'Copy path'),
          icon: 'content_copy',
          disabled: !item.path,
          onClick: () => copyPath(item),
        },
        {
          label: pick(lang, 'إظهار الملف في المستكشف', 'Reveal file in file manager'),
          icon: 'folder_open',
          disabled: !item.path,
          onClick: () => revealItem(item),
        },
        {
          label: pick(lang, 'حذف سجل النشاط', 'Delete activity row'),
          icon: 'delete',
          danger: true,
          dividerBefore: true,
          onClick: () => deleteActivityItems([item]),
        },
      ];
    }

    if (item.kind === 'recycle_item') {
      return [
        { label: pick(lang, 'معاينة', 'Preview'), icon: 'visibility', onClick: preview },
        {
          label: pick(lang, 'استعادة إلى الموضع الأصلي', 'Restore to original location'),
          icon: 'restore',
          onClick: () => restoreItems([item]),
        },
        {
          label: pick(lang, 'فتح العنصر المؤقت', 'Open recycled item'),
          icon: 'open_in_new',
          onClick: () => handleOpenExternal(item),
        },
        {
          label: pick(lang, 'نسخ المسار', 'Copy path'),
          icon: 'link',
          onClick: () => copyPath(item),
        },
        {
          label: pick(lang, 'إظهار في المستكشف', 'Reveal in file manager'),
          icon: 'folder_open',
          onClick: () => revealItem(item),
        },
        {
          label: pick(lang, 'حذف نهائي', 'Delete permanently'),
          icon: 'delete_forever',
          danger: true,
          dividerBefore: true,
          onClick: () => permanentDeleteItems([item]),
        },
      ];
    }

    const items: ContextMenuItem[] = [
      {
        label: folder ? pick(lang, 'فتح المجلد', 'Open folder') : pick(lang, 'فتح الملف', 'Open file'),
        icon: folder ? 'folder_open' : 'open_in_new',
        onClick: () => activateItem(item),
      },
      ...(folder
        ? [
            {
              label: pick(lang, 'فتح في تاب جديدة', 'Open in new tab'),
              icon: 'open_in_new',
              onClick: () => useTabsStore.getState().openProjectFolderTab(project, item.rel, item.name),
            },
          ]
        : []),
      { label: pick(lang, 'معاينة', 'Preview'), icon: 'visibility', onClick: preview },
    ];
    if (!folder) {
      items.push({
        label: pick(lang, 'طباعة سريعة', 'Quick Print'),
        icon: 'print',
        onClick: () => quickPrint(item),
      });
    }
    items.push({
      label: folder
        ? pick(lang, 'فتح في مستكشف النظام', 'Open in system file manager')
        : pick(lang, 'فتح بالتطبيق الافتراضي', 'Open in default app'),
      icon: 'open_in_new',
      onClick: () => handleOpenExternal(item),
    });
    if (!folder) {
      items.push({
        label: pick(lang, 'شجرة الملفات المرتبطة', 'Related files tree'),
        icon: 'account_tree',
        onClick: () => setRelations({ initialPath: item.path }),
      });
    }
    items.push(
      {
        label: pick(lang, 'الوسوم…', 'Tags…'),
        icon: 'sell',
        dividerBefore: true,
        onClick: () => openTagModalFor([item]),
      },
      {
        label: item.favorite
          ? pick(lang, 'إزالة من المفضلة', 'Remove from favorites')
          : pick(lang, 'إضافة إلى المفضلة', 'Add to favorites'),
        icon: 'star',
        onClick: () => toggleFavoriteFor([item]),
      },
      {
        label: pick(lang, 'إعادة التسمية (F2)', 'Rename (F2)'),
        icon: 'edit',
        onClick: () => openRenamePrompt(item),
      },
      {
        label: pick(lang, 'نسخ (Ctrl+C)', 'Copy (Ctrl+C)'),
        icon: 'content_copy',
        dividerBefore: true,
        onClick: () => setClipboardFrom([item], 'copy'),
      },
      {
        label: pick(lang, 'قص (Ctrl+X)', 'Cut (Ctrl+X)'),
        icon: 'content_cut',
        onClick: () => setClipboardFrom([item], 'cut'),
      },
    );
    if (folder) {
      items.push(
        {
          label: pick(lang, 'لصق داخل المجلد (Ctrl+V)', 'Paste into folder (Ctrl+V)'),
          icon: 'content_paste',
          disabled: !clipboard,
          onClick: () => pasteInto(item.rel),
        },
        {
          label: pick(lang, 'مجلد جديد بداخله', 'New folder inside'),
          icon: 'create_new_folder',
          dividerBefore: true,
          onClick: () => openNewFolderPrompt(item.rel),
        },
        {
          label: pick(lang, 'إضافة ملفات بداخله', 'Add files inside'),
          icon: 'upload_file',
          onClick: () => openAddFilesPrompt(item.rel),
        },
      );
    }
    items.push(
      {
        label: pick(lang, 'سجل النشاط', 'Activity history'),
        icon: 'history',
        dividerBefore: true,
        onClick: () => openActivityForItem(item),
      },
      {
        label: pick(lang, 'نسخ المسار', 'Copy path'),
        icon: 'link',
        onClick: () => copyPath(item),
      },
      {
        label: pick(lang, 'نقل إلى سلة المحذوفات (Delete)', 'Move to Recycle Bin (Delete)'),
        icon: 'delete',
        danger: true,
        dividerBefore: true,
        onClick: () => softDeleteItems([item]),
      },
    );
    return items;
  }

  function openEmptyContext(event: ReactMouseEvent) {
    event.preventDefault();
    if ((event.target as HTMLElement).closest('[data-explorer-row]')) return;
    setContextMenu({ x: event.clientX, y: event.clientY, items: buildEmptyMenu() });
  }

  function buildEmptyMenu(): ContextMenuItem[] {
    const items: ContextMenuItem[] = [];
    if (collection === 'files') {
      items.push(
        {
          label: pick(lang, 'مجلد جديد', 'New Folder'),
          icon: 'create_new_folder',
          onClick: () => openNewFolderPrompt(activeRel),
        },
        {
          label: pick(lang, 'إضافة ملفات', 'Add Files'),
          icon: 'upload_file',
          onClick: () => openAddFilesPrompt(activeRel),
        },
        {
          label: pick(lang, 'لصق هنا (Ctrl+V)', 'Paste here (Ctrl+V)'),
          icon: 'content_paste',
          disabled: !clipboard,
          onClick: () => pasteInto(activeRel),
        },
      );
    } else {
      items.push({
        label: pick(lang, 'العودة إلى ملفات المشروع', 'Back to project files'),
        icon: 'folder_open',
        onClick: () => selectCollection('files'),
      });
      if (collection === 'recycle_bin') {
        items.push({
          label: pick(lang, 'تفريغ سلة المحذوفات', 'Empty Recycle Bin'),
          icon: 'delete_sweep',
          danger: true,
          disabled: collectionItems.length === 0,
          onClick: () => confirmEmptyRecycleBin(),
        });
      }
    }
    items.push(
      {
        label: pick(lang, 'تحديد الكل', 'Select All'),
        icon: 'select_all',
        dividerBefore: true,
        disabled: activeItems.length === 0,
        onClick: () => {
          const next: Record<string, ExplorerItem> = {};
          for (const it of activeItems) next[itemKey(it)] = it;
          setChecked(next);
        },
      },
      {
        label: pick(lang, 'تحديث', 'Refresh'),
        icon: 'refresh',
        onClick: () => void refreshAll(),
      },
      {
        label: pick(lang, 'فهرسة الآن', 'Scan now'),
        icon: 'radar',
        dividerBefore: true,
        disabled: scanning,
        onClick: () => scanNow(),
      },
      {
        label: pick(lang, 'خريطة المشروع', 'Project Map'),
        icon: 'map',
        dividerBefore: true,
        onClick: () => openProjectMap(),
      },
      {
        label: pick(lang, 'شجرة الملفات المرتبطة', 'Related Files Tree'),
        icon: 'account_tree',
        onClick: () => setRelations({ initialPath: null }),
      },
      {
        label: pick(lang, 'إدارة الوسوم', 'Tags Manager'),
        icon: 'sell',
        onClick: () => setTagsManagerOpen(true),
      },
      {
        label: pick(lang, 'مصفوفة التخصصات', 'Specialties Matrix'),
        icon: 'workspace_premium',
        onClick: () => setMatrixOpen(true),
      },
    );
    return items;
  }

  function openColumnContext(event: ReactMouseEvent, col: MillerColumnSpec) {
    event.preventDefault();
    event.stopPropagation();
    setContextMenu({ x: event.clientX, y: event.clientY, items: buildColumnMenu(col) });
  }

  function buildColumnMenu(col: MillerColumnSpec): ContextMenuItem[] {
    return [
      {
        label: pick(lang, 'مجلد جديد هنا', 'New folder here'),
        icon: 'create_new_folder',
        onClick: () => openNewFolderPrompt(col.rel),
      },
      {
        label: pick(lang, 'إضافة ملفات هنا', 'Add files here'),
        icon: 'upload_file',
        onClick: () => openAddFilesPrompt(col.rel),
      },
      {
        label: pick(lang, 'لصق داخل هذا المجلد', 'Paste into this folder'),
        icon: 'content_paste',
        disabled: !clipboard,
        onClick: () => pasteInto(col.rel),
      },
      {
        label: pick(lang, 'فتح المجلد في مستكشف النظام', 'Open folder in system file manager'),
        icon: 'open_in_new',
        dividerBefore: true,
        onClick: () => {
          const root = overview?.root ?? '';
          if (!root) {
            pushToast('warning', pick(lang, 'جذر المشروع غير معروف بعد.', 'Project root is not known yet.'));
            return;
          }
          openFolderExternal(relToAbs(root, col.rel), col.title);
        },
      },
      {
        label: pick(lang, 'فتح في العرض الكلاسيكي', 'Open in Classic table'),
        icon: 'table_rows',
        dividerBefore: true,
        onClick: () => {
          setViewMode('list');
          setSidebarOpen(true);
          setContextMenu(null);
          goToChain(relToChain(col.rel), true);
          setViewMode('list');
        },
      },
      {
        label: pick(lang, 'تحديث هذا المجلد', 'Refresh this column'),
        icon: 'refresh',
        dividerBefore: true,
        onClick: () => {
          loadedColsRef.current.add(col.rel);
          void loadColumn(col.rel);
          void refreshOverview();
        },
      },
    ];
  }

  // -------------------------------------------------------------------------
  // Keyboard-first navigation (capture phase so Ctrl+B beats the launcher)
  // -------------------------------------------------------------------------
  keyHandlerRef.current = (e: KeyboardEvent) => {
    const app = useAppStore.getState();
    if (app.modal || app.settingsOpen || app.bookmarksManagerOpen || app.launcherOpen) return;
    const scopeTarget = e.target as HTMLElement | null;
    if (scopeTarget && scopeTarget.closest('[data-keyscope]')) return;
    const key = e.key;
    const code = e.code;
    const ctrl = e.ctrlKey || e.metaKey;
    const alt = e.altKey;
    const shift = e.shiftKey;

    // Escape closes the top-most local dialog first.
    if (key === 'Escape') {
      let closed = false;
      if (archiveBrowser) {
        setArchiveBrowser(null);
        closed = true;
      } else if (confirm) {
        if (!confirmBusy) setConfirm(null);
        closed = true;
      } else if (prompt) {
        if (!prompt.busy) setPrompt(null);
        closed = true;
      } else if (tagModal) {
        if (!tagBusy) setTagModal(null);
        closed = true;
      } else if (tagsManagerOpen) {
        if (!tagsManagerBusy) setTagsManagerOpen(false);
        closed = true;
      } else if (matrixOpen) {
        setMatrixOpen(false);
        closed = true;
      } else if (pickerOpen) {
        setPickerOpen(false);
        closed = true;
      } else if (activityModal) {
        if (!activityBusy) setActivityModal(null);
        closed = true;
      } else if (relations) {
        setRelations(null);
        closed = true;
      }
      if (closed) {
        e.preventDefault();
        e.stopPropagation();
        return;
      }
    }

    const localDialogOpen =
      Boolean(archiveBrowser) ||
      Boolean(confirm) ||
      Boolean(prompt) ||
      Boolean(tagModal) ||
      tagsManagerOpen ||
      matrixOpen ||
      pickerOpen ||
      Boolean(activityModal) ||
      Boolean(relations);
    if (localDialogOpen) return;
    if (contextMenu) return; // ContextMenu owns its own keyboard dismissal
    if (confirmBusy || tagBusy || tagsManagerBusy || activityBusy) return;

    const target = e.target as HTMLElement | null;
    const tag = target?.tagName ?? '';
    const editable =
      tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || Boolean(target?.isContentEditable);
    if (editable) {
      if (key === 'Escape' && target) {
        e.preventDefault();
        e.stopPropagation();
        target.blur();
      }
      return;
    }
    // Explorer rows that are real buttons still use Space/Enter as explorer
    // shortcuts (preview / activate); every other button keeps native behaviour.
    const onRowControl = Boolean(target && target.hasAttribute('data-explorer-row'));
    const nativeActivation =
      !onRowControl && Boolean(target?.closest('button, a, [role="button"]'));

    // Ctrl+B — toggle the // WORKSPACE sidebar (switches to Classic table if needed).
    if (ctrl && !alt && !shift && code === 'KeyB') {
      e.preventDefault();
      e.stopPropagation();
      if (viewMode !== 'list') {
        setViewMode('list');
        setSidebarOpen(true);
        setContextMenu(null);
      } else {
        setSidebarOpen((v) => !v);
      }
      return;
    }

    // Ctrl+K / Ctrl+Space deliberately bubble to the App launcher.
    if (ctrl && !alt && !shift && (code === 'KeyK' || code === 'Space')) return;

    // Ctrl+F — focus the live folder filter.
    if (ctrl && !alt && !shift && code === 'KeyF') {
      e.preventDefault();
      filterRef.current?.focus();
      filterRef.current?.select();
      return;
    }

    const targets = checkedList.length > 0 ? checkedList : selected ? [selected] : [];

    // Ctrl+A — select every visible item.
    if (ctrl && !alt && !shift && code === 'KeyA' && visibleItems.length > 0) {
      e.preventDefault();
      const next: Record<string, ExplorerItem> = {};
      for (const it of visibleItems) next[itemKey(it)] = it;
      setChecked(next);
      return;
    }
    // Ctrl+C / Ctrl+X — copy / cut the selection.
    if (ctrl && !alt && !shift && (code === 'KeyC' || code === 'KeyX') && targets.some(isRegularItem)) {
      e.preventDefault();
      setClipboardFrom(targets, code === 'KeyC' ? 'copy' : 'cut');
      return;
    }
    // Ctrl+V — paste into the active folder.
    if (ctrl && !alt && !shift && code === 'KeyV' && clipboard) {
      e.preventDefault();
      pasteInto(activeRel);
      return;
    }
    // Ctrl+P — quick print the selected file.
    if (ctrl && !alt && !shift && code === 'KeyP') {
      const printable = targets.find((it) => it.kind === 'file' && !isFolderItem(it));
      if (printable) {
        e.preventDefault();
        quickPrint(printable);
      }
      return;
    }

    // Alt+ArrowLeft — history back.
    if (alt && code === 'ArrowLeft') {
      e.preventDefault();
      goBack();
      return;
    }
    if (ctrl || alt) return;

    switch (key) {
      case 'ArrowDown':
      case 'ArrowUp': {
        if (visibleItems.length === 0) return;
        e.preventDefault();
        const currentKey = selected ? itemKey(selected) : null;
        let idx = currentKey ? visibleItems.findIndex((it) => itemKey(it) === currentKey) : -1;
        if (key === 'ArrowDown') idx = idx < 0 ? 0 : Math.min(visibleItems.length - 1, idx + 1);
        else idx = idx <= 0 ? 0 : idx - 1;
        setSelected(visibleItems[idx]);
        return;
      }
      case 'Home':
      case 'End': {
        if (visibleItems.length === 0) return;
        e.preventDefault();
        setSelected(key === 'Home' ? visibleItems[0] : visibleItems[visibleItems.length - 1]);
        return;
      }
      case 'ArrowRight': {
        if (selected && isRegularItem(selected) && isFolderItem(selected)) {
          e.preventDefault();
          openFolder(selected.rel);
        }
        return;
      }
      case 'ArrowLeft': {
        if (isMiller && (chain.length > 1 || navHistory.length > 0)) {
          e.preventDefault();
          goBack();
        } else if (!selected && (chain.length > 1 || collection !== 'files')) {
          e.preventDefault();
          goBack();
        }
        return;
      }
      case 'Backspace': {
        e.preventDefault();
        goBack();
        return;
      }
      case 'Enter': {
        if (nativeActivation) return;
        if (selected) {
          e.preventDefault();
          activateItem(selected);
        }
        return;
      }
      case ' ': {
        if (nativeActivation) return;
        e.preventDefault();
        togglePreview();
        return;
      }
      case 'Escape': {
        if (!docked && previewOpen && previewWindowState !== 'minimized') {
          e.preventDefault();
          e.stopPropagation();
          setPreviewOpen(false);
          setPreviewWindowState('normal');
          return;
        }
        if (selected) {
          e.preventDefault();
          setSelected(null);
          return;
        }
        if (filtersActive) {
          e.preventDefault();
          clearFilters();
          return;
        }
        if (collection !== 'files' || chain.length > 1 || navHistory.length > 0) {
          e.preventDefault();
          goBack();
        }
        return;
      }
      case 'F2': {
        if (selected && isRegularItem(selected)) {
          e.preventDefault();
          openRenamePrompt(selected);
        }
        return;
      }
      case 'Delete': {
        if (targets.length > 0) {
          e.preventDefault();
          runDeleteSelection();
        }
        return;
      }
      default:
        return;
    }
  };

  // Register the capture-phase listener once; the ref always holds the latest closure.
  useEffect(() => {
    const listener = (e: KeyboardEvent) => keyHandlerRef.current(e);
    window.addEventListener('keydown', listener, true);
    return () => window.removeEventListener('keydown', listener, true);
  }, []);

  // Keep the keyboard-selected row visible across non-Miller virtualized views.
  // In Miller Columns, each column handles vertical scrollToIndex independently
  // so horizontal scroll never jumps back to an ancestor folder.
  useEffect(() => {
    if (!selectedKey || isMiller) return;
    const t = window.setTimeout(() => {
      const root = mainAreaRef.current;
      if (!root) return;
      const escaped =
        typeof CSS !== 'undefined' && typeof CSS.escape === 'function'
          ? CSS.escape(selectedKey)
          : selectedKey.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
      const el = root.querySelector<HTMLElement>(`[data-explorer-row="${escaped}"]`);
      el?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }, 30);
    return () => window.clearTimeout(t);
  }, [selectedKey, isMiller]);

  // -------------------------------------------------------------------------
  // Render helpers
  // -------------------------------------------------------------------------
  function chooseView(mode: ViewMode) {
    setContextMenu(null);
    setViewMode(mode);
    if (mode === 'columns' && (collection !== 'files' || scope !== 'folder')) {
      setCollection('files');
      setScope('folder');
      setSelected(null);
      setChecked({});
      setPreviewOpen(false);
    }
  }

  function openProjectActivity() {
    const show = (rows: ExplorerItem[]) => {
      setActivityModal({
        title: pick(lang, 'سجل النشاط الكامل', 'Full Activity History'),
        subtitle: project,
        rows: rows.map(itToActivityRow).filter((r) => r.id > 0),
        scope: 'global',
      });
    };
    if (collection === 'changes') {
      show(collectionItems);
      return;
    }
    void bridge.explorer
      .listItems(project, 'changes', { limit: 2000 })
      .then(show)
      .catch((e) =>
        pushToast(
          'error',
          `${pick(lang, 'تعذّر تحميل سجل النشاط', 'Could not load activity history')}: ${errorText(e)}`,
        ),
      );
  }

  const effectiveView: ViewMode = isMiller ? 'columns' : showIcons ? 'icons' : 'list';
  const segs = relSegments(activeRel);
  const bulkRegular = checkedList.filter(isRegularItem);
  const bulkRecycle = checkedList.filter((it) => it.kind === 'recycle_item');
  const bulkActivity = checkedList.filter((it) => it.kind === 'activity');
  const allBulkFavorite = bulkRegular.length > 0 && bulkRegular.every((it) => it.favorite);
  const canGoBack = navHistory.length > 0 || collection !== 'files' || chain.length > 1;
  const dockedPreviewItem = selected && selected.kind !== 'activity' ? selected : null;
  const floatingPreviewItem = previewItem ?? previewDetails?.item ?? null;

  const previewActions: PreviewActions = {
    onClose: () => {
      if (docked) {
        setSelected(null);
        setPreviewOpen(false);
        setPreviewWindowState('normal');
      } else {
        setPreviewOpen(false);
        setPreviewWindowState('normal');
      }
    },
    onOpenExternal: handleOpenExternal,
    onCopyPath: copyPath,
    onQuickPrint: quickPrint,
    onReveal: revealItem,
    onDwg: handleDwg,
    onOpenHistory: openActivityForItem,
    onJumpRelated: handleJumpRelated,
    onOpenRelations: (item) => setRelations({ initialPath: item.kind === 'file' ? item.path : null }),
    onToggleFavorite: (item) => toggleFavoriteFor([item]),
    onRestore: (item) => {
      if (item.kind === 'recycle_item') restoreItems([item]);
      else
        pushToast(
          'info',
          pick(lang, 'الاستعادة متاحة لعناصر سلة المحذوفات فقط.', 'Restore is only available for Recycle Bin items.'),
        );
    },
  };

  if (loading) {
    return (
      <div className="h-full min-h-0 flex flex-col rounded-md bg-surface-container border border-secondary overflow-hidden items-center justify-center gap-gutter-md p-gutter-lg">
        <span className="w-8 h-8 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
        <span className="font-mono text-mono-sm text-secondary" dir="ltr">
          root@rasd:~/{project}$ strata --miller-columns
        </span>
        <span className="font-label text-label-md text-on-surface-variant">
          {pick(lang, 'جارٍ تجهيز المستكشف وقراءة فهرس المشروع…', 'Preparing the explorer and reading the project index…')}
        </span>
      </div>
    );
  }

  if (fatalError) {
    const desktopOnly = isDesktopOnlyError(fatalError);
    return (
      <div className="h-full min-h-0 flex flex-col rounded-md bg-surface-container border border-secondary overflow-hidden items-center justify-center p-gutter-lg">
        <div className="max-w-xl w-full rounded-md bg-surface-container-low border border-outline p-gutter-lg flex flex-col gap-gutter-md items-center text-center">
          <Icon
            name={desktopOnly ? 'desktop_windows' : 'error'}
            className={`text-[44px] ${desktopOnly ? 'text-secondary' : 'text-error'}`}
          />
          <h2 className="font-headline text-title-lg text-on-surface">
            {desktopOnly
              ? pick(lang, 'المستكشف يتطلب بيئة سطح المكتب في راصد', 'Explorer requires the Rasd desktop runtime')
              : pick(lang, 'تعذّر فتح المستكشف', 'Could not open the explorer')}
          </h2>
          <p className="font-body text-body-md text-on-surface-variant">
            {desktopOnly
              ? pick(
                  lang,
                  'يعمل مستكشف Strata على ملفات المشروع المحلية الحقيقية وقاعدة بيانات SQLite عبر Tauri. المعاينة في المتصفح لا تولّد بيانات وهمية — شغّل تطبيق راصد المكتبي لاستخدام المستكشف.',
                  'Strata Explorer works on real local project files and the SQLite index through Tauri. The browser preview never fabricates data — run the Rasd desktop app to use the explorer.',
                )
              : pick(
                  lang,
                  'راجع التفاصيل أدناه ثم أعد المحاولة. لم يتم تعديل أي ملف.',
                  'Review the details below and try again. No files were modified.',
                )}
          </p>
          <code
            className="w-full text-start font-mono text-mono-sm text-error bg-surface rounded-sm border border-outline px-gutter-sm py-gutter-xs break-words"
            dir="ltr"
          >
            {fatalError}
          </code>
          <div className="flex items-center gap-gutter-sm">
            <button
              type="button"
              className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors"
              onClick={() => setReloadKey((k) => k + 1)}
            >
              <Icon name="refresh" className="text-label-lg" />
              <span>{pick(lang, 'إعادة المحاولة', 'Retry')}</span>
            </button>
            <button
              type="button"
              className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors"
              onClick={() => useAppStore.getState().setModal('worldMap')}
            >
              <Icon name="public" className="text-label-lg text-primary" />
              <span>{pick(lang, 'خريطة عالم المشاريع', 'Projects World Map')}</span>
            </button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <>
      <div className="h-full min-h-0 flex flex-col rounded-md bg-surface-container border border-secondary overflow-hidden animate-surface-enter">
        {/* Tiled Window Titlebar */}
        <div className="px-gutter-lg py-gutter-xs bg-surface-container-low border-b border-outline flex flex-wrap items-center justify-between gap-gutter-sm shrink-0">
          <div className="flex items-center gap-gutter-sm min-w-0" dir="ltr">
            <span className="w-2.5 h-2.5 rounded-full bg-primary shrink-0" aria-hidden="true" />
            <span className="font-mono text-mono-sm text-secondary truncate">root@rasd:~/{project}$</span>
            <span className="font-mono text-mono-sm text-on-surface truncate hidden sm:inline">
              {effectiveView === 'columns'
                ? 'strata --miller-columns'
                : effectiveView === 'icons'
                  ? 'strata --icon-grid'
                  : 'strata --classic-explorer'}
            </span>
          </div>
          <div className="flex items-center gap-gutter-xs flex-wrap">
            <button
              type="button"
              className="inline-flex items-center justify-center w-7 h-7 rounded-sm border border-outline text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors"
              title={
                projectFavorite
                  ? pick(lang, 'إزالة المشروع من المفضلة', 'Remove project from favorites')
                  : pick(lang, 'إضافة المشروع إلى المفضلة', 'Add project to favorites')
              }
              aria-label={pick(lang, 'مفضلة المشروع', 'Project favorite')}
              aria-pressed={projectFavorite}
              onClick={() => void toggleProjectFavorite(project)}
            >
              <Icon
                name="star"
                filled={projectFavorite}
                className={`text-label-lg ${projectFavorite ? 'text-warning' : ''}`}
              />
            </button>
            <button
              type="button"
              className="inline-flex items-center justify-center w-7 h-7 rounded-sm border border-outline text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors"
              title={pick(lang, 'فتح مجلد المشروع في مستكشف النظام', 'Open project folder in system file manager')}
              aria-label={pick(lang, 'فتح مجلد المشروع', 'Open project folder')}
              disabled={!overview?.root}
              onClick={() => {
                if (overview?.root) openFolderExternal(overview.root, project);
              }}
            >
              <Icon name="folder_open" className="text-label-lg text-warning" />
            </button>
            <button
              type="button"
              className="inline-flex items-center justify-center w-7 h-7 rounded-sm border border-outline text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors"
              title={pick(lang, 'تصدير نسخة احتياطية للمشروع', 'Export project backup')}
              aria-label={pick(lang, 'تصدير نسخة احتياطية', 'Export backup')}
              onClick={exportBackup}
            >
              <Icon name="archive" className="text-label-lg" />
            </button>
            <button
              type="button"
              className="inline-flex items-center justify-center w-7 h-7 rounded-sm border border-outline text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors"
              title={pick(lang, 'تحديث المستكشف', 'Refresh explorer')}
              aria-label={pick(lang, 'تحديث', 'Refresh')}
              onClick={() => {
                void refreshAll();
                void useProjectsStore.getState().load();
              }}
            >
              <Icon name="refresh" className={`text-label-lg ${scanning ? 'animate-spin text-secondary' : ''}`} />
            </button>
          </div>
        </div>

        {/* Strata Location Bar, History, View Modes & Filter */}
        <section
          aria-label={pick(lang, 'شريط مسار المشروع وأدوات التصفح', 'Project path & navigation toolbar')}
          className="px-gutter-lg py-gutter-md bg-surface-container-low border-b border-outline flex flex-wrap items-center justify-between gap-gutter-md shrink-0"
        >
          <div className="flex items-center gap-gutter-sm flex-1 min-w-[260px]">
            <div className="flex items-center gap-gutter-xs shrink-0">
              <button
                type="button"
                className={`${BTN_ICON} disabled:opacity-40 disabled:cursor-not-allowed`}
                title={pick(lang, 'السابق (Alt+←)', 'Back (Alt+←)')}
                aria-label={pick(lang, 'السابق', 'Back')}
                disabled={!canGoBack}
                onClick={() => goBack()}
              >
                <Icon name={lang === 'ar' ? 'arrow_forward' : 'arrow_back'} className="text-title-md" />
              </button>
              <button
                type="button"
                className={`${BTN_ICON} disabled:opacity-40 disabled:cursor-not-allowed`}
                title={pick(lang, 'المجلد الأعلى', 'Parent folder')}
                aria-label={pick(lang, 'المجلد الأعلى', 'Parent folder')}
                disabled={collection === 'files' && chain.length <= 1}
                onClick={goUp}
              >
                <Icon name="arrow_upward" className="text-title-md" />
              </button>
            </div>

            {/* Terminal breadcrumb */}
            <div className="flex-1 min-w-0 flex items-center justify-between gap-gutter-sm px-gutter-md py-gutter-xs rounded bg-surface border border-outline">
              <nav
                aria-label={pick(lang, 'مسار المجلد', 'Folder path')}
                className="flex items-center gap-gutter-xs overflow-x-auto min-w-0"
                dir="ltr"
              >
                <Icon name="terminal" className="text-label-lg text-secondary shrink-0" />
                <span className="font-mono text-mono-md text-on-surface-variant shrink-0">root@rasd:~/</span>
                <button
                  type="button"
                  className="font-mono text-mono-md text-on-surface hover:text-primary transition-colors shrink-0"
                  title={overview?.root ?? project}
                  onClick={() => goToChain([''], true)}
                >
                  {project}
                </button>
                {collection !== 'files' ? (
                  <>
                    <span className="font-mono text-mono-md text-on-surface-variant shrink-0">/</span>
                    <span className="inline-flex items-center gap-1 font-mono text-mono-md text-secondary shrink-0">
                      <Icon name={collectionIcon(collection)} className="text-label-lg" />
                      <span dir="auto">{collectionLabel(collection, lang)}</span>
                    </span>
                  </>
                ) : (
                  segs.map((seg, i) => {
                    const rel = segs.slice(0, i + 1).join('/');
                    const last = i === segs.length - 1;
                    return (
                      <span key={rel} className="inline-flex items-center gap-gutter-xs shrink-0">
                        <span className="font-mono text-mono-md text-on-surface-variant">/</span>
                        <button
                          type="button"
                          className={`font-mono text-mono-md hover:text-primary transition-colors ${
                            last ? 'text-secondary' : 'text-on-surface'
                          }`}
                          onClick={() => goToChain(relToChain(rel), true)}
                        >
                          {seg}
                        </button>
                      </span>
                    );
                  })
                )}
              </nav>
              <span
                className="hidden sm:inline-block font-mono text-mono-sm text-secondary bg-surface-container px-gutter-xs py-0.5 rounded-sm border border-outline shrink-0"
                dir="ltr"
              >
                {isMiller
                  ? `${chain.length} ${pick(lang, chain.length === 1 ? 'عمود' : 'أعمدة', chain.length === 1 ? 'col' : 'cols')}`
                  : `${activeItems.length} / ${rawActive.length}`}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-gutter-sm flex-wrap">
            {/* Live pane filter */}
            <div className="relative flex items-center w-48 rounded bg-surface border border-outline px-gutter-sm py-gutter-xs gap-gutter-xs focus-within:border-secondary">
              <Icon name="filter_list" className="text-label-lg text-on-surface-variant shrink-0" />
              <input
                ref={filterRef}
                type="search"
                value={filterText}
                onChange={(e) => setFilterText(e.target.value)}
                placeholder={pick(lang, 'تصفية المجلد...', 'Filter folder...')}
                aria-label={pick(lang, 'تصفية العناصر', 'Filter items')}
                className="w-full bg-transparent border-0 p-0 font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:outline-none"
              />
              {filterText ? (
                <button
                  type="button"
                  aria-label={pick(lang, 'مسح البحث', 'Clear search')}
                  className="text-on-surface-variant hover:text-error shrink-0"
                  onClick={() => {
                    setFilterText('');
                    filterRef.current?.focus();
                  }}
                >
                  <Icon name="close" className="text-[14px]" />
                </button>
              ) : null}
            </div>

            {/* 3-way view switcher */}
            <div
              role="group"
              aria-label={pick(lang, 'نمط العرض', 'View mode')}
              className="inline-flex items-center gap-gutter-xs p-0.5 rounded bg-surface border border-outline"
            >
              {(
                [
                  { id: 'columns' as ViewMode, icon: 'view_column', ar: 'أعمدة', en: 'Columns' },
                  { id: 'icons' as ViewMode, icon: 'grid_view', ar: 'أيقونات', en: 'Icons' },
                  { id: 'list' as ViewMode, icon: 'view_list', ar: 'قائمة', en: 'List' },
                ]
              ).map((v) => {
                const active = effectiveView === v.id;
                return (
                  <button
                    key={v.id}
                    type="button"
                    aria-pressed={active}
                    className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm font-label text-label-sm transition-colors duration-state-change ${
                      active
                        ? 'bg-primary-container text-on-primary-container'
                        : 'bg-transparent text-on-surface-variant hover:text-on-surface'
                    }`}
                    onClick={() => chooseView(v.id)}
                  >
                    <Icon name={v.icon} className="text-label-lg" />
                    <span>{pick(lang, v.ar, v.en)}</span>
                  </button>
                );
              })}
            </div>

            <button type="button" className={BTN_TOOL} onClick={() => openProjectMap()}>
              <Icon name="map" className="text-label-lg text-secondary" />
              <span>{pick(lang, 'خريطة المشروع', 'Project Map')}</span>
            </button>
            <button
              type="button"
              className={`${BTN_TOOL} !border-secondary`}
              onClick={() => setModal('worldMap')}
            >
              <Icon name="public" className="text-label-lg text-primary" />
              <span>{pick(lang, 'خريطة عالم المشاريع', 'Projects World Map')}</span>
            </button>
            <button type="button" className={BTN_TOOL} onClick={() => openNewFolderPrompt(activeRel)}>
              <Icon name="create_new_folder" className="text-label-lg text-primary" />
              <span>{pick(lang, 'مجلد جديد', 'New Folder')}</span>
            </button>
            <button type="button" className={BTN_TOOL} onClick={() => openAddFilesPrompt(activeRel)}>
              <Icon name="upload_file" className="text-label-lg text-secondary" />
              <span>{pick(lang, 'إضافة ملفات', 'Add Files')}</span>
            </button>

            <div className="flex items-center gap-gutter-xs">
              <button
                type="button"
                className={BTN_ICON}
                title={pick(lang, 'إدارة الوسوم', 'Tags Manager')}
                aria-label={pick(lang, 'إدارة الوسوم', 'Tags Manager')}
                onClick={() => setTagsManagerOpen(true)}
              >
                <Icon name="sell" className="text-label-lg text-secondary" />
              </button>
              <button
                type="button"
                className={`${BTN_ICON} !border-secondary !bg-secondary/10`}
                title={pick(lang, 'البحث الفوري (Ctrl+Shift+F)', 'Instant Search (Ctrl+Shift+F)')}
                aria-label={pick(lang, 'البحث الفوري', 'Instant Search')}
                onClick={() => useTabsStore.getState().openSearchTab(project)}
              >
                <Icon name="search" className="text-label-lg text-secondary" />
              </button>
              <button
                type="button"
                className={BTN_ICON}
                title={pick(lang, 'مصفوفة التخصصات', 'Specialties Matrix')}
                aria-label={pick(lang, 'مصفوفة التخصصات', 'Specialties Matrix')}
                onClick={() => setMatrixOpen(true)}
              >
                <Icon name="workspace_premium" className="text-label-lg text-warning" />
              </button>
              <button
                type="button"
                className={BTN_ICON}
                title={pick(lang, 'شجرة الملفات المرتبطة', 'Related Files Tree')}
                aria-label={pick(lang, 'شجرة الملفات المرتبطة', 'Related Files Tree')}
                onClick={() => setRelations({ initialPath: null })}
              >
                <Icon name="account_tree" className="text-label-lg text-secondary" />
              </button>
              <button
                type="button"
                className={BTN_ICON}
                title={pick(lang, 'سجل النشاط الكامل', 'Full Activity History')}
                aria-label={pick(lang, 'سجل النشاط الكامل', 'Full Activity History')}
                onClick={openProjectActivity}
              >
                <Icon name="history" className="text-label-lg text-secondary" />
              </button>
              <button
                type="button"
                className={`${BTN_ICON} ${
                  collection === 'recycle_bin'
                    ? '!bg-error/15 !border-error !text-error'
                    : 'hover:!text-error hover:!border-error'
                }`}
                title={pick(lang, 'سلة المحذوفات', 'Recycle Bin')}
                aria-label={pick(lang, 'سلة المحذوفات', 'Recycle Bin')}
                aria-pressed={collection === 'recycle_bin'}
                onClick={() => selectCollection(collection === 'recycle_bin' ? 'files' : 'recycle_bin')}
              >
                <Icon name="delete" className="text-label-lg" />
              </button>
              {collection === 'recycle_bin' && collectionItems.length > 0 ? (
                <button
                  type="button"
                  className="inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded bg-surface-container border border-error/60 text-error hover:bg-error/10 font-label text-label-md transition-colors whitespace-nowrap"
                  onClick={() => confirmEmptyRecycleBin()}
                >
                  <Icon name="delete_sweep" className="text-label-lg" />
                  <span>{pick(lang, 'تفريغ السلة', 'Empty Bin')}</span>
                </button>
              ) : null}
            </div>
          </div>
        </section>

        {/* Unified filter strip */}
        <ExplorerFilterStrip
          lang={lang}
          showScope={collection === 'files'}
          scope={scope}
          onScopeChange={changeScope}
          counts={counts}
          typeFilter={typeFilter}
          otherExt={otherExt}
          onTypeFilter={(type, ext) => {
            setTypeFilter(type);
            setOtherExt(ext);
          }}
          tagCapsules={tagCapsules}
          activeTags={activeTags}
          onToggleTag={toggleTagFilter}
          onClear={clearFilters}
          filtersActive={filtersActive}
          collectionText={collectionText}
        />

        {/* Content: active view + docked preview */}
        <div className="flex-1 min-h-0 min-w-0 flex bg-surface">
          <div
            ref={mainAreaRef}
            className="flex-1 min-h-0 min-w-0 flex flex-col"
            onMouseDown={(e) => {
              if (e.button === 1 && (e.target as HTMLElement | null)?.closest('[data-explorer-row]')) {
                e.preventDefault();
              }
            }}
            onAuxClick={(e) => {
              if (e.button !== 1) return;
              const rowEl = (e.target as HTMLElement | null)?.closest<HTMLElement>('[data-explorer-row]');
              const rowKey = rowEl?.dataset.explorerRow;
              if (!rowKey) return;
              const pool: ExplorerItem[] = [
                ...activeItems,
                ...Object.values(colItems).flat(),
                ...collectionItems,
                ...projectItems,
              ];
              const found = pool.find((it) => itemKey(it) === rowKey);
              if (found && isFolderItem(found)) {
                e.preventDefault();
                e.stopPropagation();
                useTabsStore.getState().openProjectFolderTab(project, found.rel, found.name);
              }
            }}
          >
            {isMiller ? (
              <MillerColumns
                lang={lang}
                columns={millerColumns}
                colWidth={colWidth}
                selectedKey={selectedKey}
                checkedKeys={checkedKeys}
                onItemClick={handleMillerClick}
                onItemDoubleClick={handleMillerDoubleClick}
                onItemContextMenu={openItemContext}
                onColumnContextMenu={openColumnContext}
                onColumnEmptyClick={handleMillerEmptyClick}
              />
            ) : showIcons ? (
              <IconsGrid
                lang={lang}
                items={activeItems}
                loading={activeLoading}
                selectedKey={selectedKey}
                checked={checked}
                onSelect={handleSelect}
                onActivate={activateItem}
                onContextMenu={openItemContext}
                onToggleCheck={toggleCheck}
                onEmptyContextMenu={openEmptyContext}
                emptyLabel={emptyLabel}
              />
            ) : (
              <ClassicTable
                lang={lang}
                items={activeItems}
                loading={activeLoading}
                selectedKey={selectedKey}
                checked={checked}
                sortCol={sortCol}
                sortDesc={sortDesc}
                onSort={handleSort}
                onSelect={handleSelect}
                onActivate={activateItem}
                onToggleCheck={toggleCheck}
                onToggleCheckAll={toggleCheckAll}
                onContextMenu={openItemContext}
                onEmptyContextMenu={openEmptyContext}
                sidebarOpen={sidebarOpen}
                onToggleSidebar={() => setSidebarOpen((v) => !v)}
                sidebar={
                  <WorkspaceSidebar
                    lang={lang}
                    collection={collection}
                    folders={overview?.folders ?? []}
                    specialties={overview?.specialties ?? []}
                    onSelectCollection={selectCollection}
                    onOpenFolder={(rel) => goToChain(relToChain(rel), true)}
                    onOpenTagsManager={() => setTagsManagerOpen(true)}
                    onOpenMatrix={() => setMatrixOpen(true)}
                    onOpenRelations={() => setRelations({ initialPath: null })}
                    onOpenMap={() => openProjectMap()}
                    onOpenActivity={openProjectActivity}
                    onOpenWorldMap={() => setModal('worldMap')}
                    onOpenSync={() => usePhase6Store.getState().openSync('export', project)}
                    onToggleSidebar={() => setSidebarOpen(false)}
                  />
                }
                emptyLabel={emptyLabel}
              />
            )}

            {/* Bulk action bar */}
            {checkedList.length > 0 ? (
              <div className="px-gutter-lg py-gutter-xs bg-surface-container border-t border-secondary flex flex-wrap items-center justify-between gap-gutter-sm shrink-0">
                <span className="font-mono text-mono-sm text-secondary" dir="ltr">
                  {checkedList.length} selected
                </span>
                <div className="flex flex-wrap items-center gap-gutter-xs">
                  {bulkRegular.length > 0 ? (
                    <>
                      <button type="button" className={BTN_BULK} onClick={() => openTagModalFor(bulkRegular)}>
                        <Icon name="sell" className="text-label-lg text-secondary" />
                        <span>{pick(lang, 'وسوم…', 'Tags…')}</span>
                      </button>
                      <button
                        type="button"
                        className={BTN_BULK}
                        onClick={() => toggleFavoriteFor(bulkRegular, !allBulkFavorite)}
                      >
                        <Icon
                          name="star"
                          filled={allBulkFavorite}
                          className={`text-label-lg ${allBulkFavorite ? 'text-warning' : 'text-on-surface-variant'}`}
                        />
                        <span>
                          {allBulkFavorite
                            ? pick(lang, 'إزالة من المفضلة', 'Unfavorite')
                            : pick(lang, 'إضافة للمفضلة', 'Favorite')}
                        </span>
                      </button>
                      <button type="button" className={BTN_BULK} onClick={() => setClipboardFrom(bulkRegular, 'copy')}>
                        <Icon name="content_copy" className="text-label-lg text-on-surface-variant" />
                        <span>{pick(lang, 'نسخ', 'Copy')}</span>
                      </button>
                      <button type="button" className={BTN_BULK} onClick={() => setClipboardFrom(bulkRegular, 'cut')}>
                        <Icon name="content_cut" className="text-label-lg text-on-surface-variant" />
                        <span>{pick(lang, 'قص', 'Cut')}</span>
                      </button>
                      <button
                        type="button"
                        className={`${BTN_BULK} !text-error !border-error/60 hover:!bg-error/10`}
                        onClick={() => softDeleteItems(bulkRegular)}
                      >
                        <Icon name="delete" className="text-label-lg" />
                        <span>{pick(lang, 'نقل إلى سلة المحذوفات', 'Move to Recycle Bin')}</span>
                      </button>
                    </>
                  ) : null}
                  {bulkRecycle.length > 0 ? (
                    <>
                      <button type="button" className={BTN_BULK} onClick={() => restoreItems(bulkRecycle)}>
                        <Icon name="restore" className="text-label-lg text-secondary" />
                        <span>{pick(lang, 'استعادة', 'Restore')}</span>
                      </button>
                      <button
                        type="button"
                        className={`${BTN_BULK} !text-error !border-error/60 hover:!bg-error/10`}
                        onClick={() => permanentDeleteItems(bulkRecycle)}
                      >
                        <Icon name="delete_forever" className="text-label-lg" />
                        <span>{pick(lang, 'حذف نهائي', 'Delete Permanently')}</span>
                      </button>
                    </>
                  ) : null}
                  {bulkActivity.length > 0 ? (
                    <button
                      type="button"
                      className={`${BTN_BULK} !text-error !border-error/60 hover:!bg-error/10`}
                      onClick={() => deleteActivityItems(bulkActivity)}
                    >
                      <Icon name="delete_sweep" className="text-label-lg" />
                      <span>{pick(lang, 'حذف السجلات', 'Delete Rows')}</span>
                    </button>
                  ) : null}
                  <button type="button" className={BTN_BULK} onClick={() => setChecked({})}>
                    <Icon name="close" className="text-label-lg text-on-surface-variant" />
                    <span>{pick(lang, 'إلغاء التحديد', 'Clear Selection')}</span>
                  </button>
                </div>
              </div>
            ) : null}
          </div>

          {docked ? (
            <PreviewPanel
              mode="docked"
              lang={lang}
              details={previewDetails}
              loading={previewLoading}
              error={previewError}
              item={dockedPreviewItem}
              actions={previewActions}
              printing={false}
              onArchiveOpen={(item) => setArchiveBrowser({ path: item.path, name: item.name })}
            />
          ) : null}
        </div>

        {/* Keyboard-first status footer */}
        <footer className="px-gutter-lg py-gutter-xs bg-surface-container-low border-t border-outline flex flex-wrap items-center justify-between gap-gutter-md shrink-0">
          <div className="flex items-center gap-gutter-md min-w-0">
            <span className="font-mono text-mono-sm text-on-surface tnum truncate" dir="ltr" title={selectionSummary}>
              {selectionSummary}
            </span>
            <span className="w-1 h-1 rounded-full bg-outline-variant shrink-0" aria-hidden="true" />
            <span className="font-mono text-mono-sm text-primary shrink-0" dir="ltr">
              Indexed: {formatInt(overview?.indexedFiles ?? 0)} files
            </span>
            {scanning ? (
              <span className="font-mono text-mono-sm text-secondary animate-pulse shrink-0" dir="ltr">
                Scanning… {formatInt(scanProgress)}
              </span>
            ) : null}
            {clipboard ? (
              <span className="font-mono text-mono-sm text-warning shrink-0" dir="ltr">
                {clipboard.mode === 'cut' ? 'Cut' : 'Copy'}: {clipboard.paths.length}
              </span>
            ) : null}
          </div>
          <div className="flex items-center gap-gutter-md flex-wrap" dir="ltr">
            <button
              type="button"
              className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-secondary hover:bg-surface-container-high hover:border-secondary font-mono text-mono-sm transition-colors"
              onClick={togglePreview}
            >
              Space Preview
            </button>
            <button
              type="button"
              className="font-mono text-mono-sm text-on-surface-variant hover:text-secondary transition-colors"
              title={pick(lang, 'فتح مشغّل الأوامر', 'Open command launcher')}
              onClick={() => toggleLauncher()}
            >
              Ctrl+K Search
            </button>
            <button
              type="button"
              className="font-mono text-mono-sm text-on-surface-variant hover:text-secondary transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
              disabled={!selected || !isRegularItem(selected)}
              onClick={() => {
                if (selected && isRegularItem(selected)) openRenamePrompt(selected);
              }}
            >
              F2 Rename
            </button>
            <button
              type="button"
              className="font-mono text-mono-sm text-on-surface-variant hover:text-secondary transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
              disabled={!canGoBack}
              onClick={() => goBack()}
            >
              Alt+← Back
            </button>
          </div>
        </footer>
      </div>

      {/* Floating preview (Space) — docked renders inside the content row */}
      {!docked && previewOpen ? (
        <PreviewPanel
          mode="floating"
          lang={lang}
          details={previewDetails}
          loading={previewLoading}
          error={previewError}
          item={floatingPreviewItem}
          actions={previewActions}
          printing={false}
          onArchiveOpen={(item) => setArchiveBrowser({ path: item.path, name: item.name })}
          windowState={previewWindowState}
          onWindowStateChange={setPreviewWindowState}
        />
      ) : null}

      {/* Local dialogs */}
      {prompt ? (
        <PromptModal
          lang={lang}
          title={
            prompt.kind === 'newFolder'
              ? pick(lang, 'مجلد جديد', 'New Folder')
              : prompt.kind === 'rename'
                ? pick(lang, 'إعادة التسمية', 'Rename')
                : pick(lang, 'إضافة ملفات من خارج المشروع', 'Add Files from Outside the Project')
          }
          subtitle={
            prompt.kind === 'rename' && prompt.targetItem
              ? prompt.targetItem.rel || prompt.targetItem.name
              : `/${prompt.targetRel ?? ''}`
          }
          icon={
            prompt.kind === 'newFolder'
              ? 'create_new_folder'
              : prompt.kind === 'rename'
                ? 'drive_file_rename_outline'
                : 'upload_file'
          }
          label={
            prompt.kind === 'newFolder'
              ? pick(lang, 'اسم المجلد الجديد', 'New folder name')
              : prompt.kind === 'rename'
                ? pick(lang, 'الاسم الجديد', 'New name')
                : pick(lang, 'مسارات الملفات أو المجلدات (مسار في كل سطر)', 'Source file or folder paths (one per line)')
          }
          hint={
            prompt.kind === 'addFiles'
              ? pick(
                  lang,
                  'تُنسخ الملفات إلى داخل مجلد المشروع الحالي فقط، وتُسجَّل العملية في سجل التغييرات.',
                  'Files are copied into the current project folder only, and the operation is recorded in the change log.',
                )
              : prompt.kind === 'newFolder'
                ? `${pick(lang, 'سيُنشأ المجلد داخل:', 'The folder will be created inside:')} /${prompt.targetRel ?? ''}`
                : pick(
                    lang,
                    'تُحدَّث جميع المسارات في قاعدة البيانات والفهارس والعلاقات تلقائيًا.',
                    'Every path across the database, indexes and relations is migrated automatically.',
                  )
          }
          placeholder={
            prompt.kind === 'newFolder'
              ? pick(lang, 'مثال: مخططات معمارية', 'e.g. Architectural Drawings')
              : prompt.kind === 'rename'
                ? prompt.targetItem?.name ?? ''
                : 'D:\\Drawings\\plan.dwg'
          }
          initialValue={prompt.kind === 'rename' ? prompt.targetItem?.name ?? '' : ''}
          confirmLabel={
            prompt.kind === 'newFolder'
              ? pick(lang, 'إنشاء المجلد', 'Create Folder')
              : prompt.kind === 'rename'
                ? pick(lang, 'إعادة التسمية', 'Rename')
                : pick(lang, 'إضافة الملفات', 'Add Files')
          }
          multiline={prompt.kind === 'addFiles'}
          dir={prompt.kind === 'addFiles' ? 'ltr' : 'auto'}
          busy={prompt.busy}
          error={prompt.error}
          onCancel={() => {
            if (!prompt.busy) setPrompt(null);
          }}
          onSubmit={submitPrompt}
        />
      ) : null}

      {confirm ? (
        <ConfirmModal
          lang={lang}
          title={confirm.title}
          message={confirm.message}
          confirmLabel={confirm.confirmLabel}
          icon={confirm.icon}
          danger={confirm.danger}
          busy={confirmBusy}
          onCancel={() => {
            if (!confirmBusy) setConfirm(null);
          }}
          onConfirm={() => {
            if (confirmBusy) return;
            const run = confirm.run;
            setConfirmBusy(true);
            void Promise.resolve()
              .then(run)
              .catch((e) => pushToast('error', errorText(e)))
              .finally(() => {
                setConfirmBusy(false);
                setConfirm(null);
              });
          }}
        />
      ) : null}

      {tagModal ? (
        <MultiTagModal
          lang={lang}
          subtitle={tagModal.subtitle}
          initialTags={tagModal.initialTags}
          catalog={overview?.tags ?? []}
          busy={tagBusy}
          onCancel={() => {
            if (!tagBusy) setTagModal(null);
          }}
          onSave={saveTags}
        />
      ) : null}

      {tagsManagerOpen ? (
        <TagsManagerModal
          lang={lang}
          catalog={overview?.tags ?? []}
          busy={tagsManagerBusy}
          onCancel={() => {
            if (!tagsManagerBusy) setTagsManagerOpen(false);
          }}
          onSave={saveCatalog}
          onPickFiles={() => {
            if (tagsManagerBusy) return;
            setTagsManagerOpen(false);
            setPickerOpen(true);
          }}
        />
      ) : null}

      {pickerOpen ? (
        <ScopedFilePickerModal
          lang={lang}
          project={project}
          folders={overview?.folders ?? []}
          onCancel={() => setPickerOpen(false)}
          onNext={(paths) => {
            setPickerOpen(false);
            if (paths.length === 0) return;
            const openFor = (pool: ExplorerItem[]) => {
              const targets = paths
                .map((p) => pool.find((it) => it.path.toLowerCase() === p.toLowerCase()))
                .filter((it): it is ExplorerItem => Boolean(it));
              const first = targets[0]?.tags ?? [];
              const common = first.filter((t) => targets.every((it) => it.tags.some((x) => tagEq(x, t))));
              setTagModal({
                paths,
                initialTags: common,
                subtitle: pick(lang, `${paths.length} ملف محدد من المشروع`, `${paths.length} project file(s) selected`),
              });
            };
            if (projectItems.length > 0) {
              openFor(projectItems);
              return;
            }
            void bridge.explorer
              .listItems(project, 'files', { scope: 'project', limit: 20000 })
              .then((rows) => openFor(rows))
              .catch(() => openFor([]));
          }}
        />
      ) : null}

      {matrixOpen ? (
        <FolderSpecialtiesMatrixModal
          lang={lang}
          project={project}
          folderEntries={overview?.folders ?? []}
          onClose={() => setMatrixOpen(false)}
          onChanged={() => void refreshAll()}
        />
      ) : null}

      {relations ? (
        <RelationsPanel
          lang={lang}
          project={project}
          initialPath={relations.initialPath}
          onClose={() => setRelations(null)}
          onJumpRelated={handleJumpRelated}
        />
      ) : null}

      {activityModal ? (
        <ActivityHistoryModal
          lang={lang}
          title={activityModal.title}
          subtitle={activityModal.subtitle}
          rows={activityModal.rows}
          busy={activityBusy}
          clearLabel={
            activityModal.scope === 'global'
              ? undefined
              : pick(lang, 'حذف كل سجلات العنصر', 'Clear item history')
          }
          clearConfirmText={
            activityModal.scope === 'global'
              ? undefined
              : pick(lang, 'تأكيد حذف كل سجلات هذا العنصر؟', 'Delete all rows for this item?')
          }
          onDeleteRow={handleDeleteActivityRow}
          onClearAll={handleClearActivityModal}
          onClose={() => {
            if (!activityBusy) setActivityModal(null);
          }}
        />
      ) : null}

      {archiveBrowser ? (
        <ArchiveBrowserModal
          project={project}
          archivePath={archiveBrowser.path}
          archiveName={archiveBrowser.name}
          onClose={() => setArchiveBrowser(null)}
          onOpenExtracted={handleExtractedFile}
        />
      ) : null}

      {contextMenu ? (
        <ContextMenu
          x={contextMenu.x}
          y={contextMenu.y}
          items={contextMenu.items}
          onClose={() => setContextMenu(null)}
        />
      ) : null}
    </>
  );
}
