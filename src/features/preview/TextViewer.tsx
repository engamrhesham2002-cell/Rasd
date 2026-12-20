// Text / code snippet viewer backed by the Rust `preview_text` command
// (UTF-8 / UTF-16 BOM aware lossy decoding with a byte cap, never truncating the
// original file). Line-numbered, selectable, with honest truncated notice.

import { useEffect, useMemo, useState } from 'react';
import { Icon } from '../../components/Icon';
import { bridge } from '../../lib/bridge';
import { formatBytes } from '../../lib/format';
import { pick } from '../../lib/i18n';
import type { Lang, TextPreview } from '../../lib/types';

export interface TextViewerProps {
  path: string;
  lang: Lang;
  compact?: boolean;
}

function errText(e: unknown): string {
  return e instanceof Error ? e.message : typeof e === 'string' ? e : String(e);
}

export function TextViewer({ path, lang, compact = false }: TextViewerProps) {
  const [data, setData] = useState<TextPreview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    setData(null);
    bridge.preview
      .text(path)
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

  const lines = useMemo(() => (data ? data.content.split(/\r\n|\n|\r/) : []), [data]);
  const maxH = compact ? 'max-h-[340px]' : 'max-h-[62vh]';

  if (loading) {
    return (
      <div className="flex items-center justify-center gap-gutter-sm py-gutter-lg bg-surface-container-low font-body text-body-md text-on-surface-variant">
        <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
        {pick(lang, 'جارٍ قراءة الملف النصي…', 'Reading text file…')}
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-lg text-center bg-surface-container-low">
        <Icon name="error" className="text-3xl text-error" />
        <span className="font-body text-body-md text-error break-words max-w-md" dir="auto">
          {error ?? pick(lang, 'تعذّر قراءة الملف.', 'Could not read the file.')}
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
    <div className="flex flex-col min-h-0 bg-surface rounded-sm border border-outline overflow-hidden">
      {data.truncated ? (
        <div className="px-gutter-sm py-1 bg-warning/10 border-b border-warning/50 font-label text-label-sm text-warning flex items-center gap-gutter-xs shrink-0">
          <Icon name="info" className="text-label-lg" />
          {pick(
            lang,
            `المعروض أول ${formatBytes(data.content.length)} من أصل ${formatBytes(data.size)} — الملف الأصلي لم يُعدَّل.`,
            `Showing the first ${formatBytes(data.content.length)} of ${formatBytes(data.size)} — the original file is untouched.`,
          )}
        </div>
      ) : null}
      <div className={`${maxH} overflow-auto select-text`} dir="ltr">
        {data.content.length === 0 ? (
          <div className="px-gutter-md py-gutter-lg font-body text-body-md text-on-surface-variant text-center">
            {pick(lang, 'الملف فارغ.', 'The file is empty.')}
          </div>
        ) : (
          <table className="w-full border-collapse font-mono text-mono-sm leading-5">
            <tbody>
              {lines.map((line, i) => (
                <tr key={i} className="align-top hover:bg-surface-container-low/60">
                  <td className="w-10 min-w-[2.5rem] px-2 text-end text-on-surface-variant/70 border-e border-outline/60 select-none tnum">
                    {i + 1}
                  </td>
                  <td className="px-2 py-0 text-on-surface whitespace-pre-wrap break-words">
                    <span dir="auto">{line.length > 0 ? line : '\u00A0'}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-gutter-xs px-gutter-sm py-1 bg-surface-container border-t border-outline font-mono text-mono-sm text-on-surface-variant shrink-0">
        <span dir="ltr" className="tnum">
          {data.lines.toLocaleString('en-US')} {pick(lang, 'سطر', 'lines')} · {formatBytes(data.size)}
        </span>
        <span dir="ltr" className="uppercase">
          {data.encoding}
        </span>
      </div>
    </div>
  );
}
