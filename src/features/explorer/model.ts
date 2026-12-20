// Pure helpers for the Phase 3 Strata File Explorer: path math, file categories,
// tag matching, deterministic filtering/sorting and the sliding Miller-column
// layout math (mirrors `crates/rasd-core/src/miller_layout.rs`).

import type { ExplorerItem, Lang } from '../../lib/types';

export type ViewMode = 'columns' | 'icons' | 'list';
export type TypeFilter = 'all' | 'cad' | 'pdf' | 'excel' | 'word' | 'image' | 'other';
export type FileCategory = Exclude<TypeFilter, 'all'>;

export const MIN_COLUMN_WIDTH = 300;
export const MAX_COLUMN_WIDTH = 900;
export const DOCKED_MAX_COLUMNS = 3;

export const TYPE_PILLS: ReadonlyArray<{ id: TypeFilter; ar: string; en: string; icon: string; iconClass: string }> = [
  { id: 'all', ar: 'الكل', en: 'All', icon: 'apps', iconClass: 'text-on-surface-variant' },
  { id: 'cad', ar: 'لوحات CAD', en: 'CAD Drawings', icon: 'architecture', iconClass: 'text-error' },
  { id: 'pdf', ar: 'PDF', en: 'PDF', icon: 'picture_as_pdf', iconClass: 'text-warning' },
  { id: 'excel', ar: 'Excel', en: 'Excel', icon: 'table_chart', iconClass: 'text-primary' },
  { id: 'word', ar: 'Word', en: 'Word', icon: 'description', iconClass: 'text-secondary' },
  { id: 'image', ar: 'الصور', en: 'Images', icon: 'image', iconClass: 'text-secondary' },
];

export const SORT_COLUMNS: ReadonlyArray<{ id: string; ar: string; en: string }> = [
  { id: 'name', ar: 'الاسم', en: 'Name' },
  { id: 'type', ar: 'النوع', en: 'Type' },
  { id: 'size', ar: 'الحجم', en: 'Size' },
  { id: 'mtime', ar: 'آخر تعديل', en: 'Modified' },
  { id: 'lastOpen', ar: 'آخر فتح', en: 'Last Opened' },
  { id: 'tags', ar: 'الوسوم', en: 'Tags' },
  { id: 'rel', ar: 'المسار النسبي', en: 'Relative Path' },
];

const CAD_EXTS = new Set(['dwg', 'dxf', 'rvt', 'ifc', 'skp', 'dgn', 'step', 'stp', 'iges', 'igs']);
const PDF_EXTS = new Set(['pdf']);
const EXCEL_EXTS = new Set(['xls', 'xlsx', 'xlsm', 'csv', 'ods']);
const WORD_EXTS = new Set(['doc', 'docx', 'rtf', 'odt', 'txt', 'md']);
const IMAGE_EXTS = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'svg', 'ico', 'tif', 'tiff']);
const VIDEO_EXTS = new Set(['mp4', 'mov', 'mkv', 'avi', 'webm', 'm4v', 'wmv']);
const AUDIO_EXTS = new Set(['mp3', 'wav', 'ogg', 'flac', 'm4a', 'aac']);
const ARCHIVE_EXTS = new Set(['zip', 'rar', '7z', 'tar', 'gz', 'bz2', 'xz']);
const MODEL_EXTS = new Set(['edb', 'sdb', 'etabs', 'saf', 'mat', 'rpt']);

export function errorText(e: unknown): string {
  if (e instanceof Error) return e.message;
  if (typeof e === 'string') return e;
  return String(e);
}

export function isDesktopOnlyError(e: unknown): boolean {
  return /Requires the Rasd desktop runtime/i.test(errorText(e));
}

// ---------------------------------------------------------------------------
// Path helpers (project-relative paths always use forward slashes)
// ---------------------------------------------------------------------------

export function normalizeRel(rel: string | null | undefined): string {
  return String(rel ?? '')
    .replace(/\\/g, '/')
    .replace(/^\/+|\/+$/g, '');
}

export function relSegments(rel: string): string[] {
  const clean = normalizeRel(rel);
  if (!clean) return [];
  return clean.split('/').filter(Boolean);
}

/** Converts a relative folder path into the Miller chain `['', 'a', 'a/b']`. */
export function relToChain(rel: string | null | undefined): string[] {
  const segs = relSegments(rel ?? '');
  const chain: string[] = [''];
  let acc = '';
  for (const s of segs) {
    acc = acc ? `${acc}/${s}` : s;
    chain.push(acc);
  }
  return chain;
}

export function parentRel(rel: string | null | undefined): string {
  const clean = normalizeRel(rel);
  const idx = clean.lastIndexOf('/');
  return idx < 0 ? '' : clean.slice(0, idx);
}

export function relName(rel: string | null | undefined): string {
  const clean = normalizeRel(rel);
  const idx = clean.lastIndexOf('/');
  return idx < 0 ? clean : clean.slice(idx + 1);
}

export function joinPath(base: string, rel: string): string {
  const cleanBase = base.replace(/[\\/]+$/, '');
  const segs = relSegments(rel);
  if (!segs.length) return cleanBase;
  const sep = cleanBase.includes('\\') ? '\\' : '/';
  return `${cleanBase}${sep}${segs.join(sep)}`;
}

export function relToAbs(root: string, rel: string): string {
  return joinPath(root, rel);
}

/** True when `child` is inside `parent` (or equal). Both are project-relative. */
export function relWithin(child: string, parent: string): boolean {
  const c = normalizeRel(child).toLowerCase();
  const p = normalizeRel(parent).toLowerCase();
  if (!p) return true;
  return c === p || c.startsWith(`${p}/`);
}

// ---------------------------------------------------------------------------
// Categories, labels & icons
// ---------------------------------------------------------------------------

export function cleanExt(ext: string | null | undefined): string {
  return String(ext ?? '')
    .trim()
    .toLowerCase()
    .replace(/^\./, '');
}

export function fileCategory(ext: string | null | undefined): FileCategory {
  const e = cleanExt(ext);
  if (CAD_EXTS.has(e)) return 'cad';
  if (PDF_EXTS.has(e)) return 'pdf';
  if (EXCEL_EXTS.has(e)) return 'excel';
  if (WORD_EXTS.has(e)) return 'word';
  if (IMAGE_EXTS.has(e)) return 'image';
  return 'other';
}

export function isImageExt(ext: string | null | undefined): boolean {
  const e = cleanExt(ext);
  // The rasd-thumb protocol serves png/jpg/jpeg/webp/gif/bmp/svg only.
  return ['png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp', 'svg'].includes(e);
}

export function itemCategory(item: ExplorerItem): FileCategory | 'folder' | 'activity' | 'recycle' {
  if (item.kind === 'activity') return 'activity';
  if (item.kind === 'recycle_item') return item.isDir ? 'folder' : fileCategory(item.ext);
  if (item.isDir || item.kind === 'folder') return 'folder';
  return fileCategory(item.ext);
}

export function itemIcon(item: ExplorerItem): string {
  if (item.kind === 'activity') return 'history';
  if (item.isDir || item.kind === 'folder') return 'folder';
  const e = cleanExt(item.ext);
  if (CAD_EXTS.has(e)) return e === 'rvt' || e === 'ifc' || e === 'skp' ? 'apartment' : 'architecture';
  if (PDF_EXTS.has(e)) return 'picture_as_pdf';
  if (EXCEL_EXTS.has(e)) return 'table_chart';
  if (WORD_EXTS.has(e)) return e === 'txt' || e === 'md' ? 'article' : 'description';
  if (IMAGE_EXTS.has(e)) return 'image';
  if (VIDEO_EXTS.has(e)) return 'movie';
  if (AUDIO_EXTS.has(e)) return 'audiotrack';
  if (ARCHIVE_EXTS.has(e)) return 'folder_zip';
  if (MODEL_EXTS.has(e)) return 'domain';
  if (e === 'exe' || e === 'msi' || e === 'bat' || e === 'cmd' || e === 'ps1') return 'terminal';
  return 'draft';
}

export function itemIconClass(item: ExplorerItem): string {
  if (item.kind === 'activity') return 'text-on-surface-variant';
  if (item.isDir || item.kind === 'folder') return 'text-warning';
  switch (fileCategory(item.ext)) {
    case 'cad':
      return 'text-error';
    case 'pdf':
      return 'text-warning';
    case 'excel':
      return 'text-primary';
    case 'word':
      return 'text-secondary';
    case 'image':
      return 'text-secondary';
    default:
      return 'text-on-surface-variant';
  }
}

const TYPE_NAMES: Record<string, { ar: string; en: string }> = {
  dwg: { ar: 'رسم AutoCAD (DWG)', en: 'AutoCAD Drawing (DWG)' },
  dxf: { ar: 'رسم DXF', en: 'DXF Drawing' },
  rvt: { ar: 'نموذج Revit', en: 'Revit Model' },
  ifc: { ar: 'نموذج IFC', en: 'IFC Model' },
  skp: { ar: 'نموذج SketchUp', en: 'SketchUp Model' },
  pdf: { ar: 'مستند PDF', en: 'PDF Document' },
  xls: { ar: 'مصنف Excel', en: 'Excel Workbook' },
  xlsx: { ar: 'مصنف Excel', en: 'Excel Workbook' },
  csv: { ar: 'جدول CSV', en: 'CSV Table' },
  doc: { ar: 'مستند Word', en: 'Word Document' },
  docx: { ar: 'مستند Word', en: 'Word Document' },
  txt: { ar: 'ملف نصي', en: 'Text File' },
  md: { ar: 'ملف Markdown', en: 'Markdown File' },
  png: { ar: 'صورة PNG', en: 'PNG Image' },
  jpg: { ar: 'صورة JPEG', en: 'JPEG Image' },
  jpeg: { ar: 'صورة JPEG', en: 'JPEG Image' },
  webp: { ar: 'صورة WebP', en: 'WebP Image' },
  gif: { ar: 'صورة GIF', en: 'GIF Image' },
  bmp: { ar: 'صورة BMP', en: 'BMP Image' },
  svg: { ar: 'رسم SVG', en: 'SVG Vector' },
  zip: { ar: 'أرشيف ZIP', en: 'ZIP Archive' },
  rar: { ar: 'أرشيف RAR', en: 'RAR Archive' },
  '7z': { ar: 'أرشيف 7Z', en: '7Z Archive' },
  mp4: { ar: 'فيديو MP4', en: 'MP4 Video' },
  mp3: { ar: 'صوت MP3', en: 'MP3 Audio' },
  edb: { ar: 'نموذج ETABS', en: 'ETABS Model' },
};

export function extTypeLabel(ext: string | null | undefined, lang: Lang): string {
  const e = cleanExt(ext);
  if (!e) return lang === 'ar' ? 'ملف' : 'File';
  const known = TYPE_NAMES[e];
  if (known) return lang === 'ar' ? known.ar : known.en;
  return lang === 'ar' ? `ملف ${e.toUpperCase()}` : `${e.toUpperCase()} File`;
}

export function itemTypeLabel(item: ExplorerItem, lang: Lang): string {
  if (item.kind === 'activity') return lang === 'ar' ? 'سجل نشاط' : 'Activity';
  if (item.kind === 'recycle_item') {
    if (item.isDir) return lang === 'ar' ? 'مجلد في السلة' : 'Folder in Recycle Bin';
    const base = extTypeLabel(item.ext, lang);
    return lang === 'ar' ? `${base} (سلة المحذوفات)` : `${base} (Recycle Bin)`;
  }
  if (item.isDir || item.kind === 'folder') return lang === 'ar' ? 'مجلد' : 'Folder';
  return extTypeLabel(item.ext, lang);
}

export function itemExtBadge(item: ExplorerItem): string {
  if (item.kind === 'activity') return 'ACTIVITY';
  if (item.isDir || item.kind === 'folder') return 'FOLDER';
  const e = cleanExt(item.ext);
  if (!e) return 'FILE';
  if (EXCEL_EXTS.has(e)) return 'Excel';
  if (WORD_EXTS.has(e)) return 'Word';
  if (CAD_EXTS.has(e)) return e.toUpperCase();
  return e.toUpperCase();
}

// ---------------------------------------------------------------------------
// Tags & specialties
// ---------------------------------------------------------------------------

export function normalizeTag(raw: string): string {
  return raw.trim().replace(/^#+/, '').trim();
}

/** Case-insensitive tag identity (trim + strip a leading `#`, Arabic-safe lowercase). */
export function tagEq(a: string, b: string): boolean {
  return normalizeTag(a).toLowerCase() === normalizeTag(b).toLowerCase();
}

/** Splits free-form tag input the same way the Rust backend does (whitespace / `,` / `،`). */
export function parseTagsInput(raw: string): string[] {
  const out: string[] = [];
  for (const piece of raw.split(/[\s,،]+/)) {
    const tag = normalizeTag(piece);
    if (!tag) continue;
    if (!out.some((t) => tagEq(t, tag))) out.push(tag);
  }
  return out;
}

export function itemTagList(item: ExplorerItem): string[] {
  const out: string[] = [];
  const push = (t: string) => {
    if (t.trim() && !out.some((x) => tagEq(x, t))) out.push(t);
  };
  for (const t of item.tags) push(t);
  for (const t of item.specialties) push(t);
  return out;
}

export function itemHasTag(item: ExplorerItem, tag: string): boolean {
  if (item.tags.some((t) => tagEq(t, tag))) return true;
  if (item.specialties.some((t) => tagEq(t, tag))) return true;
  return false;
}

export function itemHasAllTags(item: ExplorerItem, tags: string[]): boolean {
  return tags.every((t) => itemHasTag(item, t));
}

export function itemKey(item: ExplorerItem): string {
  if (item.kind === 'activity') return item.id || `activity:${item.activityId ?? item.name}`;
  return item.path;
}

export function itemDisplaySize(item: ExplorerItem): string {
  if (item.kind === 'activity') return '—';
  if (item.isDir || item.kind === 'folder') return '—';
  return formatSize(item.size);
}

export function formatSize(bytes: number | null | undefined): string {
  const n = typeof bytes === 'number' && Number.isFinite(bytes) ? Math.max(0, bytes) : 0;
  if (n < 1024) return `${n} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let value = n / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value >= 100 ? 0 : value >= 10 ? 1 : 2)} ${units[unit]}`;
}

/** Deterministic accent class for a tag dot; uses only static Tailwind classes. */
const TAG_DOT_CLASSES = [
  'bg-primary',
  'bg-secondary',
  'bg-warning',
  'bg-error',
  'bg-success',
  'bg-on-surface-variant',
] as const;

export function tagDotClass(tag: string): string {
  let hash = 0;
  const clean = normalizeTag(tag).toLowerCase();
  for (let i = 0; i < clean.length; i += 1) hash = (hash * 31 + clean.charCodeAt(i)) >>> 0;
  return TAG_DOT_CLASSES[hash % TAG_DOT_CLASSES.length];
}

// ---------------------------------------------------------------------------
// Filtering, type counting and sorting
// ---------------------------------------------------------------------------

export interface FilterState {
  text: string;
  type: TypeFilter;
  otherExt: string | null;
  tags: string[];
}

export const EMPTY_FILTERS: FilterState = { text: '', type: 'all', otherExt: null, tags: [] };

export function passesText(item: ExplorerItem, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  if (item.name.toLowerCase().includes(q)) return true;
  if (item.rel.toLowerCase().includes(q)) return true;
  if (item.path.toLowerCase().includes(q)) return true;
  if (item.tags.some((t) => t.toLowerCase().includes(q))) return true;
  if (item.specialties.some((t) => t.toLowerCase().includes(q))) return true;
  if (item.kind === 'activity') {
    const hay = `${item.action ?? ''} ${item.details ?? ''} ${item.folderPath}`.toLowerCase();
    if (hay.includes(q)) return true;
  }
  return false;
}

export function passesType(item: ExplorerItem, type: TypeFilter, otherExt: string | null): boolean {
  if (type === 'all') return true;
  // Folders, activity rows and recycle-bin folders are never hidden by the file-type pills.
  if (item.kind === 'activity') return false;
  if (item.isDir || item.kind === 'folder') return false;
  const cat = fileCategory(item.ext);
  if (type === 'other') {
    if (cat !== 'other') return false;
    if (otherExt && cleanExt(item.ext) !== cleanExt(otherExt)) return false;
    return true;
  }
  return cat === type;
}

/** Folders always stay visible so the user can keep navigating; files follow the type pills. */
export function passesTypeKeepFolders(item: ExplorerItem, type: TypeFilter, otherExt: string | null): boolean {
  if (type === 'all') return true;
  if (item.isDir || item.kind === 'folder') return true;
  if (item.kind === 'activity') return false;
  return passesType(item, type, otherExt);
}

export function filterItems(items: ExplorerItem[], filters: FilterState): ExplorerItem[] {
  return items.filter(
    (it) =>
      passesText(it, filters.text) &&
      passesTypeKeepFolders(it, filters.type, filters.otherExt) &&
      itemHasAllTags(it, filters.tags),
  );
}

export interface TypeCounts {
  all: number;
  cad: number;
  pdf: number;
  excel: number;
  word: number;
  image: number;
  other: number;
  otherExts: Array<{ ext: string; count: number }>;
}

export function computeTypeCounts(items: ExplorerItem[]): TypeCounts {
  const counts: TypeCounts = {
    all: 0,
    cad: 0,
    pdf: 0,
    excel: 0,
    word: 0,
    image: 0,
    other: 0,
    otherExts: [],
  };
  const otherMap = new Map<string, number>();
  for (const it of items) {
    if (it.isDir || it.kind === 'folder' || it.kind === 'activity') continue;
    counts.all += 1;
    const cat = fileCategory(it.ext);
    counts[cat] += 1;
    if (cat === 'other') {
      const e = cleanExt(it.ext) || 'file';
      otherMap.set(e, (otherMap.get(e) ?? 0) + 1);
    }
  }
  counts.otherExts = [...otherMap.entries()]
    .map(([ext, count]) => ({ ext, count }))
    .sort((a, b) => b.count - a.count || a.ext.localeCompare(b.ext));
  return counts;
}

/** Type counts for the active list, ignoring the type pill itself (only text + tags applied). */
export function typeCountsFor(items: ExplorerItem[], filters: FilterState, textApplies: boolean): TypeCounts {
  const base = items.filter(
    (it) => itemHasAllTags(it, filters.tags) && (!textApplies || passesText(it, filters.text)),
  );
  return computeTypeCounts(base);
}

export function sortItems(items: ExplorerItem[], col: string, desc: boolean): ExplorerItem[] {
  const out = [...items];
  const dir = desc ? -1 : 1;
  out.sort((a, b) => {
    // Folders always come first (mirrors the Rust listing order).
    const aDir = a.isDir || a.kind === 'folder';
    const bDir = b.isDir || b.kind === 'folder';
    if (aDir !== bDir) return aDir ? -1 : 1;
    let ord = 0;
    switch (col) {
      case 'size':
        ord = a.size - b.size;
        break;
      case 'type':
        ord = a.ext.localeCompare(b.ext);
        break;
      case 'mtime':
      case 'modified':
        ord = (a.mtime ?? 0) - (b.mtime ?? 0);
        break;
      case 'lastOpen':
      case 'opened':
        ord = (a.lastOpen ?? '').localeCompare(b.lastOpen ?? '');
        break;
      case 'tags': {
        const at = a.tags.join(',').toLowerCase();
        const bt = b.tags.join(',').toLowerCase();
        ord = at.localeCompare(bt);
        break;
      }
      case 'rel':
      case 'relativePath':
        ord = a.rel.toLowerCase().localeCompare(b.rel.toLowerCase());
        break;
      default:
        ord = a.name.toLowerCase().localeCompare(b.name.toLowerCase());
    }
    if (ord !== 0) return ord * dir;
    const tie = a.name.toLowerCase().localeCompare(b.name.toLowerCase());
    if (tie !== 0) return tie;
    return a.path.localeCompare(b.path);
  });
  return out;
}

// ---------------------------------------------------------------------------
// Sliding Miller columns layout math (mirrors miller_layout.rs)
// ---------------------------------------------------------------------------

export function clampColumnWidth(containerWidth: number, maxVisibleColumns: number, preferredWidth: number): number {
  const maxCols = Math.max(1, Math.round(maxVisibleColumns));
  const pref = Math.min(MAX_COLUMN_WIDTH, Math.max(MIN_COLUMN_WIDTH, Math.round(preferredWidth)));
  const fit = Math.floor(Math.max(0, containerWidth) / maxCols);
  return Math.min(pref, Math.max(MIN_COLUMN_WIDTH, fit));
}

export function effectiveMaxColumns(previewMode: 'floating' | 'docked', preferredMax: number): number {
  const clamped = Math.min(6, Math.max(3, Math.round(preferredMax || 4)));
  return previewMode === 'docked' ? Math.min(DOCKED_MAX_COLUMNS, clamped) : clamped;
}

export interface MillerWindow {
  /** 0-based index of the first visible column. */
  startIndex: number;
  visibleCount: number;
}

/** Keeps the focused (last) column visible while sliding older ancestors out to the left. */
export function millerWindow(totalColumns: number, maxVisibleColumns: number): MillerWindow {
  const total = Math.max(0, totalColumns);
  const maxCols = Math.max(1, maxVisibleColumns);
  const startIndex = Math.max(0, total - maxCols);
  return { startIndex, visibleCount: total - startIndex };
}

/** 1-based window badge label (`Cols 2–4 / max 6`). */
export function columnWindowBadge(startIndex: number, visibleCount: number, maxVisibleColumns: number): string {
  const first = startIndex + 1;
  const last = startIndex + Math.max(1, visibleCount);
  return `Cols ${first}–${last} / max ${maxVisibleColumns}`;
}

// ---------------------------------------------------------------------------
// Dates
// ---------------------------------------------------------------------------

export function formatDateTime(stamp: string | null | undefined): string {
  if (!stamp) return '—';
  const t = stamp.trim();
  if (!t) return '—';
  return t.length >= 16 ? t.slice(0, 16).replace('T', ' ') : t;
}

export function formatUnix(secs: number | null | undefined): string {
  if (typeof secs !== 'number' || !Number.isFinite(secs) || secs <= 0) return '—';
  const d = new Date(secs * 1000);
  if (Number.isNaN(d.getTime())) return '—';
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

export const COLLECTION_LABELS: Record<string, { ar: string; en: string; icon: string }> = {
  files: { ar: 'ملفات المجلدات', en: 'Folder files', icon: 'folder_open' },
  favorites: { ar: 'المفضلة', en: 'Favorites', icon: 'star' },
  opened: { ar: 'آخر ما فتحته', en: 'Recently opened', icon: 'history' },
  added: { ar: 'أضيف حديثًا', en: 'Newly added', icon: 'new_releases' },
  changes: { ar: 'سجل التغييرات', en: 'Change log', icon: 'receipt_long' },
  recycle_bin: { ar: 'سلة المحذوفات', en: 'Recycle bin', icon: 'delete' },
};

export function collectionLabel(collection: string, lang: Lang): string {
  if (collection.startsWith('specialty:')) {
    const tag = collection.slice('specialty:'.length);
    return lang === 'ar' ? `تخصص: ${tag}` : `Specialty: ${tag}`;
  }
  const meta = COLLECTION_LABELS[collection];
  if (!meta) return collection;
  return lang === 'ar' ? meta.ar : meta.en;
}

export function collectionIcon(collection: string): string {
  if (collection.startsWith('specialty:')) return 'workspace_premium';
  return COLLECTION_LABELS[collection]?.icon ?? 'folder_open';
}
