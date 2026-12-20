// PDF viewer powered by the Rust `preview_pdf_page` command (pdfium-render).
// - initial render caps the longest side at 1600 px (strict 4 MP guard in Rust)
// - zooming in or widening the container schedules a background re-render at 1800 px
//   while the current bitmap stays visible (no flicker)
// - page navigation (buttons + arrow/page keys), zoom, honest error + retry states

import { useCallback, useEffect, useRef, useState } from 'react';
import { Icon } from '../../components/Icon';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import type { Lang, PdfPageRender } from '../../lib/types';

export interface PdfViewerProps {
  /** Absolute path (or preview-cache path) of the PDF to render. */
  path: string;
  lang: Lang;
  compact?: boolean;
}

const INITIAL_SIDE = 1600;
const HIRES_SIDE = 1800;
const ZOOM_MIN = 0.5;
const ZOOM_MAX = 3;

function errText(e: unknown): string {
  return e instanceof Error ? e.message : typeof e === 'string' ? e : String(e);
}

export function PdfViewer({ path, lang, compact = false }: PdfViewerProps) {
  const [page, setPage] = useState(0);
  const [render, setRender] = useState<PdfPageRender | null>(null);
  const [fetching, setFetching] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [zoom, setZoom] = useState(1);
  const [hiRes, setHiRes] = useState(false);
  const [boxW, setBoxW] = useState(0);
  const [retryTick, setRetryTick] = useState(0);

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const reqRef = useRef(0);
  const loadedPathRef = useRef<string | null>(null);
  const upgradeTimerRef = useRef<number | undefined>(undefined);

  const side = zoom > 1 || hiRes ? HIRES_SIDE : INITIAL_SIDE;

  // Reset when the document changes.
  useEffect(() => {
    setPage(0);
    setRender(null);
    setError(null);
    setZoom(1);
    setHiRes(false);
    loadedPathRef.current = null;
  }, [path]);

  // Fetch the current page at the requested resolution.
  useEffect(() => {
    if (!path) return;
    let alive = true;
    const req = (reqRef.current += 1);
    setFetching(true);
    setError(null);
    bridge.preview
      .pdfPage(path, page, side)
      .then((res) => {
        if (!alive || req !== reqRef.current) return;
        setRender(res);
        loadedPathRef.current = path;
        setFetching(false);
        if (res.page !== page) setPage(res.page);
      })
      .catch((e) => {
        if (!alive || req !== reqRef.current) return;
        setFetching(false);
        if (loadedPathRef.current !== path) setRender(null);
        setError(errText(e));
      });
    return () => {
      alive = false;
    };
  }, [path, page, side, retryTick]);

  // Measure the viewport width; widen the bitmap in the background when useful.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const update = () => {
      const w = el.clientWidth;
      setBoxW(w);
      if (w <= 0) return;
      if (upgradeTimerRef.current !== undefined) window.clearTimeout(upgradeTimerRef.current);
      upgradeTimerRef.current = window.setTimeout(() => {
        const cur = loadedPathRef.current;
        if (!cur) return;
        setRender((prev) => {
          if (prev && prev.width < w * 0.95 && prev.maxSide < HIRES_SIDE) setHiRes(true);
          return prev;
        });
      }, 180);
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => {
      ro.disconnect();
      if (upgradeTimerRef.current !== undefined) window.clearTimeout(upgradeTimerRef.current);
    };
  }, [path]);

  // Any zoom-in upgrades to the 1800 px bitmap.
  useEffect(() => {
    if (zoom > 1 && !hiRes) setHiRes(true);
  }, [zoom, hiRes]);

  const pageCount = render?.pageCount ?? 0;
  const goPrev = useCallback(() => setPage((p) => Math.max(0, p - 1)), []);
  const goNext = useCallback(
    () => setPage((p) => (pageCount > 0 ? Math.min(pageCount - 1, p + 1) : p)),
    [pageCount],
  );
  const zoomBy = useCallback((delta: number) => {
    setZoom((z) => Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Math.round((z + delta) * 100) / 100)));
  }, []);

  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const key = e.key;
    if (key === 'ArrowRight' || key === 'PageDown') {
      e.preventDefault();
      e.stopPropagation();
      goNext();
    } else if (key === 'ArrowLeft' || key === 'PageUp') {
      e.preventDefault();
      e.stopPropagation();
      goPrev();
    } else if (key === '+' || key === '=') {
      e.preventDefault();
      e.stopPropagation();
      zoomBy(0.25);
    } else if (key === '-' || key === '_') {
      e.preventDefault();
      e.stopPropagation();
      zoomBy(-0.25);
    } else if (key === '0') {
      e.preventDefault();
      e.stopPropagation();
      setZoom(1);
    }
  };

  const btn =
    'inline-flex items-center justify-center w-7 h-7 rounded-sm border border-outline bg-surface-container text-on-surface hover:bg-surface-container-high hover:border-secondary transition-colors disabled:opacity-40 disabled:cursor-not-allowed';
  const showSpinner = fetching && !render;
  const upgrading = fetching && Boolean(render);
  const displayW = render ? Math.max(120, Math.round((boxW > 0 ? boxW : render.width) * zoom)) : 0;

  return (
    <div
      className="flex flex-col min-h-0 w-full rounded-sm border border-outline bg-surface overflow-hidden focus:outline-none"
      data-keyscope="pdf"
      tabIndex={0}
      onKeyDown={onKeyDown}
      aria-label={pick(lang, 'عارض PDF', 'PDF viewer')}
    >
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-gutter-xs px-gutter-sm py-1 bg-surface-container-low border-b border-outline shrink-0">
        <div className="flex items-center gap-gutter-xs">
          <button
            type="button"
            className={btn}
            disabled={page <= 0 || fetching}
            title={pick(lang, 'الصفحة السابقة (←)', 'Previous page (←)')}
            aria-label={pick(lang, 'الصفحة السابقة', 'Previous page')}
            onClick={goPrev}
          >
            <Icon name={lang === 'ar' ? 'chevron_right' : 'chevron_left'} className="text-label-lg" />
          </button>
          <span className="font-mono text-mono-sm text-on-surface tnum px-1" dir="ltr">
            {pageCount > 0 ? `${Math.min(page + 1, pageCount)} / ${pageCount}` : '— / —'}
          </span>
          <button
            type="button"
            className={btn}
            disabled={fetching || pageCount === 0 || page >= pageCount - 1}
            title={pick(lang, 'الصفحة التالية (→)', 'Next page (→)')}
            aria-label={pick(lang, 'الصفحة التالية', 'Next page')}
            onClick={goNext}
          >
            <Icon name={lang === 'ar' ? 'chevron_left' : 'chevron_right'} className="text-label-lg" />
          </button>
        </div>
        <div className="flex items-center gap-gutter-xs">
          <button
            type="button"
            className={btn}
            title={pick(lang, 'تصغير', 'Zoom out')}
            aria-label={pick(lang, 'تصغير', 'Zoom out')}
            onClick={() => zoomBy(-0.25)}
          >
            <Icon name="zoom_out" className="text-label-lg" />
          </button>
          <button
            type="button"
            className="font-mono text-mono-sm text-secondary px-1 min-w-[3.2rem] text-center hover:text-primary transition-colors"
            title={pick(lang, 'إعادة الملاءمة (0)', 'Fit width (0)')}
            onClick={() => setZoom(1)}
          >
            {Math.round(zoom * 100)}%
          </button>
          <button
            type="button"
            className={btn}
            title={pick(lang, 'تكبير', 'Zoom in')}
            aria-label={pick(lang, 'تكبير', 'Zoom in')}
            onClick={() => zoomBy(0.25)}
          >
            <Icon name="zoom_in" className="text-label-lg" />
          </button>
          <span
            className="font-mono text-[10px] px-1 rounded-sm bg-surface-container border border-outline text-on-surface-variant"
            dir="ltr"
            title={pick(lang, 'دقة العرض', 'Render resolution')}
          >
            {render ? `${render.width}×${render.height}` : side}
          </span>
          {upgrading ? (
            <span
              className="inline-block w-3 h-3 rounded-full border-2 border-secondary border-t-transparent animate-spin"
              title={pick(lang, 'جارٍ تحسين الدقة في الخلفية…', 'Refining resolution in the background…')}
            />
          ) : null}
        </div>
      </div>

      {/* Viewport */}
      <div
        ref={scrollRef}
        className={`overflow-auto bg-surface-container-low flex justify-center ${
          compact ? 'max-h-[340px] min-h-[200px]' : 'max-h-[62vh] min-h-[260px]'
        }`}
      >
        {showSpinner ? (
          <div className="flex items-center justify-center gap-gutter-sm py-gutter-xl font-body text-body-md text-on-surface-variant">
            <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
            {pick(lang, 'جارٍ عرض الصفحة عبر PDFium…', 'Rendering page with PDFium…')}
          </div>
        ) : error ? (
          <div className="flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-xl text-center max-w-md">
            <Icon name="error" className="text-3xl text-error" />
            <span className="font-body text-body-md text-error break-words" dir="auto">
              {error}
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
        ) : render ? (
          <img
            src={render.dataUrl}
            alt={`${pick(lang, 'صفحة', 'Page')} ${render.page + 1}`}
            className="block h-auto max-w-none bg-white shadow-lg my-gutter-sm"
            style={{ width: displayW > 0 ? `${displayW}px` : '100%' }}
            draggable={false}
          />
        ) : (
          <div className="flex items-center justify-center py-gutter-xl font-body text-body-md text-on-surface-variant">
            {pick(lang, 'لا توجد صفحة للعرض.', 'No page to display.')}
          </div>
        )}
      </div>
    </div>
  );
}
