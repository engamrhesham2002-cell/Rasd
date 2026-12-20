// Virtualized search results table: handles up to 10,000 rows with a fixed
// row height (36 px) and only renders the visible window + buffer. Columns:
// file (icon, name, ★ favorite and <-> relation flags) · path · ext · size ·
// modified · tags. Double-click / Enter opens the row in the host page.

import { useEffect, useMemo, useRef, useState } from 'react';
import { Icon } from '../../components/Icon';
import { formatBytes } from '../../lib/format';
import { pick } from '../../lib/i18n';
import type { Lang, SearchResult } from '../../lib/types';
import { formatUnix, tagDotClass } from '../explorer/model';
import { searchResultIcon } from './searchMeta';

export interface ResultsTableProps {
  lang: Lang;
  results: SearchResult[];
  selectedPath: string | null;
  loading: boolean;
  searched: boolean;
  error: string | null;
  onSelect: (r: SearchResult) => void;
  onOpen: (r: SearchResult) => void;
  onRetry: () => void;
}

const ROW_H = 36;
const GRID =
  'grid-cols-[minmax(0,2.3fr)_minmax(0,1.7fr)_56px_80px_124px_minmax(0,1fr)]';

export function ResultsTable({
  lang,
  results,
  selectedPath,
  loading,
  searched,
  error,
  onSelect,
  onOpen,
  onRetry,
}: ResultsTableProps) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewH, setViewH] = useState(0);

  const hasRows = results.length > 0 && !error;

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const update = () => setViewH(el.clientHeight);
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [hasRows]);

  // Reset scroll when the result set changes drastically (new query / filter).
  useEffect(() => {
    const el = scrollRef.current;
    if (el && el.scrollTop > 0 && results.length === 0) el.scrollTop = 0;
  }, [results.length]);

  const selectedIdx = useMemo(
    () => (selectedPath ? results.findIndex((r) => r.path === selectedPath) : -1),
    [results, selectedPath],
  );

  // Keep the keyboard-selected row visible.
  useEffect(() => {
    if (selectedIdx < 0) return;
    const el = scrollRef.current;
    if (!el) return;
    const top = selectedIdx * ROW_H;
    if (top < el.scrollTop) el.scrollTo({ top });
    else if (top + ROW_H > el.scrollTop + el.clientHeight) {
      el.scrollTo({ top: top + ROW_H - el.clientHeight });
    }
  }, [selectedIdx]);

  const effH = Math.max(viewH, 360);
  const start = hasRows ? Math.max(0, Math.floor(scrollTop / ROW_H) - 3) : 0;
  const end = hasRows ? Math.min(results.length - 1, Math.ceil((scrollTop + effH) / ROW_H) + 3) : -1;

  const rows: React.ReactNode[] = [];
  for (let i = start; i <= end; i++) {
    const r = results[i];
    if (!r) continue;
    const ic = searchResultIcon(r.ext);
    const isSel = r.path === selectedPath;
    const tags = r.tags ?? [];
    rows.push(
      <div
        key={`${r.path}:${i}`}
        role="row"
        aria-selected={isSel}
        className={`absolute inset-x-0 grid ${GRID} items-center gap-gutter-sm px-gutter-md border-b border-outline/25 cursor-pointer transition-colors ${
          isSel
            ? 'bg-secondary-container/45 text-on-surface'
            : 'hover:bg-surface-container-low even:bg-surface-container-low/30'
        }`}
        style={{ top: i * ROW_H, height: ROW_H }}
        onClick={() => onSelect(r)}
        onDoubleClick={() => onOpen(r)}
      >
        {/* Name + flags */}
        <span className="flex items-center gap-gutter-xs min-w-0">
          <Icon name={ic.icon} className={`text-title-md shrink-0 ${ic.cls}`} />
          <span className="font-body text-body-md text-on-surface truncate" dir="auto" title={r.name}>
            {r.name}
          </span>
          {r.favorite ? (
            <span
              className="font-mono text-[12px] text-warning shrink-0"
              title={pick(lang, 'مفضّل', 'Favorite')}
              aria-label={pick(lang, 'مفضّل', 'Favorite')}
            >
              ★
            </span>
          ) : null}
          {r.isLinked ? (
            <span
              className="font-mono text-[10px] px-1 rounded-sm bg-secondary-container text-on-secondary-container shrink-0"
              title={pick(lang, 'مرتبط بشجرة ملفات', 'Linked in a relation tree')}
            >
              &lt;-&gt;
            </span>
          ) : null}
        </span>

        {/* Path */}
        <span
          className="font-mono text-mono-sm text-on-surface-variant truncate"
          dir="auto"
          title={r.rel || r.path}
        >
          {r.rel || r.path}
        </span>

        {/* Extension */}
        <span className="font-mono text-mono-sm text-secondary truncate" dir="ltr">
          {r.ext ? r.ext.toUpperCase() : '—'}
        </span>

        {/* Size */}
        <span className="font-mono text-mono-sm text-on-surface-variant text-end tnum truncate" dir="ltr">
          {formatBytes(r.size)}
        </span>

        {/* Modified */}
        <span className="font-mono text-mono-sm text-on-surface-variant tnum truncate" dir="ltr">
          {formatUnix(r.mtime)}
        </span>

        {/* Tags */}
        <span className="flex items-center gap-1 min-w-0 overflow-hidden">
          {tags.length === 0 ? (
            <span className="font-mono text-mono-sm text-on-surface-variant/40">—</span>
          ) : (
            <>
              {tags.slice(0, 2).map((t) => (
                <span
                  key={t}
                  className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full bg-surface-container border border-outline font-label text-[10px] text-on-surface-variant max-w-[6.5rem]"
                  title={t}
                >
                  <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${tagDotClass(t)}`} />
                  <span className="truncate" dir="auto">
                    {t}
                  </span>
                </span>
              ))}
              {tags.length > 2 ? (
                <span className="font-mono text-[10px] text-on-surface-variant shrink-0" dir="ltr">
                  +{tags.length - 2}
                </span>
              ) : null}
            </>
          )}
        </span>
      </div>,
    );
  }

  if (error) {
    return (
      <div className="flex-1 min-h-0 flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-xl text-center">
        <Icon name="error" className="text-4xl text-error" />
        <span className="font-label text-label-md text-on-surface">
          {pick(lang, 'تعذّر تنفيذ البحث', 'Search failed')}
        </span>
        <span className="font-body text-body-md text-error break-words max-w-lg" dir="auto">
          {error}
        </span>
        <button
          type="button"
          className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors"
          onClick={onRetry}
        >
          <Icon name="refresh" className="text-label-lg text-secondary" />
          {pick(lang, 'إعادة المحاولة', 'Retry')}
        </button>
      </div>
    );
  }

  if (!searched || (loading && !hasRows)) {
    return (
      <div className="flex-1 min-h-0 flex flex-col items-center justify-center gap-gutter-sm font-body text-body-md text-on-surface-variant">
        <span className="w-5 h-5 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
        {pick(lang, 'جارٍ البحث الفوري…', 'Searching instantly…')}
      </div>
    );
  }

  if (!hasRows) {
    return (
      <div className="flex-1 min-h-0 flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg text-center">
        <Icon name="search_off" className="text-5xl text-on-surface-variant/50" />
        <span className="font-label text-label-lg text-on-surface">
          {pick(lang, 'لا توجد نتائج مطابقة.', 'No matching results.')}
        </span>
        <span className="font-body text-body-md text-on-surface-variant max-w-md">
          {pick(
            lang,
            'جرّب كلمات أقل، أو ضع العبارة بين علامتي تنصيص "..."، أو بدّل وضع البحث أو نوع الملف.',
            'Try fewer words, wrap a phrase in quotes "...", or switch the search mode or file type.',
          )}
        </span>
      </div>
    );
  }

  const headCls = 'font-label text-label-sm text-on-surface-variant truncate';
  return (
    <>
      {/* Sticky header */}
      <div
        className={`grid ${GRID} items-center gap-gutter-sm px-gutter-md py-1.5 bg-surface-container-high border-b border-outline shrink-0`}
        role="row"
      >
        <span className={headCls}>{pick(lang, 'الملف', 'File')}</span>
        <span className={headCls}>{pick(lang, 'المسار', 'Path')}</span>
        <span className={headCls}>{pick(lang, 'الامتداد', 'Ext')}</span>
        <span className={`${headCls} text-end`}>{pick(lang, 'الحجم', 'Size')}</span>
        <span className={headCls}>{pick(lang, 'آخر تعديل', 'Modified')}</span>
        <span className={headCls}>{pick(lang, 'الوسوم', 'Tags')}</span>
      </div>

      {loading ? <div className="h-0.5 bg-secondary/70 animate-pulse shrink-0" /> : null}

      {/* Virtualized scroller */}
      <div
        ref={scrollRef}
        role="rowgroup"
        aria-label={pick(lang, 'نتائج البحث', 'Search results')}
        className="flex-1 min-h-0 overflow-auto bg-surface"
        onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}
      >
        <div className="relative w-full" style={{ height: results.length * ROW_H }}>
          {rows}
        </div>
      </div>

      {/* Footer status */}
      <div className="flex items-center justify-between gap-gutter-sm px-gutter-md py-1 bg-surface-container-low border-t border-outline font-mono text-mono-sm text-on-surface-variant shrink-0">
        <span dir="ltr">
          {results.length.toLocaleString('en-US')} {pick(lang, 'صف معروض', 'rows')}
        </span>
        <span className="hidden sm:inline">
          {pick(lang, 'نقر مزدوج أو Enter للفتح · ★ مفضّل · <-> مرتبط', 'Double-click or Enter to open · ★ favorite · <-> linked')}
        </span>
      </div>
    </>
  );
}
