// Real preview engines dispatcher shared by the Preview Panel (floating/docked),
// the Instant Search side pane and the Archive Browser inline preview drawer.
// Every engine is backed by a native Rust command through `bridge.preview.*`:
// PDFium pages, EXIF-aware image decoding, UTF-8 lossy text, Word visual/fast
// text, Excel Fast View, `rasd-media://` video streaming and archive browsing.

import { Icon } from '../../components/Icon';
import { pick } from '../../lib/i18n';
import { extOf } from '../../lib/media';
import { projectFileUrl } from '../../lib/thumb';
import type { ExplorerItem, Lang, PreviewDetails } from '../../lib/types';
import { extTypeLabel, itemExtBadge, itemIcon, itemIconClass } from '../explorer/model';
import { ExcelGridView } from '../excel/ExcelGridView';
import { ImageViewer } from './ImageViewer';
import { PdfViewer } from './PdfViewer';
import { TextViewer } from './TextViewer';
import { VideoPlayer } from './VideoPlayer';
import { WordViewer } from './WordViewer';

const WORD_EXTS = new Set(['docx', 'doc', 'rtf', 'odt']);
const EXCEL_EXTS = new Set(['xlsx', 'xlsm', 'xls', 'xlsb', 'ods', 'csv', 'tsv']);
const VIDEO_EXTS = new Set(['mp4', 'webm', 'mov', 'm4v', 'mkv', 'avi', 'wmv', 'flv', 'ts', 'mpg', 'mpeg', '3gp']);
const ARCHIVE_EXTS = new Set([
  'zip', 'rar', '7z', 'tar', 'gz', 'tgz', 'bz2', 'xz', 'tbz2', 'txz', 'tar.gz', 'jar', 'apk', 'epub',
]);
const IMAGE_EXTS = new Set(['png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp', 'tif', 'tiff', 'ico', 'svg', 'avif']);
const CAD_EXTS = new Set(['dwg', 'dxf']);
const TEXT_EXTS = new Set([
  'txt', 'md', 'markdown', 'json', 'xml', 'cfg', 'conf', 'ini', 'toml', 'yaml', 'yml', 'log', 'py', 'js',
  'ts', 'tsx', 'jsx', 'mjs', 'cjs', 'css', 'scss', 'less', 'html', 'htm', 'c', 'cpp', 'h', 'hpp', 'cs',
  'java', 'go', 'rb', 'php', 'sql', 'bat', 'cmd', 'ps1', 'sh', 'rs', 'lua', 'env', 'gitignore',
]);

export function isArchiveName(nameOrPath: string): boolean {
  const lower = nameOrPath.trim().toLowerCase();
  if (lower.endsWith('.tar.gz')) return true;
  return ARCHIVE_EXTS.has(extOf(lower));
}

export function isCadName(nameOrPath: string): boolean {
  return CAD_EXTS.has(extOf(nameOrPath));
}

export interface PreviewContentProps {
  details: PreviewDetails;
  lang: Lang;
  compact?: boolean;
  /** Opens the Archive Browser for archive items (provided by the host). */
  onArchiveOpen?: (item: ExplorerItem) => void;
}

function Card({
  icon,
  iconClass = 'text-secondary',
  title,
  hint,
  action,
}: {
  icon: string;
  iconClass?: string;
  title: string;
  hint: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="min-h-[160px] flex flex-col items-center justify-center gap-gutter-xs px-gutter-lg py-gutter-lg text-center bg-surface">
      <Icon name={icon} filled className={`text-[52px] ${iconClass}`} />
      <span className="font-mono text-mono-md text-on-surface" dir="ltr">
        {title}
      </span>
      <span className="font-body text-body-md text-on-surface-variant max-w-md">{hint}</span>
      {action}
    </div>
  );
}

/** Dispatches the real preview engine for a `PreviewDetails` payload. */
export function PreviewContent({ details, lang, compact = false, onArchiveOpen }: PreviewContentProps) {
  const item = details.item;
  const isFolder = item.isDir || item.kind === 'folder';

  if (isFolder) {
    return (
      <Card
        icon="folder"
        iconClass="text-warning"
        title={`${item.name}/`}
        hint={
          lang === 'ar'
            ? `${details.folderChildren} عنصر في هذا المجلد`
            : `${details.folderChildren} items in this folder`
        }
      />
    );
  }

  if (!details.exists) {
    return (
      <Card
        icon="hide_image"
        iconClass="text-on-surface-variant/60"
        title={itemExtBadge(item)}
        hint={pick(lang, 'العنصر غير موجود على القرص حاليًا.', 'The item is missing on disk.')}
      />
    );
  }

  if (details.isCad) {
    return (
      <Card
        icon="architecture"
        iconClass="text-secondary"
        title={item.ext.toUpperCase() || 'DWG / DXF'}
        hint={pick(
          lang,
          'استخدم زر «فتح في عارض CAD التفاعلي» أدناه لفتح الرسم داخل راصد.',
          'Use the interactive CAD viewer action below to open this drawing inside Rasd.',
        )}
      />
    );
  }

  if (details.canPreviewPdf) {
    return <PdfViewer path={item.path} lang={lang} compact={compact} />;
  }

  if (details.canPreviewWord) {
    return <WordViewer path={item.path} lang={lang} compact={compact} />;
  }

  if (details.canPreviewExcel) {
    return <ExcelGridView path={item.path} lang={lang} compact={compact} />;
  }

  if (details.canPreviewVideo) {
    return <VideoPlayer path={item.path} lang={lang} compact={compact} />;
  }

  if (details.canPreviewArchive) {
    return (
      <Card
        icon="folder_zip"
        iconClass="text-warning"
        title={`${(item.ext || 'archive').toUpperCase()} ARCHIVE`}
        hint={pick(
          lang,
          'استعرض محتويات الأرشيف وافتح الملفات الداخلية أو استخرجها دون مغادرة راصد.',
          'Browse the archive contents and open or extract inner files without leaving Rasd.',
        )}
        action={
          onArchiveOpen ? (
            <button
              type="button"
              className="mt-1 inline-flex items-center gap-gutter-xs px-gutter-lg py-1.5 rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors"
              onClick={() => onArchiveOpen(item)}
            >
              <Icon name="folder_open" className="text-title-md" />
              {pick(lang, 'فتح مستعرض الأرشيف', 'Open Archive Browser')}
            </button>
          ) : (
            <span className="font-label text-label-sm text-on-surface-variant">
              {pick(lang, 'افتح العنصر من المستكشف لاستعراض الأرشيف.', 'Open this item from the Explorer to browse it.')}
            </span>
          )
        }
      />
    );
  }

  if (details.canPreviewImage) {
    return (
      <ImageViewer
        path={item.path}
        name={item.name}
        lang={lang}
        compact={compact}
        fallbackUrl={details.insideProject ? projectFileUrl(item.path) : null}
      />
    );
  }

  if (details.canPreviewText) {
    return <TextViewer path={item.path} lang={lang} compact={compact} />;
  }

  return (
    <Card
      icon={itemIcon(item)}
      iconClass={itemIconClass(item)}
      title={extTypeLabel(item.ext, lang)}
      hint={pick(
        lang,
        'افتح الملف في التطبيق الافتراضي لعرض محتواه.',
        'Open the file in its default app to view its content.',
      )}
    />
  );
}

export interface PreviewFileByExtProps {
  /** Absolute path (original or extracted preview-cache file). */
  path: string;
  name: string;
  ext: string;
  lang: Lang;
  compact?: boolean;
  /** Opens another archive (nested archive preview). */
  onArchiveOpen?: (path: string, name: string) => void;
  /** Interactive CAD CTA. */
  onDwg?: (path: string, name: string) => void;
  /** Fallback open action for types without inline preview. */
  onOpenExternal?: (path: string, name: string) => void;
}

/** Extension-based preview engine used by the Archive Browser inline drawer. */
export function PreviewFileByExt({
  path,
  name,
  ext,
  lang,
  compact = true,
  onArchiveOpen,
  onDwg,
  onOpenExternal,
}: PreviewFileByExtProps) {
  const e = extOf(ext ? `x.${ext.replace(/^\./, '')}` : name);

  if (e === 'pdf') return <PdfViewer path={path} lang={lang} compact={compact} />;
  if (WORD_EXTS.has(e)) return <WordViewer path={path} lang={lang} compact={compact} />;
  if (EXCEL_EXTS.has(e)) return <ExcelGridView path={path} lang={lang} compact={compact} />;
  if (VIDEO_EXTS.has(e)) return <VideoPlayer path={path} lang={lang} compact={compact} />;

  if (ARCHIVE_EXTS.has(e)) {
    return (
      <Card
        icon="folder_zip"
        iconClass="text-warning"
        title={`${e.toUpperCase()} ARCHIVE`}
        hint={pick(lang, 'أرشيف داخل أرشيف — افتحه في مستعرض الأرشيف.', 'An archive inside an archive — open it in the Archive Browser.')}
        action={
          onArchiveOpen ? (
            <button
              type="button"
              className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors"
              onClick={() => onArchiveOpen(path, name)}
            >
              <Icon name="folder_open" className="text-label-lg" />
              {pick(lang, 'فتح مستعرض الأرشيف', 'Open Archive Browser')}
            </button>
          ) : null
        }
      />
    );
  }

  if (CAD_EXTS.has(e)) {
    return (
      <Card
        icon="architecture"
        iconClass="text-secondary"
        title={e.toUpperCase()}
        hint={pick(
          lang,
          'افتح الرسم في عارض CAD التفاعلي، أو استخدم تطبيق CAD الافتراضي من الإجراءات.',
          'Open the drawing in the interactive CAD viewer, or use the default CAD app from the actions.',
        )}
        action={
          onDwg ? (
            <button
              type="button"
              className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded bg-secondary text-on-secondary hover:bg-secondary-container hover:text-on-secondary-container font-label text-label-md transition-colors"
              onClick={() => onDwg(path, name)}
            >
              <Icon name="architecture" className="text-label-lg" />
              {pick(lang, 'فتح في عارض CAD', 'Open in CAD Viewer')}
            </button>
          ) : null
        }
      />
    );
  }

  if (IMAGE_EXTS.has(e)) {
    return <ImageViewer path={path} name={name} lang={lang} compact={compact} />;
  }

  if (TEXT_EXTS.has(e)) {
    return <TextViewer path={path} lang={lang} compact={compact} />;
  }

  return (
    <Card
      icon="insert_drive_file"
      iconClass="text-on-surface-variant"
      title={e ? e.toUpperCase() : pick(lang, 'ملف', 'File')}
      hint={pick(
        lang,
        'لا تتوفر معاينة داخلية لهذه الصيغة — افتح الملف في التطبيق الافتراضي.',
        'No inline preview is available for this format — open it in the default app.',
      )}
      action={
        onOpenExternal ? (
          <button
            type="button"
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors"
            onClick={() => onOpenExternal(path, name)}
          >
            <Icon name="open_in_new" className="text-label-lg" />
            {pick(lang, 'فتح في التطبيق الافتراضي', 'Open in Default App')}
          </button>
        ) : null
      }
    />
  );
}
