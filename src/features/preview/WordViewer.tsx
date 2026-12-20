// Word document viewer:
// - Native Visual Mode: converts `.docx/.doc/.rtf/.odt` to a cached PDF through
//   Office COM / LibreOffice (`export_office_pdf`) and renders it with PdfViewer.
// - Fast Text Mode: parses `.docx` XML paragraphs & tables and RTF text natively
//   in Rust (`preview_word_text`), with zero external dependencies.
// `.doc` and `.odt` have no fast text parser and always use Visual Mode.

import { useEffect, useState } from 'react';
import { Icon } from '../../components/Icon';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import type { Lang, WordText } from '../../lib/types';
import { extOf } from '../../lib/media';
import { PdfViewer } from './PdfViewer';

export interface WordViewerProps {
  path: string;
  lang: Lang;
  compact?: boolean;
}

type Mode = 'visual' | 'text';

function errText(e: unknown): string {
  return e instanceof Error ? e.message : typeof e === 'string' ? e : String(e);
}

function supportsFastText(ext: string): boolean {
  return ext === 'docx' || ext === 'rtf';
}

function WordTextBody({
  path,
  lang,
  compact,
  onVisual,
}: {
  path: string;
  lang: Lang;
  compact: boolean;
  onVisual: () => void;
}) {
  const [data, setData] = useState<WordText | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    setData(null);
    bridge.preview
      .wordText(path)
      .then((res) => {
        if (!alive) return;
        setData(res);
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
      <div className="flex items-center justify-center gap-gutter-sm py-gutter-lg bg-surface-container-low font-body text-body-md text-on-surface-variant">
        <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
        {pick(lang, 'جارٍ استخراج نص المستند…', 'Extracting document text…')}
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-lg text-center bg-surface-container-low">
        <Icon name="error" className="text-3xl text-error" />
        <span className="font-body text-body-md text-error break-words max-w-md" dir="auto">
          {error ?? pick(lang, 'تعذّر قراءة المستند.', 'Could not read the document.')}
        </span>
        <div className="flex items-center gap-gutter-sm">
          <button
            type="button"
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors"
            onClick={() => setRetryTick((t) => t + 1)}
          >
            <Icon name="refresh" className="text-label-lg text-secondary" />
            {pick(lang, 'إعادة المحاولة', 'Retry')}
          </button>
          <button
            type="button"
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors"
            onClick={onVisual}
          >
            <Icon name="visibility" className="text-label-lg" />
            {pick(lang, 'فتح بالعرض المرئي', 'Open in Visual Mode')}
          </button>
        </div>
      </div>
    );
  }

  const maxH = compact ? 'max-h-[360px]' : 'max-h-[64vh]';

  return (
    <div className="flex flex-col min-h-0 rounded-sm border border-outline bg-surface overflow-hidden">
      {data.truncated ? (
        <div className="px-gutter-sm py-1 bg-warning/10 border-b border-warning/50 font-label text-label-sm text-warning flex items-center gap-gutter-xs shrink-0">
          <Icon name="info" className="text-label-lg" />
          {pick(
            lang,
            'المستند طويل — يُعرض الجزء الأول فقط في النمط النصي السريع. استخدم العرض المرئي لكامل المستند.',
            'Long document — fast text mode shows the first part only. Use Visual Mode for the full document.',
          )}
        </div>
      ) : null}
      <div className={`${maxH} overflow-auto select-text bg-surface px-gutter-lg py-gutter-md`}>
        {data.blocks.length === 0 ? (
          <div className="font-body text-body-md text-on-surface-variant text-center py-gutter-lg">
            {pick(lang, 'لم يُعثر على نص قابل للعرض في المستند.', 'No readable text was found in the document.')}
          </div>
        ) : (
          <div className="flex flex-col gap-gutter-sm max-w-3xl mx-auto">
            {data.blocks.map((b, bi) => {
              if (b.kind === 'table') {
                return (
                  <div key={bi} className="overflow-x-auto rounded-sm border border-outline my-gutter-xs">
                    <table className="w-full border-collapse font-body text-body-md" dir="auto">
                      <tbody>
                        {b.rows.map((row, ri) => (
                          <tr key={ri} className={ri === 0 ? 'bg-surface-container-high' : 'odd:bg-surface-container-low/40'}>
                            {row.map((cell, ci) => (
                              <td
                                key={ci}
                                className={`border border-outline px-gutter-sm py-1 text-on-surface align-top ${
                                  ri === 0 ? 'font-label text-label-md text-secondary' : ''
                                }`}
                                dir="auto"
                              >
                                {cell || '\u00A0'}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                );
              }
              const isHeading = b.kind === 'heading';
              return (
                <p
                  key={bi}
                  dir="auto"
                  className={
                    isHeading
                      ? 'font-headline text-headline-md text-on-surface mt-gutter-sm'
                      : 'font-body text-body-md text-on-surface whitespace-pre-wrap'
                  }
                >
                  {b.text || '\u00A0'}
                </p>
              );
            })}
          </div>
        )}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-gutter-xs px-gutter-sm py-1 bg-surface-container border-t border-outline font-mono text-mono-sm text-on-surface-variant shrink-0">
        <span dir="ltr" className="tnum">
          {data.paragraphCount} {pick(lang, 'فقرة', 'paragraphs')} · {data.tableCount} {pick(lang, 'جدول', 'tables')}
        </span>
        <span dir="ltr" className="uppercase">
          {data.format} · fast text
        </span>
      </div>
    </div>
  );
}

function WordVisualBody({ path, lang, compact }: { path: string; lang: Lang; compact: boolean }) {
  const [pdfPath, setPdfPath] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);
  const [meta, setMeta] = useState<string>('');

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
      <div className="flex flex-col items-center justify-center gap-gutter-sm py-gutter-xl bg-surface-container-low">
        <span className="w-5 h-5 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
        <span className="font-body text-body-md text-on-surface-variant text-center px-gutter-md">
          {pick(lang, 'جارٍ تحويل المستند إلى PDF عبر Office / LibreOffice…', 'Converting document to PDF via Office / LibreOffice…')}
        </span>
      </div>
    );
  }

  if (error || !pdfPath) {
    return (
      <div className="flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-lg text-center bg-surface-container-low">
        <Icon name="description" className="text-3xl text-warning" />
        <span className="font-label text-label-md text-on-surface">
          {pick(lang, 'العرض المرئي (Native Visual Mode) غير متاح', 'Native Visual Mode is unavailable')}
        </span>
        <span className="font-body text-body-md text-error break-words max-w-md" dir="auto">
          {error ?? pick(lang, 'تعذّر التحويل إلى PDF.', 'Could not convert to PDF.')}
        </span>
        <span className="font-body text-label-md text-on-surface-variant max-w-md">
          {pick(
            lang,
            'يتطلب Word أو LibreOffice مثبتًا على الجهاز. يمكنك أيضًا فتح الملف في التطبيق الافتراضي.',
            'Requires Microsoft Word or LibreOffice installed on this machine. You can also open the file in its default app.',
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

export function WordViewer({ path, lang, compact = false }: WordViewerProps) {
  const ext = extOf(path);
  const fastAvailable = supportsFastText(ext);
  const [mode, setMode] = useState<Mode>(fastAvailable ? 'text' : 'visual');

  useEffect(() => {
    setMode(supportsFastText(extOf(path)) ? 'text' : 'visual');
  }, [path]);

  const pill = (active: boolean): string =>
    `inline-flex items-center gap-1 px-gutter-sm py-0.5 rounded-full border font-label text-label-sm transition-colors whitespace-nowrap ${
      active
        ? 'bg-primary-container text-on-primary-container border-primary'
        : 'bg-surface-container border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
    }`;

  return (
    <div className="flex flex-col gap-gutter-xs min-h-0">
      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={pick(lang, 'نمط عرض Word', 'Word view mode')}>
        <button
          type="button"
          aria-pressed={mode === 'visual'}
          className={pill(mode === 'visual')}
          onClick={() => setMode('visual')}
        >
          <Icon name="visibility" className="text-[15px]" />
          <span>{pick(lang, 'عرض Word (مرئي)', 'Word View (Visual)')}</span>
        </button>
        <button
          type="button"
          aria-pressed={mode === 'text'}
          disabled={!fastAvailable}
          title={
            fastAvailable
              ? pick(lang, 'قراءة سريعة للنص والجداول دون Office', 'Fast text & table reading without Office')
              : pick(lang, `صيغة .${ext} لا تدعم النمط النصي السريع`, `.${ext} has no fast text parser`)
          }
          className={`${pill(mode === 'text')} disabled:opacity-40 disabled:cursor-not-allowed`}
          onClick={() => {
            if (fastAvailable) setMode('text');
          }}
        >
          <Icon name="article" className="text-[15px]" />
          <span>{pick(lang, 'جدول سريع (نص)', 'Fast Text')}</span>
        </button>
        <span className="font-mono text-[10px] px-gutter-xs py-0.5 rounded-sm bg-secondary-container text-on-secondary-container uppercase" dir="ltr">
          .{ext || 'doc'}
        </span>
      </div>
      {mode === 'text' && fastAvailable ? (
        <WordTextBody path={path} lang={lang} compact={compact} onVisual={() => setMode('visual')} />
      ) : (
        <WordVisualBody path={path} lang={lang} compact={compact} />
      )}
    </div>
  );
}
