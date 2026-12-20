// Phase 4 — Instant Search tab (Stitch Omarchy tiled theme).
// Live 100ms-debounced search over the SQLite FTS index via `bridge.search.*`:
// 5 modes (all / name / path / ext / tag), unified file-type pills (+ "أخرى ▾"),
// saved searches & last-20 history, persisted per-project search state, a
// virtualized results table and the real Preview Panel docked on the side.
// Esc cascade: archive browser (own handler) → selection → close tab.

import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import { extOf } from '../../lib/media';
import type {
  ExplorerItem,
  PreviewDetails,
  SavedSearch,
  SearchHistoryItem,
  SearchMode,
  SearchResponse,
  SearchResult,
} from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { usePhase6Store } from '../../stores/phase6Store';
import { useProjectsStore } from '../../stores/projectsStore';
import { useTabsStore } from '../../stores/tabsStore';
import { ArchiveBrowserModal, type ExtractedFileInfo } from '../archive/ArchiveBrowserModal';
import { cleanExt, errorText } from '../explorer/model';
import { PreviewPanel, type PreviewActions } from '../explorer/PreviewPanel';
import { isArchiveName, isCadName } from '../preview/PreviewContent';
import { ResultsTable } from './ResultsTable';
import { SearchControls } from './SearchControls';
import { categoryOfExt, isFileTypePill, normalizeSearchMode, type FileTypePill } from './searchMeta';

export interface SearchPageProps {
  project: string;
}

export function SearchPage({ project }: SearchPageProps) {
  const lang = useAppStore((s) => s.lang);
  const pushToast = useAppStore((s) => s.pushToast);

  const rootRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const [query, setQuery] = useState('');
  const [mode, setMode] = useState<SearchMode>('all');
  const [fileType, setFileType] = useState<FileTypePill>('all');
  const [otherExt, setOtherExt] = useState<string | null>(null);
  const [otherOpen, setOtherOpen] = useState(false);

  const [res, setRes] = useState<SearchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [searched, setSearched] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  const [saved, setSaved] = useState<SavedSearch[]>([]);
  const [historyItems, setHistoryItems] = useState<SearchHistoryItem[]>([]);
  const [savedOpen, setSavedOpen] = useState(false);
  const [histOpen, setHistOpen] = useState(false);

  const [selected, setSelected] = useState<SearchResult | null>(null);
  const [previewDetails, setPreviewDetails] = useState<PreviewDetails | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewTick, setPreviewTick] = useState(0);

  const [archiveTarget, setArchiveTarget] = useState<{ path: string; name: string } | null>(null);

  const seqRef = useRef(0);
  const stateLoadedRef = useRef(false);
  const userTouchedRef = useRef(false);
  const debounceRef = useRef<number | undefined>(undefined);
  const histTimerRef = useRef<number | undefined>(undefined);
  const lastRecordedRef = useRef('');

  // ---- Restore persisted state + saved/history -----------------------------
  useEffect(() => {
    let alive = true;
    stateLoadedRef.current = false;
    userTouchedRef.current = false;
    lastRecordedRef.current = '';
    setSelected(null);
    setPreviewDetails(null);
    setPreviewError(null);
    setArchiveTarget(null);
    setSavedOpen(false);
    setHistOpen(false);
    setOtherOpen(false);
    setRes(null);
    setError(null);
    setSearched(false);
    void Promise.all([
      bridge.search.getState(project),
      bridge.search.listSaved(project),
      bridge.search.history(project, 20),
    ])
      .then(([st, sv, hi]) => {
        if (!alive) return;
        if (!userTouchedRef.current) {
          setQuery(st.query ?? '');
          setMode(normalizeSearchMode(st.mode));
          if (isFileTypePill(st.fileType)) {
            setFileType(st.fileType);
            setOtherExt(null);
          }
        }
        setSaved(sv ?? []);
        setHistoryItems((hi ?? []).slice(0, 20));
        stateLoadedRef.current = true;
      })
      .catch((e) => {
        if (!alive) return;
        stateLoadedRef.current = true;
        if (!userTouchedRef.current) {
          pushToast(
            'warning',
            `${pick(lang, 'تعذّر استرجاع حالة البحث', 'Could not restore search state')}: ${errorText(e)}`,
          );
        }
      });
    const t = window.setTimeout(() => {
      inputRef.current?.focus();
      inputRef.current?.select();
    }, 50);
    return () => {
      alive = false;
      window.clearTimeout(t);
      if (debounceRef.current !== undefined) window.clearTimeout(debounceRef.current);
      if (histTimerRef.current !== undefined) window.clearTimeout(histTimerRef.current);
      seqRef.current += 1;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project]);

  // ---- 100ms debounced live search -----------------------------------------
  useEffect(() => {
    if (debounceRef.current !== undefined) window.clearTimeout(debounceRef.current);
    debounceRef.current = window.setTimeout(() => {
      void runSearch(false);
    }, 100);
    return () => {
      if (debounceRef.current !== undefined) window.clearTimeout(debounceRef.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, mode, fileType, otherExt, tick, project]);

  // ---- Persist search state (debounced) ------------------------------------
  useEffect(() => {
    if (!stateLoadedRef.current) return;
    const t = window.setTimeout(() => {
      void bridge.search.saveState(project, query, mode, fileType).catch(() => undefined);
    }, 400);
    return () => window.clearTimeout(t);
  }, [project, query, mode, fileType]);

  // ---- Preview loader for the selected result ------------------------------
  const selectedPath = selected?.path ?? null;
  useEffect(() => {
    if (!selectedPath) {
      setPreviewDetails(null);
      setPreviewError(null);
      setPreviewLoading(false);
      return;
    }
    let alive = true;
    setPreviewLoading(true);
    setPreviewError(null);
    setPreviewDetails((prev) =>
      prev && prev.item.path.toLowerCase() === selectedPath.toLowerCase() ? prev : null,
    );
    bridge.explorer
      .preview(project, selectedPath)
      .then((d) => {
        if (alive) setPreviewDetails(d);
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
  }, [project, selectedPath, previewTick]);

  // ---- Search execution -----------------------------------------------------
  function scheduleHistory(immediate: boolean, q: string, m: SearchMode) {
    if (histTimerRef.current !== undefined) window.clearTimeout(histTimerRef.current);
    if (!q) return;
    const key = `${m}:${q}`;
    const record = () => {
      if (lastRecordedRef.current === key) return;
      lastRecordedRef.current = key;
      bridge.search
        .recordHistory(project, q, m)
        .then((hi) => setHistoryItems((hi ?? []).slice(0, 20)))
        .catch(() => undefined);
    };
    if (immediate) record();
    else histTimerRef.current = window.setTimeout(record, 900);
  }

  async function runSearch(recordNow: boolean) {
    const seq = (seqRef.current += 1);
    const q = query.trim();
    const m = mode;
    const ft = fileType;
    const ext = otherExt;
    setLoading(true);
    setError(null);
    try {
      const r = await bridge.search.run(project, query, m, ft);
      if (seq !== seqRef.current) return;
      let results = r.results ?? [];
      if (ft === 'other' && ext) {
        results = results.filter((x) => cleanExt(x.ext) === ext);
      }
      setRes({ ...r, results, total: results.length });
      setSearched(true);
      setLoading(false);
      setSelected((prev) => {
        if (!prev) return null;
        return results.find((x) => x.path === prev.path) ?? null;
      });
      scheduleHistory(recordNow, q, m);
    } catch (e) {
      if (seq !== seqRef.current) return;
      setError(errorText(e));
      setRes(null);
      setSearched(true);
      setLoading(false);
    }
  }

  // ---- Actions --------------------------------------------------------------
  function selectResult(r: SearchResult) {
    setSelected(r);
    rootRef.current?.focus({ preventScroll: true });
  }

  async function openPathInApp(path: string, name: string) {
    try {
      await bridge.explorer.openFile(project, path);
      setPreviewTick((t) => t + 1);
      pushToast('info', pick(lang, `فُتح «${name}» في التطبيق الافتراضي`, `"${name}" opened in the default app`));
    } catch (e) {
      pushToast(
        'error',
        `${pick(lang, 'تعذّر فتح الملف', 'Could not open the file')} «${name}»: ${errorText(e)}`,
      );
    }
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

  function openResult(r: SearchResult) {
    if (isArchiveName(r.name)) {
      setArchiveTarget({ path: r.path, name: r.name });
      return;
    }
    if (isCadName(r.name)) {
      openCadViewer(r.path, r.name);
      return;
    }
    void openPathInApp(r.path, r.name);
  }

  function handleCad(path: string, name: string) {
    openCadViewer(path, name);
  }

  function handleExtracted(f: ExtractedFileInfo) {
    setArchiveTarget(null);
    if (isCadName(f.fullPath) || isCadName(f.name)) {
      openCadViewer(f.fullPath, f.name);
      return;
    }
    void bridge.platform
      .openExternal(f.fullPath)
      .then(() =>
        pushToast(
          'info',
          pick(lang, `فُتح «${f.name}» في التطبيق الافتراضي`, `"${f.name}" opened in the default app`),
        ),
      )
      .catch((e) =>
        pushToast('error', `${pick(lang, 'تعذّر فتح الملف', 'Could not open the file')} «${f.name}»: ${errorText(e)}`),
      );
  }

  function jumpToProject(section: string) {
    useTabsStore.getState().openProject(project);
    useProjectsStore.getState().requestFocus(project, section);
  }

  async function toggleFavorite(it: ExplorerItem) {
    try {
      const out = await bridge.explorer.toggleFavorite(project, [it.path]);
      const fav = Boolean(out.favorited);
      setRes((prev) =>
        prev
          ? { ...prev, results: prev.results.map((r) => (r.path === it.path ? { ...r, favorite: fav } : r)) }
          : prev,
      );
      setSelected((prev) => (prev && prev.path === it.path ? { ...prev, favorite: fav } : prev));
      setPreviewTick((t) => t + 1);
      pushToast(
        'success',
        fav
          ? pick(lang, 'أُضيف إلى المفضلة', 'Added to favorites')
          : pick(lang, 'أُزيل من المفضلة', 'Removed from favorites'),
      );
    } catch (e) {
      pushToast(
        'error',
        `${pick(lang, 'تعذّر تحديث المفضلة', 'Could not update favorite')}: ${errorText(e)}`,
      );
    }
  }

  function quickPrint(it: ExplorerItem) {
    // Opens the full Quick Print Suite with this result pre-selected.
    usePhase6Store.getState().openQuickPrint({
      project: null,
      paths: [it.path],
      currentPage: 1,
    });
  }

  // ---- Saved searches / history handlers ------------------------------------
  function loadSaved(s: SavedSearch) {
    userTouchedRef.current = true;
    setSavedOpen(false);
    setQuery(s.query);
    setMode(normalizeSearchMode(s.mode));
  }

  function deleteSaved(s: SavedSearch) {
    void bridge.search
      .deleteSaved(project, s.query, s.mode)
      .then((list) => setSaved(list ?? []))
      .catch((e) =>
        pushToast('error', `${pick(lang, 'تعذّر حذف البحث', 'Could not delete the search')}: ${errorText(e)}`),
      );
  }

  function saveCurrent() {
    const q = query.trim();
    if (!q) return;
    void bridge.search
      .save(project, q, mode)
      .then((list) => {
        setSaved(list ?? []);
        pushToast('success', pick(lang, 'حُفظ البحث الحالي', 'Current search saved'));
      })
      .catch((e) =>
        pushToast('error', `${pick(lang, 'تعذّر حفظ البحث', 'Could not save the search')}: ${errorText(e)}`),
      );
  }

  function loadHistory(h: SearchHistoryItem) {
    userTouchedRef.current = true;
    setHistOpen(false);
    setQuery(h.query);
    setMode(normalizeSearchMode(h.mode));
  }

  function clearHistory() {
    void bridge.search
      .clearHistory(project)
      .then(() => {
        setHistoryItems([]);
        lastRecordedRef.current = '';
        pushToast('info', pick(lang, 'مُسح سجل البحث', 'Search history cleared'));
      })
      .catch((e) =>
        pushToast('error', `${pick(lang, 'تعذّر مسح السجل', 'Could not clear history')}: ${errorText(e)}`),
      );
  }

  function pickExt(raw: string) {
    const ext = cleanExt(raw);
    if (!ext) return;
    userTouchedRef.current = true;
    const cat = categoryOfExt(ext);
    if (cat === 'other') {
      setFileType('other');
      setOtherExt(ext);
    } else {
      setFileType(cat);
      setOtherExt(null);
    }
    setOtherOpen(false);
  }

  function immediateSearch() {
    if (histTimerRef.current !== undefined) window.clearTimeout(histTimerRef.current);
    if (debounceRef.current !== undefined) window.clearTimeout(debounceRef.current);
    void runSearch(true);
  }

  // ---- Keyboard -------------------------------------------------------------
  function onKeyDown(e: ReactKeyboardEvent<HTMLDivElement>) {
    if (archiveTarget) return;
    const key = e.key;
    const ctrl = e.ctrlKey || e.metaKey;
    const target = e.target as HTMLElement | null;
    const inInput = Boolean(target && target.tagName === 'INPUT');

    if (key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      if (savedOpen || histOpen || otherOpen) {
        setSavedOpen(false);
        setHistOpen(false);
        setOtherOpen(false);
        return;
      }
      if (selected) {
        setSelected(null);
        return;
      }
      if (inInput && target) {
        target.blur();
        return;
      }
      useTabsStore.getState().closeActive();
      return;
    }

    if (ctrl && !e.altKey && e.code === 'KeyF') {
      e.preventDefault();
      e.stopPropagation();
      inputRef.current?.focus();
      inputRef.current?.select();
      return;
    }

    if (savedOpen || histOpen || otherOpen) return;

    const list = res?.results ?? [];
    if ((key === 'ArrowDown' || key === 'ArrowUp') && list.length > 0) {
      e.preventDefault();
      e.stopPropagation();
      const idx = selected ? list.findIndex((x) => x.path === selected.path) : -1;
      let nextIdx: number;
      if (key === 'ArrowDown') nextIdx = idx < 0 ? 0 : Math.min(list.length - 1, idx + 1);
      else nextIdx = idx < 0 ? list.length - 1 : Math.max(0, idx - 1);
      setSelected(list[nextIdx]);
      return;
    }

    if (key === 'Enter' && !inInput && selected) {
      e.preventDefault();
      e.stopPropagation();
      openResult(selected);
      return;
    }

    if (key === 'Home' && !inInput && list.length > 0) {
      e.preventDefault();
      setSelected(list[0]);
      return;
    }
    if (key === 'End' && !inInput && list.length > 0) {
      e.preventDefault();
      setSelected(list[list.length - 1]);
    }
  }

  // ---- Preview actions ------------------------------------------------------
  const previewActions: PreviewActions = {
    onClose: () => setSelected(null),
    onOpenExternal: (it) => {
      if (it.isDir) {
        void bridge.platform.openExternal(it.path).catch((e) =>
          pushToast('error', `${pick(lang, 'تعذّر الفتح', 'Could not open')}: ${errorText(e)}`),
        );
      } else {
        void openPathInApp(it.path, it.name);
      }
    },
    onCopyPath: (it) => {
      if (!navigator.clipboard || !navigator.clipboard.writeText) {
        pushToast('error', pick(lang, 'الحافظة غير متاحة في هذه البيئة.', 'Clipboard is unavailable in this environment.'));
        return;
      }
      void navigator.clipboard
        .writeText(it.path)
        .then(() => pushToast('success', pick(lang, 'نُسخ المسار', 'Path copied')))
        .catch(() => pushToast('error', pick(lang, 'تعذّر النسخ إلى الحافظة', 'Could not copy to clipboard')));
    },
    onQuickPrint: (it) => quickPrint(it),
    onReveal: (it) => {
      void bridge.platform.revealInFileManager(it.path).catch((e) =>
        pushToast(
          'error',
          `${pick(lang, 'تعذّر الإظهار في المستكشف', 'Could not reveal in file manager')}: ${errorText(e)}`,
        ),
      );
    },
    onDwg: (it) => handleCad(it.path, it.name),
    onOpenHistory: () => jumpToProject('changes'),
    onJumpRelated: (rf) => {
      setSelected({
        path: rf.path,
        rel: rf.rel ?? '',
        name: rf.name,
        ext: extOf(rf.name),
        size: 0,
        mtime: null,
        favorite: false,
        isLinked: false,
        tags: [],
      });
    },
    onOpenRelations: () => jumpToProject('relations'),
    onToggleFavorite: (it) => void toggleFavorite(it),
  };

  return (
    <div
      ref={rootRef}
      data-keyscope="search"
      tabIndex={0}
      onKeyDown={onKeyDown}
      className="h-full min-h-0 flex flex-col gap-gutter-md focus:outline-none"
    >
      <SearchControls
        lang={lang}
        project={project}
        query={query}
        mode={mode}
        fileType={fileType}
        otherExt={otherExt}
        res={res}
        loading={loading}
        saved={saved}
        historyItems={historyItems}
        savedOpen={savedOpen}
        histOpen={histOpen}
        otherOpen={otherOpen}
        inputRef={inputRef}
        onQueryChange={(v) => {
          userTouchedRef.current = true;
          setQuery(v);
        }}
        onModeChange={(m) => {
          userTouchedRef.current = true;
          setMode(m);
        }}
        onFileType={(t) => {
          userTouchedRef.current = true;
          setFileType(t);
          if (t !== 'other') setOtherExt(null);
        }}
        onPickExt={pickExt}
        onImmediateSearch={immediateSearch}
        onToggleSaved={() => {
          setSavedOpen((o) => !o);
          setHistOpen(false);
          setOtherOpen(false);
        }}
        onToggleHist={() => {
          setHistOpen((o) => !o);
          setSavedOpen(false);
          setOtherOpen(false);
        }}
        onToggleOther={(open) => {
          setOtherOpen(open);
          if (open) {
            setSavedOpen(false);
            setHistOpen(false);
          }
        }}
        onLoadSaved={loadSaved}
        onDeleteSaved={deleteSaved}
        onSaveCurrent={saveCurrent}
        onLoadHistory={loadHistory}
        onClearHistory={clearHistory}
      />

      <div className="flex-1 min-h-0 flex gap-gutter-md">
        <section className="flex-1 min-w-0 min-h-0 rounded-md bg-surface border border-outline flex flex-col overflow-hidden">
          <ResultsTable
            lang={lang}
            results={res?.results ?? []}
            selectedPath={selectedPath}
            loading={loading}
            searched={searched}
            error={error}
            onSelect={selectResult}
            onOpen={openResult}
            onRetry={() => setTick((t) => t + 1)}
          />
        </section>

        <div className="shrink-0 min-h-0 flex rounded-md border border-outline overflow-hidden">
          <PreviewPanel
            mode="docked"
            lang={lang}
            details={previewDetails}
            loading={previewLoading}
            error={previewError}
            item={previewDetails?.item ?? null}
            actions={previewActions}
            printing={false}
            onArchiveOpen={(it) => setArchiveTarget({ path: it.path, name: it.name })}
          />
        </div>
      </div>

      {archiveTarget ? (
        <ArchiveBrowserModal
          project={project}
          archivePath={archiveTarget.path}
          archiveName={archiveTarget.name}
          onClose={() => setArchiveTarget(null)}
          onOpenExtracted={handleExtracted}
        />
      ) : null}
    </div>
  );
}
