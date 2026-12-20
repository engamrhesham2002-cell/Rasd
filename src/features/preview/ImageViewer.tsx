// Image preview via the Rust `preview_image` command: EXIF auto-orientation,
// 40 MP safety guard, 1600 px downscale and SVG/ICO pass-through. Falls back to
// the `rasd-thumb://` raster route only when the native decoder is unavailable.

import { useEffect, useState } from 'react';
import { Icon } from '../../components/Icon';
import { bridge } from '../../lib/bridge';
import { formatBytes } from '../../lib/format';
import { pick } from '../../lib/i18n';
import { isImageExt } from '../explorer/model';
import type { ImagePreview, Lang } from '../../lib/types';

export interface ImageViewerProps {
  path: string;
  name: string;
  lang: Lang;
  compact?: boolean;
  /** Optional raster URL fallback (used only when the desktop decoder fails). */
  fallbackUrl?: string | null;
}

function errText(e: unknown): string {
  return e instanceof Error ? e.message : typeof e === 'string' ? e : String(e);
}

export function ImageViewer({ path, name, lang, compact = false, fallbackUrl = null }: ImageViewerProps) {
  const [data, setData] = useState<ImagePreview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [fallbackOk, setFallbackOk] = useState(false);
  const [retryTick, setRetryTick] = useState(0);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    setFallbackOk(false);
    setData(null);
    bridge.preview
      .image(path)
      .then((res) => {
        if (!alive) return;
        setData(res);
        setLoading(false);
      })
      .catch((e) => {
        if (!alive) return;
        setLoading(false);
        if (fallbackUrl && isImageExt(name)) {
          setFallbackOk(true);
          setError(null);
        } else {
          setError(errText(e));
        }
      });
    return () => {
      alive = false;
    };
  }, [path, name, fallbackUrl, retryTick]);

  const boxH = compact ? 'max-h-[280px] min-h-[140px]' : 'max-h-[62vh] min-h-[200px]';

  if (loading) {
    return (
      <div className={`${boxH} flex items-center justify-center gap-gutter-sm bg-surface-container-low font-body text-body-md text-on-surface-variant`}>
        <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
        {pick(lang, 'جارٍ فك ترميز الصورة…', 'Decoding image…')}
      </div>
    );
  }

  if (fallbackOk && fallbackUrl) {
    return (
      <div className={`${boxH} bg-surface-container-low flex items-center justify-center overflow-hidden`}>
        <img src={fallbackUrl} alt={name} className="max-w-full max-h-full object-contain" draggable={false} />
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className={`${boxH} flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-lg text-center bg-surface-container-low`}>
        <Icon name="broken_image" className="text-4xl text-error" />
        <span className="font-body text-body-md text-error break-words max-w-md" dir="auto">
          {error ?? pick(lang, 'تعذّر عرض الصورة.', 'Could not display the image.')}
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

  const resized =
    data.originalWidth > 0 &&
    data.originalHeight > 0 &&
    (data.width !== data.originalWidth || data.height !== data.originalHeight);

  return (
    <div className="flex flex-col bg-surface-container-low">
      <div className={`${boxH} flex items-center justify-center overflow-auto p-1`}>
        <img
          src={data.dataUrl}
          alt={name}
          className="max-w-full max-h-full object-contain"
          draggable={false}
        />
      </div>
      <div className="flex flex-wrap items-center justify-between gap-gutter-xs px-gutter-sm py-1 bg-surface-container border-t border-outline font-mono text-mono-sm text-on-surface-variant">
        <span dir="ltr" className="tnum">
          {data.width > 0 ? `${data.width}×${data.height}` : data.format.toUpperCase()}
          {resized ? ` (${pick(lang, 'الأصل', 'original')} ${data.originalWidth}×${data.originalHeight})` : ''}
        </span>
        <span dir="ltr" className="tnum">
          {data.format.toUpperCase()} · {formatBytes(data.bytes)}
          {resized ? ' · EXIF auto-orient' : ''}
        </span>
      </div>
    </div>
  );
}
