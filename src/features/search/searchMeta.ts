// Shared metadata for the Phase 4 Instant Search UI: search modes, unified
// file-type pills and extension → icon/category mapping (mirrors the Rust
// `search.rs` extension categories so client-side filtering stays consistent).

import type { SearchMode } from '../../lib/types';
import { cleanExt } from '../explorer/model';

export type FileTypePill =
  | 'all'
  | 'pdf'
  | 'cad'
  | 'excel'
  | 'word'
  | 'image'
  | 'video'
  | 'audio'
  | 'archive'
  | 'text'
  | 'other';

export const SEARCH_MODES: ReadonlyArray<{
  id: SearchMode;
  ar: string;
  en: string;
  icon: string;
  hintAr: string;
  hintEn: string;
}> = [
  {
    id: 'all',
    ar: 'الكل',
    en: 'All',
    icon: 'manage_search',
    hintAr: 'ابحث في الاسم والمسار والامتداد والوسوم معًا…',
    hintEn: 'Search name, path, extension and tags together…',
  },
  {
    id: 'name',
    ar: 'الاسم',
    en: 'Name',
    icon: 'label',
    hintAr: 'ابحث في أسماء الملفات فقط…',
    hintEn: 'Search file names only…',
  },
  {
    id: 'path',
    ar: 'المسار',
    en: 'Path',
    icon: 'folder',
    hintAr: 'ابحث في المسارات والمجلدات…',
    hintEn: 'Search folder paths…',
  },
  {
    id: 'ext',
    ar: 'الامتداد',
    en: 'Extension',
    icon: 'extension',
    hintAr: 'ابحث بالامتداد مثل: pdf أو dwg…',
    hintEn: 'Search by extension, e.g. pdf or dwg…',
  },
  {
    id: 'tag',
    ar: 'الوسم',
    en: 'Tag',
    icon: 'sell',
    hintAr: 'ابحث في وسوم الملفات…',
    hintEn: 'Search file tags…',
  },
];

export const FILE_TYPE_PILLS: ReadonlyArray<{ id: FileTypePill; ar: string; en: string; icon: string }> = [
  { id: 'all', ar: 'الكل', en: 'All', icon: 'apps' },
  { id: 'pdf', ar: 'PDF', en: 'PDF', icon: 'picture_as_pdf' },
  { id: 'cad', ar: 'CAD', en: 'CAD', icon: 'architecture' },
  { id: 'excel', ar: 'Excel', en: 'Excel', icon: 'table_chart' },
  { id: 'word', ar: 'Word', en: 'Word', icon: 'description' },
  { id: 'image', ar: 'الصور', en: 'Images', icon: 'image' },
  { id: 'video', ar: 'الفيديو', en: 'Video', icon: 'movie' },
  { id: 'audio', ar: 'الصوت', en: 'Audio', icon: 'audiotrack' },
  { id: 'archive', ar: 'الأرشيف', en: 'Archives', icon: 'folder_zip' },
  { id: 'text', ar: 'النصوص', en: 'Text', icon: 'article' },
];

const OTHER_PRESETS = ['edb', 'bak', 'rvt', 'skp', 'dat', 'bin', 'iso', 'exe', 'dll', 'tmp', 'psd', 'blend'];

export const OTHER_EXT_PRESETS: ReadonlyArray<string> = OTHER_PRESETS;

const EXT_CAD = new Set(['dwg', 'dxf']);
const EXT_EXCEL = new Set(['xlsx', 'xlsm', 'xls', 'xlsb', 'ods', 'csv', 'tsv']);
const EXT_WORD = new Set(['docx', 'doc', 'rtf', 'odt']);
const EXT_IMAGE = new Set(['png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp', 'tif', 'tiff', 'svg', 'ico']);
const EXT_VIDEO = new Set([
  'mp4', 'webm', 'mov', 'm4v', 'mkv', 'avi', 'wmv', 'flv', 'ts', 'mpg', 'mpeg', '3gp',
]);
const EXT_AUDIO = new Set(['mp3', 'wav', 'ogg', 'm4a', 'flac', 'aac', 'wma']);
const EXT_ARCHIVE = new Set([
  'zip', 'rar', '7z', 'tar', 'gz', 'tgz', 'bz2', 'xz', 'tbz2', 'txz', 'jar', 'apk', 'epub',
]);
const EXT_TEXT = new Set([
  'txt', 'md', 'markdown', 'json', 'log', 'xml', 'yml', 'yaml', 'ini', 'cfg', 'conf', 'toml',
  'rs', 'ts', 'tsx', 'js', 'jsx', 'mjs', 'cjs', 'py', 'css', 'scss', 'less', 'html', 'htm', 'sql',
  'bat', 'cmd', 'ps1', 'sh',
]);

const ALL_PILL_IDS: ReadonlyArray<FileTypePill> = [
  'all', 'pdf', 'cad', 'excel', 'word', 'image', 'video', 'audio', 'archive', 'text', 'other',
];

export function normalizeSearchMode(raw: string | null | undefined): SearchMode {
  const m = String(raw ?? '').trim().toLowerCase();
  if (m === 'name' || m === 'path' || m === 'ext' || m === 'tag') return m;
  return 'all';
}

export function isFileTypePill(raw: string | null | undefined): raw is FileTypePill {
  return ALL_PILL_IDS.includes((raw ?? '') as FileTypePill);
}

/** Maps any extension to its backend search category. */
export function categoryOfExt(rawExt: string | null | undefined): FileTypePill {
  const e = cleanExt(rawExt);
  if (!e) return 'other';
  if (e === 'pdf') return 'pdf';
  if (EXT_CAD.has(e)) return 'cad';
  if (EXT_EXCEL.has(e)) return 'excel';
  if (EXT_WORD.has(e)) return 'word';
  if (EXT_IMAGE.has(e)) return 'image';
  if (EXT_VIDEO.has(e)) return 'video';
  if (EXT_AUDIO.has(e)) return 'audio';
  if (EXT_ARCHIVE.has(e) || e === 'gz' || e === 'tar') return 'archive';
  if (EXT_TEXT.has(e)) return 'text';
  return 'other';
}

export function searchResultIcon(rawExt: string | null | undefined): { icon: string; cls: string } {
  const cat = categoryOfExt(rawExt);
  switch (cat) {
    case 'pdf':
      return { icon: 'picture_as_pdf', cls: 'text-error' };
    case 'cad':
      return { icon: 'architecture', cls: 'text-error' };
    case 'excel':
      return { icon: 'table_chart', cls: 'text-success' };
    case 'word':
      return { icon: 'description', cls: 'text-secondary' };
    case 'image':
      return { icon: 'image', cls: 'text-secondary' };
    case 'video':
      return { icon: 'movie', cls: 'text-primary' };
    case 'audio':
      return { icon: 'audiotrack', cls: 'text-primary' };
    case 'archive':
      return { icon: 'folder_zip', cls: 'text-warning' };
    case 'text':
      return { icon: 'article', cls: 'text-on-surface-variant' };
    default:
      return { icon: 'draft', cls: 'text-on-surface-variant' };
  }
}
