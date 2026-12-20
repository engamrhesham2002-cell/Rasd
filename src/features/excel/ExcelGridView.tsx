// Excel Fast View — virtualized read-only spreadsheet grid backed by the native
// Rust `excel_page` command (calamine + csv with Arabic encoding auto-detect).
// - Sticky resizable column headers (A..ZZ) + row numbers (real 1-based rows)
// - Virtualized rows & columns inside a plain scroll canvas (handles 500k rows)
// - Merged ranges, column widths, RTL / numeric alignment, active cell + Formula
//   Bar copy (Ctrl+C), live Find with counter + amber highlights
// - Bottom sheet tabs, Load More paging, and a Native Visual Mode toggle that
//   converts the workbook to PDF via Office / LibreOffice (`export_office_pdf`)
// - Full-window popout via a body portal (⛶). Keyboard: arrows, Enter, Tab,
//   Home/End, Ctrl+C, Ctrl+F, Esc.

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
} from 'react';
import { createPortal } from 'react-dom';
import { Icon } from '../../components/Icon';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import { extOf } from '../../lib/media';
import type { ExcelCell, ExcelMerge, ExcelPage, ExcelRow, Lang } from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { PdfViewer } from '../preview/PdfViewer';

export interface ExcelGridViewProps {
  /** Absolute path of the workbook (xlsx/xlsm/xls/xlsb/ods/csv/tsv). */
  path: string;
  lang: Lang;
  /** Compact sizing inside the docked preview panel. */
  compact?: boolean;
}

type View = 'grid' | 'visual';
type CellPos = { r: number; c: number };

const ROW_H = 28;
const HEADER_H = 28;
const ROWH_W = 48;
const PAGE_ROWS = 300;
const DEFAULT_W = 96;
const MIN_W = 40;
const MAX_W = 640;
const MAX_COLS = 702;

function errText(e: unknown): string {
  return e instanceof Error ? e.message : typeof e === 'string' ? e : String(e);
}

/** 0-based column index → A..ZZ (0 → A, 25 → Z, 26 → AA, 701 → ZZ). */
export function colLetter(c: number): string {
  let n = Math.max(0, c);
  let out = '';
  while (n >= 0) {
    out = String.fromCharCode(65 + (n % 26)) + out;
    n = Math.floor(n / 26) - 1;
    if (n < 0) break;
  }
  return out;
}

function clampWidth(w: number): number {
  return Math.min(MAX_W, Math.max(MIN_W, Math.round(w)));
}

function widthsFromPage(page: ExcelPage): number[] {
  const n = Math.min(MAX_COLS, Math.max(0, page.totalCols));
  const out: number[] = [];
  for (let i = 0; i < n; i++) {
    const raw = page.colWidths[i];
    out.push(clampWidth(typeof raw === 'number' && Number.isFinite(raw) && raw > 0 ? raw : DEFAULT_W));
  }
  return out;
}

function mergeKey(m: ExcelMerge): string {
  return `${m.r1}:${m.c1}:${m.r2}:${m.c2}`;
}

function cellText(cell: ExcelCell | undefined | null): string {
  if (!cell) return '';
  if (cell.value !== '' && cell.value !== null && cell.value !== undefined) return cell.value;
  return cell.raw ?? '';
}

function alignClass(cell: ExcelCell | undefined, lang: Lang): string {
  if (!cell) return '';
  const right =
    cell.numeric !== null ||
    cell.kind === 'number' ||
    cell.kind === 'date' ||
    cell.align === 'right';
  if (cell.align === 'center' && !right) return 'text-center';
  if (right) return 'text-end';
  return lang === 'ar' ? 'text-end' : 'text-start';
}

function ExcelVisualBody({ path, lang, compact }: { path: string; lang: Lang; compact: boolean }) {
  const [pdfPath, setPdfPath] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);
  const [meta, setMeta] = useState('');

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    setPdfPath(null);
    setMeta('');
    bridge.preview
      .exportPdf(path)
      .then((res) => {
        if (!alive) return;
        setPdfPath(res.pdfPath);
        setMeta(res.reused ? 'cached PDF' : 'Office → PDF');
        setLoading(false);
      })
      .catch((e) => {
        if (!alive) return;
        setError(errText(e));
        setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [path, retryTick]);

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center gap-gutter-sm py-gutter-xl bg-surface-container-low rounded-sm border border-outline">
        <span className="w-5 h-5 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
        <span className="font-body text-body-md text-on-surface-variant text-center px-gutter-md">
          {pick(lang, 'جارٍ تحويل المصنّف إلى PDF عبر Office / LibreOffice…', 'Converting workbook to PDF via Office / LibreOffice…')}
        </span>
      </div>
    );
  }

  if (error || !pdfPath) {
    return (
      <div className="flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-lg text-center bg-surface-container-low rounded-sm border border-outline">
        <Icon name="table_chart" className="text-3xl text-warning" />
        <span className="font-label text-label-md text-on-surface">
          {pick(lang, 'العرض المرئي (Native Visual Mode) غير متاح', 'Native Visual Mode is unavailable')}
        </span>
        <span className="font-body text-body-md text-error break-words max-w-md" dir="auto">
          {error ?? pick(lang, 'تعذّر التحويل إلى PDF.', 'Could not convert to PDF.')}
        </span>
        <span className="font-body text-label-md text-on-surface-variant max-w-md">
          {pick(
            lang,
            'يتطلب Microsoft Excel أو LibreOffice مثبتًا على الجهاز. يمكنك أيضًا فتح الملف في التطبيق الافتراضي.',
            'Requires Microsoft Excel or LibreOffice installed on this machine. You can also open the file in its default app.',
          )}
        </span>
        <button
          type="button"
          className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors"
          onClick={() => setRetryTick((t) => t + 1)}
        >
          <Icon name="refresh" className="text-label-lg text-secondary" />
          {pick(lang, 'إعادة المحاولة', 'Retry')}
        </button>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-1 min-h-0">
      <PdfViewer path={pdfPath} lang={lang} compact={compact} />
      <span className="font-mono text-[10px] text-on-surface-variant px-1" dir="ltr">
        {meta}
      </span>
    </div>
  );
}

export function ExcelGridView({ path, lang, compact = false }: ExcelGridViewProps) {
  const pushToast = useAppStore((s) => s.pushToast);

  const [view, setView] = useState<View>('grid');
  const [popout, setPopout] = useState(false);

  const [meta, setMeta] = useState<ExcelPage | null>(null);
  const [rows, setRows] = useState<ExcelRow[]>([]);
  const [merges, setMerges] = useState<ExcelMerge[]>([]);
  const [widths, setWidths] = useState<number[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);

  const [active, setActive] = useState<CellPos | null>(null);
  const [findOpen, setFindOpen] = useState(false);
  const [findQuery, setFindQuery] = useState('');
  const [findIdx, setFindIdx] = useState(0);

  const [scrollTop, setScrollTop] = useState(0);
  const [scrollLeft, setScrollLeft] = useState(0);
  const [viewSize, setViewSize] = useState({ w: 0, h: 0 });

  const rootRef = useRef<HTMLDivElement | null>(null);
  const bodyRef = useRef<HTMLDivElement | null>(null);
  const findInputRef = useRef<HTMLInputElement | null>(null);
  const reqRef = useRef(0);
  const aliveRef = useRef(true);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

  const loadPage = useCallback(
    (sheet: string | null, startRow: number, append: boolean) => {
      const seq = (reqRef.current += 1);
      if (append) setLoadingMore(true);
      else {
        setLoading(true);
        setError(null);
        setActive(null);
        bodyRef.current?.scrollTo({ top: 0, left: 0 });
        setScrollTop(0);
        setScrollLeft(0);
      }
      bridge.preview
        .excelPage(path, sheet, startRow, PAGE_ROWS)
        .then((page) => {
          if (!aliveRef.current || seq !== reqRef.current) return;
          setMeta(page);
          setRows((prev) => (append ? [...prev, ...page.rows] : page.rows));
          setMerges((prev) => {
            if (!append) return page.merges;
            const seen = new Set(prev.map(mergeKey));
            const next = prev.slice();
            for (const m of page.merges) {
              const k = mergeKey(m);
              if (!seen.has(k)) {
                seen.add(k);
                next.push(m);
              }
            }
            return next;
          });
          setWidths((prev) => {
            if (!append) return widthsFromPage(page);
            const n = Math.min(MAX_COLS, Math.max(0, page.totalCols));
            if (prev.length >= n) return prev;
            const next = prev.slice();
            while (next.length < n) {
              const raw = page.colWidths[next.length];
              next.push(clampWidth(typeof raw === 'number' && raw > 0 ? raw : DEFAULT_W));
            }
            return next;
          });
          setLoading(false);
          setLoadingMore(false);
        })
        .catch((e) => {
          if (!aliveRef.current || seq !== reqRef.current) return;
          setLoading(false);
          setLoadingMore(false);
          if (append) {
            const st = useAppStore.getState();
            st.pushToast(
              'error',
              `${pick(st.lang, 'تعذّر تحميل المزيد من الصفوف', 'Could not load more rows')}: ${errText(e)}`,
            );
          } else {
            setError(errText(e));
            setMeta(null);
            setRows([]);
            setMerges([]);
          }
        });
    },
    [path],
  );

  // Initial load + reset on document change.
  useEffect(() => {
    setView('grid');
    setMeta(null);
    setRows([]);
    setMerges([]);
    setWidths([]);
    setFindOpen(false);
    setFindQuery('');
    setFindIdx(0);
    setError(null);
    loadPage(null, 0, false);
  }, [path, retryTick, loadPage]);

  // Close popout if the file changes or the component unmounts.
  useEffect(() => {
    setPopout(false);
  }, [path]);

  // Measure the body viewport for virtualization.
  const hasGrid = !loading && !error && meta !== null;
  const gridVisible = hasGrid && view === 'grid';
  useEffect(() => {
    const el = bodyRef.current;
    if (!el) return;
    const update = () => {
      setViewSize({ w: el.clientWidth, h: el.clientHeight });
      setScrollTop(el.scrollTop);
      setScrollLeft(el.scrollLeft);
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [gridVisible, popout, path]);

  const sheet = meta?.sheet ?? '';
  const totalRows = meta?.totalRows ?? 0;
  const colCount = Math.min(MAX_COLS, Math.max(meta?.totalCols ?? 0, widths.length));
  const hasMore = meta?.hasMore ?? false;
  const ext = extOf(path);
  const canVisual = ext !== 'csv' && ext !== 'tsv';

  const colX = useMemo(() => {
    const out: number[] = new Array(colCount + 1);
    out[0] = 0;
    for (let i = 0; i < colCount; i++) out[i + 1] = out[i] + (widths[i] ?? DEFAULT_W);
    return out;
  }, [widths, colCount]);
  const totalWidth = colX[colCount] ?? 0;
  const totalHeight = totalRows * ROW_H;

  const mergeIndex = useMemo(() => {
    const anchors = new Map<string, ExcelMerge>();
    const covered = new Set<string>();
    for (const m of merges) {
      if (m.r2 < m.r1 || m.c2 < m.c1) continue;
      anchors.set(`${m.r1}:${m.c1}`, m);
      for (let r = m.r1; r <= m.r2; r++) {
        for (let c = m.c1; c <= m.c2; c++) {
          if (r === m.r1 && c === m.c1) continue;
          covered.add(`${r}:${c}`);
        }
      }
    }
    return { anchors, covered };
  }, [merges]);

  // ---- Find (over loaded rows) -------------------------------------------
  const findMatches = useMemo<CellPos[]>(() => {
    const needle = findQuery.trim().toLowerCase();
    if (!needle) return [];
    const out: CellPos[] = [];
    const limit = 5000;
    for (let r = 0; r < rows.length && out.length < limit; r++) {
      const row = rows[r];
      if (!row) continue;
      for (const cell of row.cells) {
        const hay = `${cell.value}\n${cell.raw}`.toLowerCase();
        if (hay.includes(needle)) out.push({ r, c: cell.c });
        if (out.length >= limit) break;
      }
    }
    return out;
  }, [findQuery, rows]);

  const findHighlight = useMemo(() => {
    const set = new Set<string>();
    for (const m of findMatches) set.add(`${m.r}:${m.c}`);
    return set;
  }, [findMatches]);

  useEffect(() => {
    setFindIdx(0);
  }, [findQuery, sheet, path]);

  const activeMatch =
    findOpen && findMatches.length > 0
      ? findMatches[Math.min(Math.max(0, findIdx), findMatches.length - 1)]
      : null;

  const ensureVisible = useCallback(
    (r: number, c: number) => {
      const el = bodyRef.current;
      if (!el) return;
      const left = colX[c] ?? 0;
      const w = widths[c] ?? DEFAULT_W;
      let sl = el.scrollLeft;
      let st = el.scrollTop;
      if (left < sl) sl = left;
      else if (left + w > sl + el.clientWidth) sl = left + w - el.clientWidth;
      const top = r * ROW_H;
      if (top < st) st = top;
      else if (top + ROW_H > st + el.clientHeight) st = top + ROW_H - el.clientHeight;
      el.scrollTo({ left: Math.max(0, sl), top: Math.max(0, st) });
    },
    [colX, widths],
  );

  // Jump to the active find match.
  useEffect(() => {
    if (!activeMatch) return;
    setActive({ r: activeMatch.r, c: activeMatch.c });
    ensureVisible(activeMatch.r, activeMatch.c);
  }, [activeMatch, ensureVisible]);

  const activeCell = useMemo(() => {
    if (!active) return null;
    const row = rows[active.r];
    if (!row) return null;
    return row.cells.find((c) => c.c === active.c) ?? null;
  }, [active, rows]);

  const copyActive = useCallback(() => {
    if (!active) return;
    const text = activeCell ? activeCell.raw || activeCell.value : '';
    if (!navigator.clipboard || !navigator.clipboard.writeText) {
      pushToast(
        'error',
        pick(lang, 'الحافظة غير متاحة في هذه البيئة.', 'Clipboard is unavailable in this environment.'),
      );
      return;
    }
    void navigator.clipboard
      .writeText(text)
      .then(() =>
        pushToast(
          'success',
          pick(
            lang,
            `نُسخت الخلية ${colLetter(active.c)}${active.r + 1}`,
            `Copied cell ${colLetter(active.c)}${active.r + 1}`,
          ),
        ),
      )
      .catch(() =>
        pushToast('error', pick(lang, 'تعذّر النسخ إلى الحافظة', 'Could not copy to clipboard')),
      );
  }, [active, activeCell, lang, pushToast]);

  // ---- Column resize (LTR grid, plain clientX delta) ----------------------
  const startResize = useCallback((e: ReactMouseEvent, c: number) => {
    e.preventDefault();
    e.stopPropagation();
    const startX = e.clientX;
    const startW = widths[c] ?? DEFAULT_W;
    const onMove = (ev: MouseEvent) => {
      const w = clampWidth(startW + (ev.clientX - startX));
      setWidths((prev) => {
        if (prev[c] === w) return prev;
        const next = prev.slice();
        while (next.length <= c) next.push(DEFAULT_W);
        next[c] = w;
        return next;
      });
    };
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      document.body.style.cursor = '';
    };
    document.body.style.cursor = 'col-resize';
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  }, [widths]);

  // ---- Keyboard ------------------------------------------------------------
  const jumpToMatch = useCallback(
    (idx: number) => {
      const len = findMatches.length;
      if (len === 0) return;
      const next = ((idx % len) + len) % len;
      setFindIdx(next);
      const m = findMatches[next];
      setActive({ r: m.r, c: m.c });
      ensureVisible(m.r, m.c);
    },
    [findMatches, ensureVisible],
  );

  const onKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    const key = e.key;
    const code = e.code;
    const ctrl = e.ctrlKey || e.metaKey;
    const target = e.target as HTMLElement | null;
    const inFindInput = Boolean(target && target.tagName === 'INPUT');
    const isRoot = e.target === rootRef.current;

    if (key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      if (popout) {
        setPopout(false);
        return;
      }
      if (findOpen) {
        setFindOpen(false);
        setFindQuery('');
        setFindIdx(0);
        return;
      }
      if (inFindInput && target) {
        target.blur();
        return;
      }
      rootRef.current?.blur();
      return;
    }

    if (ctrl && !e.altKey && code === 'KeyF') {
      e.preventDefault();
      e.stopPropagation();
      if (view !== 'grid') setView('grid');
      setFindOpen(true);
      window.setTimeout(() => {
        findInputRef.current?.focus();
        findInputRef.current?.select();
      }, 20);
      return;
    }

    if (inFindInput) {
      if (key === 'Enter') {
        e.preventDefault();
        e.stopPropagation();
        if (findMatches.length > 0) {
          const cur = Math.min(findIdx, findMatches.length - 1);
          jumpToMatch(e.shiftKey ? cur - 1 : findIdx >= findMatches.length - 1 ? 0 : cur + 1);
        }
      }
      return;
    }

    if (ctrl && !e.altKey && code === 'KeyC' && active) {
      e.preventDefault();
      e.stopPropagation();
      copyActive();
      return;
    }

    if (!isRoot || view !== 'grid' || totalRows === 0 || colCount === 0) return;

    const r0 = active?.r ?? 0;
    const c0 = active?.c ?? 0;
    const move = (r: number, c: number) => {
      const rr = Math.min(Math.max(0, r), totalRows - 1);
      const cc = Math.min(Math.max(0, c), colCount - 1);
      e.preventDefault();
      e.stopPropagation();
      setActive({ r: rr, c: cc });
      ensureVisible(rr, cc);
    };

    if (key === 'ArrowUp') move(r0 - 1, c0);
    else if (key === 'ArrowDown') move(r0 + 1, c0);
    else if (key === 'ArrowLeft') move(r0, c0 - 1);
    else if (key === 'ArrowRight') move(r0, c0 + 1);
    else if (key === 'Enter') move(r0 + (e.shiftKey ? -1 : 1), c0);
    else if (key === 'Tab') move(r0, c0 + (e.shiftKey ? -1 : 1));
    else if (key === 'Home') move(e.ctrlKey ? 0 : r0, 0);
    else if (key === 'End') move(e.ctrlKey ? totalRows - 1 : r0, colCount - 1);
    else if (key === 'PageDown') move(r0 + Math.max(1, Math.floor(viewSize.h / ROW_H) - 1), c0);
    else if (key === 'PageUp') move(r0 - Math.max(1, Math.floor(viewSize.h / ROW_H) - 1), c0);
  };

  // ---- Visible window math --------------------------------------------------
  const effW = Math.max(viewSize.w, 480);
  const effH = Math.max(viewSize.h, 200);
  const firstRow = Math.max(0, Math.floor(scrollTop / ROW_H) - 2);
  const lastRow = Math.min(totalRows - 1, Math.ceil((scrollTop + effH) / ROW_H) + 2);
  let firstCol = 0;
  while (firstCol < colCount - 1 && (colX[firstCol + 1] ?? 0) <= scrollLeft) firstCol++;
  let lastCol = firstCol;
  while (lastCol < colCount - 1 && (colX[lastCol] ?? 0) < scrollLeft + effW) lastCol++;
  firstCol = Math.max(0, firstCol - 1);
  lastCol = Math.min(colCount - 1, lastCol + 1);

  const visibleRowMaps = useMemo(() => {
    const map = new Map<number, Map<number, ExcelCell>>();
    for (let r = firstRow; r <= lastRow; r++) {
      const row = rows[r];
      if (!row) continue;
      const m = new Map<number, ExcelCell>();
      for (const cell of row.cells) m.set(cell.c, cell);
      map.set(r, m);
    }
    return map;
  }, [rows, firstRow, lastRow]);

  const visMerges = useMemo(
    () =>
      merges.filter(
        (m) => m.r2 >= firstRow && m.r1 <= lastRow && m.c2 >= firstCol && m.c1 <= lastCol,
      ),
    [merges, firstRow, lastRow, firstCol, lastCol],
  );

  const cellAt = useCallback(
    (r: number, c: number): ExcelCell | undefined => {
      const row = rows[r];
      if (!row) return undefined;
      return row.cells.find((x) => x.c === c);
    },
    [rows],
  );

  // ---- Shared chrome pieces -------------------------------------------------
  const pill = (activePill: boolean): string =>
    `inline-flex items-center gap-1 px-gutter-sm py-0.5 rounded-full border font-label text-label-sm transition-colors whitespace-nowrap ${
      activePill
        ? 'bg-primary-container text-on-primary-container border-primary'
        : 'bg-surface-container border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
    }`;

  const iconBtn =
    'inline-flex items-center justify-center w-7 h-7 rounded-sm border border-outline bg-surface-container text-on-surface hover:bg-surface-container-high hover:border-secondary transition-colors disabled:opacity-40 disabled:cursor-not-allowed shrink-0';

  const modeBar = (
    <div className="flex flex-wrap items-center justify-between gap-gutter-xs px-gutter-sm py-1 bg-surface-container-low border-b border-outline shrink-0">
      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={pick(lang, 'نمط عرض Excel', 'Excel view mode')}>
        <button
          type="button"
          aria-pressed={view === 'visual'}
          disabled={!canVisual}
          title={
            canVisual
              ? pick(lang, 'عرض Excel المرئي عبر التحويل إلى PDF', 'Visual Excel view via PDF conversion')
              : pick(lang, `صيغة .${ext} لا تدعم العرض المرئي`, `.${ext} does not support Visual Mode`)
          }
          className={`${pill(view === 'visual')} disabled:opacity-40 disabled:cursor-not-allowed`}
          onClick={() => {
            if (canVisual) setView('visual');
          }}
        >
          <Icon name="visibility" className="text-[15px]" />
          <span>{pick(lang, 'عرض Excel (مرئي)', 'Excel View (Visual)')}</span>
        </button>
        <button
          type="button"
          aria-pressed={view === 'grid'}
          className={pill(view === 'grid')}
          onClick={() => setView('grid')}
        >
          <Icon name="grid_on" className="text-[15px]" />
          <span>{pick(lang, 'جدول سريع', 'Fast Grid')}</span>
        </button>
        <span
          className="font-mono text-[10px] px-gutter-xs py-0.5 rounded-sm bg-secondary-container text-on-secondary-container uppercase"
          dir="ltr"
        >
          {(meta?.format || ext || 'xlsx').toUpperCase()}
          {meta?.encoding ? ` · ${meta.encoding}` : ''}
        </span>
      </div>
      <div className="flex items-center gap-1">
        {view === 'grid' ? (
          <>
            <button
              type="button"
              className={iconBtn}
              title={pick(lang, 'بحث داخل الورقة (Ctrl+F)', 'Find in sheet (Ctrl+F)')}
              aria-label={pick(lang, 'بحث', 'Find')}
              aria-pressed={findOpen}
              onClick={() => {
                setFindOpen((v) => !v);
                if (!findOpen) window.setTimeout(() => findInputRef.current?.focus(), 20);
              }}
            >
              <Icon name="search" className="text-label-lg" />
            </button>
            <button
              type="button"
              className={iconBtn}
              disabled={!active}
              title={pick(lang, 'نسخ الخلية النشطة (Ctrl+C)', 'Copy active cell (Ctrl+C)')}
              aria-label={pick(lang, 'نسخ الخلية', 'Copy cell')}
              onClick={copyActive}
            >
              <Icon name="content_copy" className="text-label-lg" />
            </button>
          </>
        ) : null}
        <button
          type="button"
          className={iconBtn}
          title={
            popout
              ? pick(lang, 'استعادة الحجم (Esc)', 'Restore window (Esc)')
              : pick(lang, 'عرض بملء النافذة (⛶)', 'Pop out full window (⛶)')
          }
          aria-label={pick(lang, 'عرض بملء النافذة', 'Pop out full window')}
          onClick={() => setPopout((p) => !p)}
        >
          <Icon name={popout ? 'close_fullscreen' : 'open_in_full'} className="text-label-lg" />
        </button>
      </div>
    </div>
  );

  // ---- States ---------------------------------------------------------------
  if (view === 'visual') {
    const visualBody = (
      <div
        ref={rootRef}
        data-keyscope="excel"
        tabIndex={0}
        onKeyDown={onKeyDown}
        className="flex flex-col min-h-0 rounded-sm border border-outline bg-surface overflow-hidden focus:outline-none"
      >
        {modeBar}
        <div className="p-gutter-sm overflow-auto">
          <ExcelVisualBody path={path} lang={lang} compact={compact} />
        </div>
      </div>
    );
    if (popout) {
      return createPortal(
        <div
          className="fixed inset-0 z-[70] bg-surface/95 backdrop-blur-sm p-gutter-md flex flex-col"
          dir={lang === 'ar' ? 'rtl' : 'ltr'}
        >
          <div className="flex-1 min-h-0 flex flex-col [&>*]:flex-1 [&>*]:min-h-0">{visualBody}</div>
        </div>,
        document.body,
      );
    }
    return visualBody;
  }

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center gap-gutter-sm py-gutter-lg bg-surface-container-low rounded-sm border border-outline">
        <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
        <span className="font-body text-body-md text-on-surface-variant">
          {pick(lang, 'جارٍ قراءة ملف Excel…', 'Reading Excel workbook…')}
        </span>
      </div>
    );
  }

  if (error || !meta) {
    return (
      <div className="flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-lg text-center bg-surface-container-low rounded-sm border border-outline">
        <Icon name="table_chart" className="text-3xl text-error" />
        <span className="font-body text-body-md text-error break-words max-w-md" dir="auto">
          {error ?? pick(lang, 'تعذّر قراءة ملف Excel.', 'Could not read the Excel workbook.')}
        </span>
        <button
          type="button"
          className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors"
          onClick={() => setRetryTick((t) => t + 1)}
        >
          <Icon name="refresh" className="text-label-lg text-secondary" />
          {pick(lang, 'إعادة المحاولة', 'Retry')}
        </button>
      </div>
    );
  }

  const empty = totalRows === 0 || colCount === 0;
  const findLabel = findQuery.trim()
    ? findMatches.length > 0
      ? `${Math.min(findIdx + 1, findMatches.length)} / ${findMatches.length}`
      : '0 / 0'
    : '';
  const activeRef = active ? `${colLetter(active.c)}${active.r + 1}` : '';
  const loadedCount = rows.length;
  const nextStart = rows.length;

  // ---- Grid body ------------------------------------------------------------
  const normalRows: React.ReactNode[] = [];
  if (!empty) {
    for (let r = firstRow; r <= lastRow; r++) {
      const map = visibleRowMaps.get(r);
      const top = r * ROW_H;
      for (let c = firstCol; c <= lastCol; c++) {
        const key = `${r}:${c}`;
        if (mergeIndex.covered.has(key) || mergeIndex.anchors.has(key)) continue;
        const cell = map?.get(c);
        const isActive = active !== null && active.r === r && active.c === c;
        const isMatch = findHighlight.has(key);
        const isCurMatch = activeMatch !== null && activeMatch.r === r && activeMatch.c === c;
        normalRows.push(
          <div
            key={key}
            data-r={r}
            data-c={c}
            className={`absolute border-e border-b border-outline/30 px-1.5 flex items-center overflow-hidden cursor-cell font-body text-[13px] leading-none whitespace-nowrap ${
              cell ? 'text-on-surface' : ''
            } ${alignClass(cell, lang)} ${
              isCurMatch
                ? 'bg-warning/50 ring-2 ring-inset ring-warning z-[3]'
                : isMatch
                  ? 'bg-warning/25'
                  : isActive
                    ? 'bg-primary/10 ring-2 ring-inset ring-primary z-[3]'
                    : 'bg-surface'
            }`}
            style={{ left: colX[c] ?? 0, top, width: widths[c] ?? DEFAULT_W, height: ROW_H }}
            onMouseDown={(e) => {
              if (e.button !== 0) return;
              setActive({ r, c });
              rootRef.current?.focus({ preventScroll: true });
            }}
          >
            <span className="truncate w-full" dir="auto">
              {cellText(cell)}
            </span>
          </div>,
        );
      }
    }
  }

  const mergeEls = visMerges.map((m) => {
    const cell = cellAt(m.r1, m.c1);
    const left = colX[m.c1] ?? 0;
    const width = (colX[m.c2 + 1] ?? left) - left;
    const height = (m.r2 - m.r1 + 1) * ROW_H;
    const isActive = active !== null && active.r === m.r1 && active.c === m.c1;
    const key = `m:${mergeKey(m)}`;
    return (
      <div
        key={key}
        className={`absolute border-e border-b border-outline/50 px-1.5 flex items-center overflow-hidden cursor-cell font-body text-[13px] leading-none whitespace-nowrap z-[2] ${alignClass(
          cell,
          lang,
        )} ${isActive ? 'bg-primary/10 ring-2 ring-inset ring-primary' : 'bg-surface'} ${
          cell ? 'text-on-surface' : ''
        }`}
        style={{ left, top: m.r1 * ROW_H, width: Math.max(0, width), height }}
        onMouseDown={(e) => {
          if (e.button !== 0) return;
          setActive({ r: m.r1, c: m.c1 });
          rootRef.current?.focus({ preventScroll: true });
        }}
      >
        <span className="truncate w-full" dir="auto">
          {cellText(cell)}
        </span>
      </div>
    );
  });

  const colHeaders: React.ReactNode[] = [];
  for (let c = firstCol; c <= lastCol; c++) {
    const isActiveCol = active !== null && active.c === c;
    colHeaders.push(
      <div
        key={c}
        className={`absolute top-0 flex items-center justify-center border-e border-b border-outline font-mono text-mono-sm select-none cursor-pointer transition-colors ${
          isActiveCol
            ? 'bg-secondary-container text-on-secondary-container'
            : 'bg-surface-container-high text-on-surface-variant hover:bg-surface-container-highest'
        }`}
        style={{ left: colX[c] ?? 0, width: widths[c] ?? DEFAULT_W, height: HEADER_H }}
        onMouseDown={(e) => {
          if (e.button !== 0) return;
          setActive({ r: active?.r ?? 0, c });
          ensureVisible(active?.r ?? 0, c);
          rootRef.current?.focus({ preventScroll: true });
        }}
      >
        {colLetter(c)}
        <span
          role="separator"
          aria-orientation="vertical"
          title={pick(lang, 'اسحب لتغيير عرض العمود', 'Drag to resize column')}
          className="absolute end-0 top-0 h-full w-1.5 cursor-col-resize hover:bg-secondary/70"
          onMouseDown={(e) => startResize(e, c)}
        />
      </div>,
    );
  }

  const rowHeaders: React.ReactNode[] = [];
  for (let r = firstRow; r <= lastRow; r++) {
    const isActiveRow = active !== null && active.r === r;
    rowHeaders.push(
      <div
        key={r}
        className={`absolute start-0 flex items-center justify-center border-b border-e border-outline font-mono text-[11px] select-none cursor-pointer tnum ${
          isActiveRow
            ? 'bg-secondary-container text-on-secondary-container'
            : 'bg-surface-container-high text-on-surface-variant hover:bg-surface-container-highest'
        }`}
        style={{ top: r * ROW_H, width: ROWH_W, height: ROW_H }}
        onMouseDown={(e) => {
          if (e.button !== 0) return;
          setActive({ r, c: active?.c ?? 0 });
          ensureVisible(r, active?.c ?? 0);
          rootRef.current?.focus({ preventScroll: true });
        }}
      >
        {r + 1}
      </div>,
    );
  }

  // ---- Grid shell -----------------------------------------------------------
  const gridHeight = popout ? undefined : compact ? 280 : 400;

  const shell = (
    <div
      ref={rootRef}
      data-keyscope="excel"
      tabIndex={0}
      onKeyDown={onKeyDown}
      aria-label={pick(lang, 'جدول Excel السريع', 'Excel Fast Grid')}
      className={`flex flex-col min-h-0 rounded-sm border border-outline bg-surface overflow-hidden focus:outline-none ${
        popout ? 'flex-1 h-full' : ''
      }`}
    >
      {modeBar}

      {/* Formula bar */}
      <div className="flex items-center gap-1 px-gutter-sm py-1 bg-surface-container border-b border-outline shrink-0">
        <span
          className="w-14 shrink-0 text-center font-mono text-mono-sm px-1 py-0.5 rounded-sm bg-surface-container-high border border-outline text-secondary tnum"
          dir="ltr"
          title={pick(lang, 'مرجع الخلية النشطة', 'Active cell reference')}
        >
          {activeRef || '—'}
        </span>
        <div
          className="flex-1 min-w-0 h-6 px-2 rounded-sm bg-surface border border-outline flex items-center font-mono text-mono-sm text-on-surface overflow-x-auto select-text whitespace-nowrap"
          dir="auto"
          title={pick(lang, 'قيمة الخلية النشطة', 'Active cell value')}
        >
          {activeCell ? activeCell.raw || activeCell.value : (
            <span className="text-on-surface-variant/70">
              {pick(lang, 'انقر خلية أو تنقّل بالأسهم…', 'Click a cell or navigate with arrows…')}
            </span>
          )}
        </div>
        <span className="font-mono text-[10px] text-on-surface-variant shrink-0 tnum" dir="ltr">
          {loadedCount.toLocaleString('en-US')} / {totalRows.toLocaleString('en-US')}
        </span>
      </div>

      {/* Find bar */}
      {findOpen ? (
        <div className="flex items-center gap-1.5 px-gutter-sm py-1 bg-surface-container-low border-b border-outline shrink-0">
          <Icon name="search" className="text-label-lg text-secondary" />
          <input
            ref={findInputRef}
            type="text"
            value={findQuery}
            onChange={(e) => setFindQuery(e.target.value)}
            placeholder={pick(lang, 'بحث داخل الصفوف المحمّلة…', 'Find in loaded rows…')}
            aria-label={pick(lang, 'بحث داخل الورقة', 'Find in sheet')}
            className="flex-1 min-w-0 h-6 px-2 rounded-sm bg-surface border border-outline text-on-surface font-body text-body-md placeholder:text-on-surface-variant/60 focus:border-secondary"
          />
          <span className="font-mono text-mono-sm text-secondary tnum shrink-0" dir="ltr">
            {findLabel}
          </span>
          <button
            type="button"
            className={iconBtn}
            disabled={findMatches.length === 0}
            title={pick(lang, 'النتيجة السابقة (Shift+Enter)', 'Previous match (Shift+Enter)')}
            aria-label={pick(lang, 'النتيجة السابقة', 'Previous match')}
            onClick={() => jumpToMatch(findIdx - 1)}
          >
            <Icon name="keyboard_arrow_up" className="text-label-lg" />
          </button>
          <button
            type="button"
            className={iconBtn}
            disabled={findMatches.length === 0}
            title={pick(lang, 'النتيجة التالية (Enter)', 'Next match (Enter)')}
            aria-label={pick(lang, 'النتيجة التالية', 'Next match')}
            onClick={() => jumpToMatch(findIdx + 1)}
          >
            <Icon name="keyboard_arrow_down" className="text-label-lg" />
          </button>
          <button
            type="button"
            className={iconBtn}
            title={pick(lang, 'إغلاق البحث (Esc)', 'Close find (Esc)')}
            aria-label={pick(lang, 'إغلاق البحث', 'Close find')}
            onClick={() => {
              setFindOpen(false);
              setFindQuery('');
              setFindIdx(0);
            }}
          >
            <Icon name="close" className="text-label-lg" />
          </button>
        </div>
      ) : null}

      {/* Grid */}
      {empty ? (
        <div
          className="flex items-center justify-center bg-surface-container-low font-body text-body-md text-on-surface-variant"
          style={{ height: compact ? 200 : 300 }}
        >
          {pick(lang, 'هذه الورقة فارغة.', 'This sheet is empty.')}
        </div>
      ) : (
        <div
          dir="ltr"
          className={`grid min-h-0 ${popout ? 'flex-1' : ''}`}
          style={{
            gridTemplateColumns: `${ROWH_W}px minmax(0, 1fr)`,
            gridTemplateRows: `${HEADER_H}px minmax(0, 1fr)`,
            height: gridHeight,
          }}
        >
          {/* Corner */}
          <div className="bg-surface-container-high border-b border-e border-outline flex items-center justify-center text-on-surface-variant">
            <Icon name="grid_on" className="text-[16px]" />
          </div>

          {/* Column header viewport */}
          <div className="relative overflow-hidden bg-surface-container-high border-b border-outline">
            <div
              className="relative"
              style={{
                width: totalWidth,
                height: HEADER_H,
                transform: `translateX(${-scrollLeft}px)`,
              }}
            >
              {colHeaders}
            </div>
          </div>

          {/* Row header viewport */}
          <div className="relative overflow-hidden bg-surface-container-high border-e border-outline">
            <div
              className="relative"
              style={{
                height: totalHeight,
                width: ROWH_W,
                transform: `translateY(${-scrollTop}px)`,
              }}
            >
              {rowHeaders}
            </div>
          </div>

          {/* Scrollable cell canvas */}
          <div
            ref={bodyRef}
            dir="ltr"
            className="relative overflow-auto bg-surface focus:outline-none"
            onScroll={(e) => {
              setScrollTop(e.currentTarget.scrollTop);
              setScrollLeft(e.currentTarget.scrollLeft);
            }}
          >
            <div className="relative" style={{ width: totalWidth, height: totalHeight }}>
              {normalRows}
              {mergeEls}
            </div>
          </div>
        </div>
      )}

      {/* Footer: sheet tabs + Load More */}
      <div className="flex items-center justify-between gap-gutter-sm px-gutter-sm py-1 bg-surface-container-low border-t border-outline shrink-0">
        <div
          className="flex items-center gap-1 overflow-x-auto min-w-0 flex-1"
          role="tablist"
          aria-label={pick(lang, 'أوراق العمل', 'Worksheets')}
        >
          {meta.sheets.map((s) => {
            const isCur = s.name === sheet;
            return (
              <button
                key={s.name}
                type="button"
                role="tab"
                aria-selected={isCur}
                title={
                  s.nonEmpty
                    ? `${s.name} · ${s.rowCount.toLocaleString('en-US')} × ${s.colCount.toLocaleString('en-US')}`
                    : pick(lang, `${s.name} (فارغة)`, `${s.name} (empty)`)
                }
                className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-t-sm border-b-2 font-label text-label-sm whitespace-nowrap transition-colors ${
                  isCur
                    ? 'border-primary bg-surface text-on-primary-container'
                    : 'border-transparent bg-surface-container text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high'
                } ${s.nonEmpty ? '' : 'opacity-60'}`}
                onClick={() => {
                  if (!isCur) {
                    setMerges([]);
                    setRows([]);
                    loadPage(s.name, 0, false);
                  }
                }}
              >
                <Icon name="table_chart" className="text-[14px] text-secondary" />
                <span dir="auto">{s.name}</span>
              </button>
            );
          })}
        </div>
        {hasMore ? (
          <button
            type="button"
            disabled={loadingMore}
            className="inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high hover:border-secondary font-label text-label-sm transition-colors shrink-0 disabled:opacity-50"
            title={pick(
              lang,
              `تحميل ${PAGE_ROWS} صفًا إضافيًا بدءًا من الصف ${nextStart + 1}`,
              `Load ${PAGE_ROWS} more rows starting at row ${nextStart + 1}`,
            )}
            onClick={() => loadPage(sheet || null, nextStart, true)}
          >
            {loadingMore ? (
              <span className="w-3 h-3 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
            ) : (
              <Icon name="expand_more" className="text-label-lg text-secondary" />
            )}
            <span>
              {loadingMore
                ? pick(lang, 'جارٍ التحميل…', 'Loading…')
                : pick(lang, 'تحميل المزيد', 'Load More')}
            </span>
          </button>
        ) : (
          <span className="font-mono text-[10px] text-on-surface-variant shrink-0" dir="ltr">
            {meta.fileName}
          </span>
        )}
      </div>
    </div>
  );

  if (popout) {
    return createPortal(
      <div
        className="fixed inset-0 z-[70] bg-surface/95 backdrop-blur-sm p-gutter-md flex flex-col"
        dir={lang === 'ar' ? 'rtl' : 'ltr'}
      >
        {shell}
      </div>,
      document.body,
    );
  }

  return shell;
}
