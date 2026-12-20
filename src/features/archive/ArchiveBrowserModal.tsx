// Archive Browser modal — native Rust archive engine via `bridge.archive.*`.
// - `.zip .tar .gz .tgz .bz2 .xz .7z` native; `.rar` / encrypted via CLI fallback
// - Hierarchical inner browsing (implicit dirs synthesized), live whole-archive
//   search, sortable table, checkbox selection
// - Open: dirs navigate, nested archives open as a new level, `.dwg/.dxf` route
//   to the CAD handler, previewable types open inline, others open externally
// - Extract Selected / Extract All into the preview cache, with a result banner
//   and a password prompt for encrypted archives (wrong password retry loop).
// Zip-Slip is enforced in Rust; nothing outside the cache is ever extracted.

import { useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react';
import { Icon } from '../../components/Icon';
import { bridge } from '../../lib/bridge';
import { formatBytes, formatStampDateTime } from '../../lib/format';
import { pick } from '../../lib/i18n';
import { extOf, joinExtracted } from '../../lib/media';
import { cleanExt, errorText, extTypeLabel } from '../explorer/model';
import type { ArchiveEntry, ArchiveExtractResult, ArchiveListing } from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { PreviewFileByExt, isArchiveName, isCadName } from '../preview/PreviewContent';

export interface ExtractedFileInfo {
  fullPath: string;
  name: string;
  rel: string;
  ext: string;
}

export interface ArchiveBrowserModalProps {
  project?: string;
  archivePath: string;
  archiveName?: string;
  onClose: () => void;
  onOpenExtracted: (file: ExtractedFileInfo) => void;
}

interface Level {
  path: string;
  name: string;
  password?: string;
  cwd: string;
}

interface ChildEntry {
  rel: string;
  name: string;
  isDir: boolean;
  size: number;
  compressedSize: number;
  modified: string | null;
  encrypted: boolean;
  archivePath: string;
}

type SortCol = 'name' | 'size' | 'modified' | 'type';
type PendingAction =
  | { kind: 'entry'; entry: ChildEntry }
  | { kind: 'entries'; entries: string[] }
  | { kind: 'all' };

const MAX_ROWS = 2000;
const PW_RE = /password|كلمة المرور|كلمة السر/i;
const PREVIEWABLE = new Set([
  'pdf', 'docx', 'doc', 'rtf', 'odt', 'xlsx', 'xlsm', 'xls', 'xlsb', 'ods', 'csv', 'tsv',
  'mp4', 'webm', 'mov', 'm4v', 'mkv', 'avi', 'wmv', 'flv', 'ts', 'mpg', 'mpeg', '3gp',
  'png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp', 'tif', 'tiff', 'svg', 'ico',
  'txt', 'md', 'markdown', 'json', 'xml', 'cfg', 'conf', 'ini', 'toml', 'yaml', 'yml', 'log',
  'py', 'js', 'ts', 'tsx', 'jsx', 'mjs', 'cjs', 'css', 'scss', 'less', 'html', 'htm', 'c', 'cpp',
  'h', 'hpp', 'cs', 'java', 'go', 'rb', 'php', 'sql', 'bat', 'cmd', 'ps1', 'sh', 'rs',
]);

function baseName(p: string): string {
  const parts = p.replace(/[\\/]+$/, '').split(/[\\/]/);
  return parts[parts.length - 1] || p;
}

function normRel(raw: string): string {
  return String(raw ?? '').replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
}

function parentCwd(cwd: string): string {
  const i = cwd.lastIndexOf('/');
  return i < 0 ? '' : cwd.slice(0, i);
}

function isPwError(msg: string): boolean {
  return PW_RE.test(msg);
}

function buildChildren(entries: ArchiveEntry[], cwd: string): ChildEntry[] {
  const map = new Map<string, ChildEntry>();
  const prefix = cwd ? `${cwd}/` : '';
  for (const en of entries) {
    const rel = normRel(en.path);
    if (!rel) continue;
    if (prefix && !rel.startsWith(prefix)) continue;
    const rem = rel.slice(prefix.length);
    if (!rem) continue;
    const slash = rem.indexOf('/');
    if (slash >= 0) {
      const seg = rem.slice(0, slash);
      const dRel = prefix + seg;
      if (!map.has(dRel)) {
        map.set(dRel, {
          rel: dRel,
          name: seg,
          isDir: true,
          size: 0,
          compressedSize: 0,
          modified: null,
          encrypted: false,
          archivePath: `${dRel}/`,
        });
      }
    } else {
      const existing = map.get(rel);
      const child: ChildEntry = {
        rel,
        name: en.name || rem,
        isDir: en.isDir,
        size: en.size,
        compressedSize: en.compressedSize,
        modified: en.modified,
        encrypted: en.encrypted,
        archivePath: en.path,
      };
      if (!existing || child.isDir || !existing.isDir) map.set(rel, child);
    }
  }
  return Array.from(map.values());
}

function searchEntries(entries: ArchiveEntry[], query: string): ChildEntry[] {
  const needle = query.trim().toLowerCase();
  const map = new Map<string, ChildEntry>();
  for (const en of entries) {
    const rel = normRel(en.path);
    if (!rel) continue;
    if (needle && !rel.toLowerCase().includes(needle)) continue;
    const child: ChildEntry = {
      rel,
      name: en.name || baseName(rel),
      isDir: en.isDir,
      size: en.size,
      compressedSize: en.compressedSize,
      modified: en.modified,
      encrypted: en.encrypted,
      archivePath: en.path,
    };
    const existing = map.get(rel);
    if (!existing || child.isDir || !existing.isDir) map.set(rel, child);
  }
  return Array.from(map.values());
}

function childIcon(c: ChildEntry): string {
  if (c.isDir) return 'folder';
  if (isArchiveName(c.name)) return 'folder_zip';
  const e = cleanExt(c.name);
  if (e === 'pdf') return 'picture_as_pdf';
  if (e === 'dwg' || e === 'dxf') return 'architecture';
  if (['xlsx', 'xlsm', 'xls', 'xlsb', 'ods', 'csv', 'tsv'].includes(e)) return 'table_chart';
  if (['docx', 'doc', 'rtf', 'odt'].includes(e)) return 'description';
  if (['png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp', 'svg', 'tif', 'tiff', 'ico'].includes(e)) return 'image';
  if (['mp4', 'webm', 'mov', 'm4v', 'mkv', 'avi', 'wmv', 'flv', 'ts'].includes(e)) return 'movie';
  return 'draft';
}

function childIconClass(c: ChildEntry): string {
  if (c.isDir) return 'text-warning';
  if (isArchiveName(c.name)) return 'text-warning';
  const e = cleanExt(c.name);
  if (e === 'pdf') return 'text-error';
  if (e === 'dwg' || e === 'dxf') return 'text-error';
  if (['xlsx', 'xlsm', 'xls', 'xlsb', 'ods', 'csv', 'tsv'].includes(e)) return 'text-success';
  if (['docx', 'doc', 'rtf', 'odt'].includes(e)) return 'text-secondary';
  if (['png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp', 'svg'].includes(e)) return 'text-secondary';
  if (['mp4', 'webm', 'mov', 'm4v', 'mkv', 'avi', 'wmv', 'flv', 'ts'].includes(e)) return 'text-primary';
  return 'text-on-surface-variant';
}

function isPreviewableExt(ext: string): boolean {
  return PREVIEWABLE.has(ext);
}

export function ArchiveBrowserModal({
  archivePath,
  archiveName,
  onClose,
  onOpenExtracted,
}: ArchiveBrowserModalProps) {
  const lang = useAppStore((s) => s.lang);
  const pushToast = useAppStore((s) => s.pushToast);

  const [levels, setLevels] = useState<Level[]>([
    { path: archivePath, name: archiveName || baseName(archivePath), cwd: '' },
  ]);
  const [backHist, setBackHist] = useState<Array<{ idx: number; cwd: string }>>([]);
  const [listing, setListing] = useState<ArchiveListing | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const [wrongPw, setWrongPw] = useState(false);

  const [query, setQuery] = useState('');
  const [sortCol, setSortCol] = useState<SortCol>('name');
  const [sortDesc, setSortDesc] = useState(false);
  const [selectedRel, setSelectedRel] = useState<string | null>(null);
  const [checked, setChecked] = useState<Record<string, true>>({});

  const [pwOpen, setPwOpen] = useState(false);
  const [pwValue, setPwValue] = useState('');
  const [extractBusy, setExtractBusy] = useState(false);
  const [lastExtract, setLastExtract] = useState<ArchiveExtractResult | null>(null);
  const [pendingAction, setPendingAction] = useState<PendingAction | null>(null);

  const [preview, setPreview] = useState<{ fullPath: string; name: string; ext: string; rel: string } | null>(null);

  const rootRef = useRef<HTMLDivElement | null>(null);
  const pwInputRef = useRef<HTMLInputElement | null>(null);

  const cur = levels[levels.length - 1];

  // Focus the modal root so Escape / arrows are handled here first.
  useEffect(() => {
    const t = window.setTimeout(() => rootRef.current?.focus({ preventScroll: true }), 30);
    return () => window.clearTimeout(t);
  }, []);

  useEffect(() => {
    if (!pwOpen) return;
    const t = window.setTimeout(() => pwInputRef.current?.focus(), 40);
    return () => window.clearTimeout(t);
  }, [pwOpen]);

  // Load the current archive level (path / password change).
  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    setListing(null);
    bridge.archive
      .list(cur.path, cur.password)
      .then((res) => {
        if (!alive) return;
        setListing(res);
        setWrongPw(false);
        setLoading(false);
      })
      .catch((e) => {
        if (!alive) return;
        const msg = errorText(e);
        setListing(null);
        setLoading(false);
        setError(msg);
        if (isPwError(msg) && cur.password) {
          setWrongPw(true);
          setPwOpen(true);
        }
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cur.path, cur.password, reloadTick]);

  // Resume the action that triggered the password prompt once a listing loads.
  useEffect(() => {
    if (loading || !listing || !pendingAction) return;
    const pa = pendingAction;
    setPendingAction(null);
    if (pa.kind === 'entry') void openEntry(pa.entry);
    else if (pa.kind === 'entries') void runExtract(pa.entries);
    else void runExtract(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading, listing, pendingAction]);

  // ---- Navigation ----------------------------------------------------------
  function navigateTo(targetCwd: string, push = true) {
    const cwd = cur.cwd;
    if (push && cwd !== targetCwd) setBackHist((prev) => [...prev, { idx: levels.length - 1, cwd }]);
    setLevels((prev) =>
      prev.map((l, i) => (i === prev.length - 1 ? { ...l, cwd: targetCwd } : l)),
    );
    setSelectedRel(null);
    setChecked({});
    setPreview(null);
    setQuery('');
  }

  function goBack() {
    const h = backHist[backHist.length - 1];
    if (!h) return;
    setBackHist((prev) => prev.slice(0, -1));
    setSelectedRel(null);
    setChecked({});
    setPreview(null);
    setQuery('');
    setLevels((prev) => {
      if (h.idx >= prev.length - 1) {
        return prev.map((l, i) => (i === prev.length - 1 ? { ...l, cwd: h.cwd } : l));
      }
      return prev
        .slice(0, h.idx + 1)
        .map((l, i) => (i === h.idx ? { ...l, cwd: h.cwd } : l));
    });
  }

  function goUp() {
    if (cur.cwd !== '') {
      navigateTo(parentCwd(cur.cwd), false);
      return;
    }
    if (levels.length > 1) {
      setLevels((prev) => prev.slice(0, -1));
      setBackHist([]);
      setSelectedRel(null);
      setChecked({});
      setPreview(null);
      setLastExtract(null);
      setQuery('');
    }
  }

  function pushLevel(path: string, name: string) {
    setLevels((prev) => [...prev, { path, name, cwd: '' }]);
    setBackHist([]);
    setSelectedRel(null);
    setChecked({});
    setPreview(null);
    setLastExtract(null);
    setQuery('');
    setSortCol('name');
    setSortDesc(false);
    setPendingAction(null);
  }

  // ---- Extraction ----------------------------------------------------------
  async function extractSingle(entry: ChildEntry): Promise<ArchiveExtractResult | null> {
    const lv = levels[levels.length - 1];
    try {
      return await bridge.archive.extract(lv.path, [entry.archivePath || entry.rel], lv.password);
    } catch (e) {
      const msg = errorText(e);
      if (isPwError(msg)) {
        setPendingAction({ kind: 'entry', entry });
        setWrongPw(Boolean(lv.password));
        setPwOpen(true);
      } else {
        pushToast(
          'error',
          `${pick(lang, 'تعذّر استخراج العنصر', 'Could not extract the item')}: ${msg}`,
        );
      }
      return null;
    }
  }

  async function runExtract(entries: string[] | null): Promise<ArchiveExtractResult | null> {
    const lv = levels[levels.length - 1];
    setExtractBusy(true);
    try {
      const res = await bridge.archive.extract(lv.path, entries, lv.password);
      setExtractBusy(false);
      setLastExtract(res);
      pushToast(
        'success',
        pick(
          lang,
          `تم استخراج ${res.extracted} ملفًا إلى مجلد مؤقت`,
          `Extracted ${res.extracted} file(s) to a temp folder`,
        ),
      );
      return res;
    } catch (e) {
      setExtractBusy(false);
      const msg = errorText(e);
      if (isPwError(msg)) {
        setPendingAction(entries ? { kind: 'entries', entries } : { kind: 'all' });
        setWrongPw(Boolean(lv.password));
        setPwOpen(true);
      } else {
        pushToast(
          'error',
          `${pick(lang, 'تعذّر استخراج الأرشيف', 'Could not extract the archive')}: ${msg}`,
        );
      }
      return null;
    }
  }

  async function openEntry(entry: ChildEntry) {
    if (entry.isDir) {
      navigateTo(entry.rel);
      return;
    }
    const ext = extOf(entry.name);
    if (isArchiveName(entry.name)) {
      const res = await extractSingle(entry);
      if (!res) return;
      const relFile = res.files[0] ?? entry.rel;
      if (res.files.length === 0) {
        pushToast('error', pick(lang, 'لم يُستخرج أي ملف من الأرشيف الداخلي.', 'No file was extracted from the nested archive.'));
        return;
      }
      pushLevel(joinExtracted(res.destDir, relFile), entry.name);
      return;
    }
    const res = await extractSingle(entry);
    if (!res) return;
    if (res.files.length === 0) {
      pushToast('error', pick(lang, 'لم يُستخرج أي ملف (قد يكون مرفوضًا أو محميًا).', 'No file was extracted (rejected or protected).'));
      return;
    }
    const fullPath = joinExtracted(res.destDir, res.files[0]);
    if (isCadName(entry.name) || isCadName(fullPath)) {
      onOpenExtracted({ fullPath, name: entry.name, rel: entry.rel, ext });
      return;
    }
    if (isPreviewableExt(ext)) {
      setPreview({ fullPath, name: entry.name, ext, rel: entry.rel });
      return;
    }
    try {
      await bridge.platform.openExternal(fullPath);
      pushToast(
        'info',
        pick(lang, `فُتح «${entry.name}» في التطبيق الافتراضي`, `"${entry.name}" opened in the default app`),
      );
    } catch (e) {
      pushToast(
        'error',
        `${pick(lang, 'تعذّر فتح الملف', 'Could not open the file')} «${entry.name}»: ${errorText(e)}`,
      );
    }
  }

  function submitPassword() {
    const val = pwValue;
    if (!val) return;
    const lv = levels[levels.length - 1];
    const same = lv.password === val;
    setLevels((prev) =>
      prev.map((l, i) => (i === prev.length - 1 ? { ...l, password: val } : l)),
    );
    setPwOpen(false);
    setWrongPw(false);
    setPwValue('');
    if (same) setReloadTick((t) => t + 1);
  }

  // ---- Derived lists --------------------------------------------------------
  const listingEntries = listing?.entries ?? [];

  const list = useMemo<ChildEntry[]>(() => {
    if (!listing) return [];
    const base = query.trim()
      ? searchEntries(listing.entries, query)
      : buildChildren(listing.entries, cur.cwd);
    const dir = sortDesc ? -1 : 1;
    return base.sort((a, b) => {
      if (a.isDir !== b.isDir) return a.isDir ? -1 : 1;
      let cmp = 0;
      if (sortCol === 'name') {
        cmp = a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' });
      } else if (sortCol === 'size') {
        cmp = (a.isDir ? -1 : a.size) - (b.isDir ? -1 : b.size);
      } else if (sortCol === 'modified') {
        cmp = (a.modified ?? '').localeCompare(b.modified ?? '');
      } else {
        const ea = a.isDir ? '' : cleanExt(a.name);
        const eb = b.isDir ? '' : cleanExt(b.name);
        cmp = ea.localeCompare(eb) || a.name.localeCompare(b.name, undefined, { numeric: true });
      }
      return cmp * dir;
    });
  }, [listing, query, cur.cwd, sortCol, sortDesc]);

  const shown = list.slice(0, MAX_ROWS);
  const selectedEntry = useMemo(
    () => list.find((x) => x.rel === selectedRel) ?? null,
    [list, selectedRel],
  );
  const checkedList = useMemo(
    () => list.filter((x) => checked[x.rel]),
    [list, checked],
  );

  const locked = Boolean(error && isPwError(error) && !cur.password);
  const canBack = backHist.length > 0;
  const canUp = cur.cwd !== '' || levels.length > 1;

  function toggleSort(col: SortCol) {
    if (sortCol === col) setSortDesc((d) => !d);
    else {
      setSortCol(col);
      setSortDesc(false);
    }
  }

  function buildExtractEntries(chosen: ChildEntry[]): string[] {
    const out: string[] = [];
    for (const ch of chosen) {
      if (!ch.isDir) {
        out.push(ch.archivePath || ch.rel);
      } else {
        const prefix = `${ch.rel}/`;
        for (const en of listingEntries) {
          const rel = normRel(en.path);
          if (!en.isDir && rel.startsWith(prefix)) out.push(en.path);
        }
      }
    }
    return Array.from(new Set(out));
  }

  async function extractSelected() {
    const chosen = checkedList.length > 0 ? checkedList : selectedEntry ? [selectedEntry] : [];
    const entries = buildExtractEntries(chosen);
    if (entries.length === 0) {
      pushToast('info', pick(lang, 'لا توجد ملفات محددة للاستخراج.', 'No files selected to extract.'));
      return;
    }
    await runExtract(entries);
  }

  function handleKeyDown(e: ReactKeyboardEvent<HTMLDivElement>) {
    const key = e.key;
    const target = e.target as HTMLElement | null;
    if (key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      if (pwOpen) {
        setPwOpen(false);
        setPendingAction(null);
        return;
      }
      if (preview) {
        setPreview(null);
        return;
      }
      if (query) {
        setQuery('');
        return;
      }
      onClose();
      return;
    }
    const isRoot = e.target === rootRef.current;
    const inInput = Boolean(target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA'));
    if (inInput || !isRoot) return;
    if ((key === 'ArrowDown' || key === 'ArrowUp') && list.length > 0) {
      e.preventDefault();
      e.stopPropagation();
      const idx = list.findIndex((x) => x.rel === selectedRel);
      const next =
        idx < 0
          ? 0
          : Math.min(list.length - 1, Math.max(0, idx + (key === 'ArrowDown' ? 1 : -1)));
      setSelectedRel(list[next].rel);
      requestAnimationFrame(() => {
        document.getElementById(`arch-row-${next}`)?.scrollIntoView({ block: 'nearest' });
      });
      return;
    }
    if (key === 'Enter' && selectedEntry) {
      e.preventDefault();
      e.stopPropagation();
      void openEntry(selectedEntry);
    }
  }

  // ---- Breadcrumbs ----------------------------------------------------------
  const cwdSegs = cur.cwd ? cur.cwd.split('/') : [];

  const sortBtn = (col: SortCol, label: string) => {
    const activeSort = sortCol === col;
    return (
      <button
        type="button"
        className={`inline-flex items-center gap-0.5 font-label text-label-sm transition-colors ${
          activeSort ? 'text-secondary' : 'text-on-surface-variant hover:text-on-surface'
        }`}
        onClick={() => toggleSort(col)}
      >
        <span>{label}</span>
        {activeSort ? (
          <Icon name={sortDesc ? 'arrow_downward' : 'arrow_upward'} className="text-[13px]" />
        ) : null}
      </button>
    );
  };

  const toolBtn =
    'inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high hover:border-secondary font-label text-label-md transition-colors disabled:opacity-40 disabled:cursor-not-allowed whitespace-nowrap';

  const gridCols = 'grid-cols-[32px_minmax(0,1fr)_92px_132px_76px]';

  return (
    <div
      ref={rootRef}
      data-keyscope="archive"
      tabIndex={-1}
      onKeyDown={handleKeyDown}
      dir={lang === 'ar' ? 'rtl' : 'ltr'}
      className="fixed inset-0 z-[85] bg-surface/80 backdrop-blur-sm flex items-center justify-center p-gutter-md focus:outline-none"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={pick(lang, 'مستعرض الأرشيف', 'Archive Browser')}
        className={`w-[94vw] ${
          preview ? 'max-w-[1240px]' : 'max-w-5xl'
        } h-[88vh] rounded-md bg-surface-container border border-secondary overflow-hidden flex flex-col animate-surface-enter relative`}
      >
        {/* Header */}
        <div className="flex items-center justify-between gap-gutter-sm px-gutter-lg py-gutter-sm bg-surface-container-low border-b border-outline shrink-0">
          <div className="flex items-center gap-gutter-sm min-w-0">
            <Icon name="folder_zip" filled className="text-title-md text-warning shrink-0" />
            <div className="flex flex-col min-w-0">
              <span className="font-mono text-mono-md text-on-surface truncate" dir="auto" title={cur.path}>
                {cur.name}
              </span>
              <span className="font-label text-label-sm text-on-surface-variant">
                {pick(lang, 'مستعرض الأرشيف — استعراض داخلي آمن', 'Archive Browser — safe inner browsing')}
              </span>
            </div>
            {listing ? (
              <div className="hidden md:flex items-center gap-1.5 shrink-0">
                <span className="font-mono text-[10px] px-1.5 py-0.5 rounded-sm bg-secondary-container text-on-secondary-container uppercase" dir="ltr">
                  {listing.format}
                </span>
                <span className="font-mono text-[10px] px-1.5 py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface-variant" dir="ltr">
                  {listing.entries.length} {pick(lang, 'عنصر', 'entries')} · {formatBytes(listing.totalUncompressed)}
                </span>
                {listing.usingCli ? (
                  <span
                    className="font-mono text-[10px] px-1.5 py-0.5 rounded-sm bg-warning/15 border border-warning/50 text-warning"
                    dir="ltr"
                    title={pick(lang, 'استُخدمت أداة سطر أوامر للصيغ غير المدعومة أصليًا', 'CLI fallback tool used for non-native formats')}
                  >
                    CLI{listing.tool ? ` · ${listing.tool}` : ''}
                  </span>
                ) : null}
                {listing.encrypted || locked || wrongPw ? (
                  <span className="inline-flex items-center gap-0.5 font-label text-[10px] px-1.5 py-0.5 rounded-sm bg-warning/15 border border-warning/50 text-warning">
                    <Icon name="lock" className="text-[12px]" />
                    {pick(lang, 'محمي بكلمة مرور', 'Encrypted')}
                  </span>
                ) : null}
              </div>
            ) : null}
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              className="inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high hover:border-warning font-label text-label-sm transition-colors"
              title={pick(lang, 'إدخال / تغيير كلمة مرور الأرشيف', 'Enter / change archive password')}
              onClick={() => {
                setWrongPw(false);
                setPwOpen(true);
              }}
            >
              <Icon name="key" className="text-label-lg text-warning" />
              <span>{pick(lang, 'كلمة المرور', 'Password')}</span>
            </button>
            <button
              type="button"
              aria-label={pick(lang, 'إغلاق مستعرض الأرشيف', 'Close Archive Browser')}
              title={pick(lang, 'إغلاق (Esc)', 'Close (Esc)')}
              className="inline-flex items-center justify-center w-7 h-7 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-error hover:border-error transition-colors"
              onClick={onClose}
            >
              <Icon name="close" className="text-title-md" />
            </button>
          </div>
        </div>

        {/* Navigation + search */}
        <div className="flex flex-wrap items-center gap-gutter-sm px-gutter-lg py-gutter-xs bg-surface-container border-b border-outline shrink-0">
          <div className="flex items-center gap-1 shrink-0">
            <button
              type="button"
              disabled={!canBack}
              className="inline-flex items-center justify-center w-7 h-7 rounded-sm bg-surface-container-low border border-outline text-on-surface hover:border-secondary disabled:opacity-35 disabled:cursor-not-allowed transition-colors"
              title={pick(lang, 'رجوع', 'Back')}
              aria-label={pick(lang, 'رجوع', 'Back')}
              onClick={goBack}
            >
              <Icon name="arrow_back" className="text-label-lg rtl:rotate-180" />
            </button>
            <button
              type="button"
              disabled={!canUp}
              className="inline-flex items-center justify-center w-7 h-7 rounded-sm bg-surface-container-low border border-outline text-on-surface hover:border-secondary disabled:opacity-35 disabled:cursor-not-allowed transition-colors"
              title={pick(lang, 'مجلد أعلى / مستوى أعلى', 'Up / parent archive')}
              aria-label={pick(lang, 'أعلى', 'Up')}
              onClick={goUp}
            >
              <Icon name="arrow_upward" className="text-label-lg" />
            </button>
          </div>

          {/* Breadcrumbs */}
          <div className="flex items-center gap-0.5 min-w-0 flex-1 overflow-x-auto" aria-label={pick(lang, 'المسار داخل الأرشيف', 'Path inside archive')}>
            <button
              type="button"
              className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded-sm font-mono text-mono-sm whitespace-nowrap transition-colors ${
                cwdSegs.length === 0 ? 'text-secondary' : 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high'
              }`}
              onClick={() => navigateTo('')}
            >
              <Icon name="home" className="text-[14px]" />
              <span dir="auto">{cur.name}</span>
            </button>
            {cwdSegs.map((seg, i) => {
              const target = cwdSegs.slice(0, i + 1).join('/');
              const last = i === cwdSegs.length - 1;
              return (
                <span key={target} className="inline-flex items-center gap-0.5 min-w-0">
                  <Icon name="chevron_right" className="text-[14px] text-on-surface-variant rtl:rotate-180" />
                  <button
                    type="button"
                    className={`px-1.5 py-0.5 rounded-sm font-mono text-mono-sm whitespace-nowrap max-w-[12rem] truncate transition-colors ${
                      last ? 'text-secondary' : 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high'
                    }`}
                    dir="auto"
                    onClick={() => {
                      if (!last) navigateTo(target);
                    }}
                  >
                    {seg}
                  </button>
                </span>
              );
            })}
          </div>

          {/* Live inner search */}
          <div className="relative flex items-center shrink-0 w-52 sm:w-64">
            <Icon name="search" className="absolute start-2 text-label-lg text-on-surface-variant pointer-events-none" />
            <input
              type="text"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setSelectedRel(null);
              }}
              placeholder={pick(lang, 'بحث داخل الأرشيف كله…', 'Search the whole archive…')}
              aria-label={pick(lang, 'بحث داخل الأرشيف', 'Search inside archive')}
              className="w-full h-7 ps-7 pe-7 rounded-sm bg-surface border border-outline text-on-surface font-body text-body-md placeholder:text-on-surface-variant/60 focus:border-secondary"
            />
            {query ? (
              <button
                type="button"
                aria-label={pick(lang, 'مسح البحث', 'Clear search')}
                className="absolute end-1.5 text-on-surface-variant hover:text-on-surface"
                onClick={() => setQuery('')}
              >
                <Icon name="close" className="text-label-lg" />
              </button>
            ) : null}
          </div>
        </div>

        {/* Body: table + inline preview drawer */}
        <div className="flex-1 min-h-0 flex">
          <div className="flex-1 min-w-0 flex flex-col min-h-0">
            {/* Table header */}
            <div className={`grid ${gridCols} items-center gap-gutter-xs px-gutter-lg py-1.5 bg-surface-container-high border-b border-outline shrink-0`}>
              <span />
              <span>{sortBtn('name', pick(lang, 'الاسم', 'Name'))}</span>
              <span className="text-end">{sortBtn('size', pick(lang, 'الحجم', 'Size'))}</span>
              <span>{sortBtn('modified', pick(lang, 'التعديل', 'Modified'))}</span>
              <span>{sortBtn('type', pick(lang, 'النوع', 'Type'))}</span>
            </div>

            {/* Table content */}
            <div className="flex-1 min-h-0 overflow-auto bg-surface">
              {loading ? (
                <div className="h-full min-h-[180px] flex flex-col items-center justify-center gap-gutter-sm font-body text-body-md text-on-surface-variant">
                  <span className="w-5 h-5 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
                  {pick(lang, 'جارٍ قراءة فهرس الأرشيف…', 'Reading archive index…')}
                </div>
              ) : locked ? (
                <div className="h-full min-h-[200px] flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg text-center">
                  <Icon name="lock" className="text-4xl text-warning" />
                  <span className="font-label text-label-md text-on-surface">
                    {pick(lang, 'هذا الأرشيف محمي بكلمة مرور', 'This archive is password protected')}
                  </span>
                  <span className="font-body text-body-md text-on-surface-variant max-w-md" dir="auto">
                    {error}
                  </span>
                  <button
                    type="button"
                    className="inline-flex items-center gap-gutter-xs px-gutter-lg py-1.5 rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors"
                    onClick={() => {
                      setWrongPw(false);
                      setPwOpen(true);
                    }}
                  >
                    <Icon name="key" className="text-label-lg" />
                    {pick(lang, 'إدخال كلمة المرور', 'Enter password')}
                  </button>
                </div>
              ) : error ? (
                <div className="h-full min-h-[200px] flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg text-center">
                  <Icon name="error" className="text-4xl text-error" />
                  <span className="font-body text-body-md text-error break-words max-w-lg" dir="auto">
                    {error}
                  </span>
                  <button
                    type="button"
                    className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors"
                    onClick={() => setReloadTick((t) => t + 1)}
                  >
                    <Icon name="refresh" className="text-label-lg text-secondary" />
                    {pick(lang, 'إعادة المحاولة', 'Retry')}
                  </button>
                </div>
              ) : list.length === 0 ? (
                <div className="h-full min-h-[180px] flex flex-col items-center justify-center gap-gutter-xs font-body text-body-md text-on-surface-variant">
                  <Icon name="inventory_2" className="text-4xl text-on-surface-variant/50" />
                  {query.trim()
                    ? pick(lang, 'لا نتائج داخل الأرشيف لهذا البحث.', 'No archive entries match this search.')
                    : pick(lang, 'هذا المجلد فارغ داخل الأرشيف.', 'This folder is empty in the archive.')}
                </div>
              ) : (
                <>
                  {shown.map((entry, idx) => {
                    const isSel = selectedRel === entry.rel;
                    const isChecked = Boolean(checked[entry.rel]);
                    const ext = entry.isDir ? '' : cleanExt(entry.name);
                    return (
                      <div
                        key={entry.rel}
                        id={`arch-row-${idx}`}
                        className={`grid ${gridCols} items-center gap-gutter-xs px-gutter-lg py-1.5 border-b border-outline/30 cursor-pointer transition-colors ${
                          isSel ? 'bg-secondary-container/40' : 'hover:bg-surface-container-low'
                        }`}
                        onClick={() => setSelectedRel(entry.rel)}
                        onDoubleClick={() => void openEntry(entry)}
                      >
                        <span
                          className="flex items-center justify-center"
                          onClick={(e) => e.stopPropagation()}
                          onDoubleClick={(e) => e.stopPropagation()}
                        >
                          <input
                            type="checkbox"
                            checked={isChecked}
                            aria-label={pick(lang, `تحديد ${entry.name}`, `Select ${entry.name}`)}
                            className="accent-[rgb(var(--color-secondary))] cursor-pointer"
                            onChange={(e) =>
                              setChecked((prev) => {
                                const next = { ...prev };
                                if (e.target.checked) next[entry.rel] = true;
                                else delete next[entry.rel];
                                return next;
                              })
                            }
                          />
                        </span>
                        <span className="flex items-center gap-gutter-xs min-w-0">
                          <Icon
                            name={childIcon(entry)}
                            filled={entry.isDir}
                            className={`text-title-md shrink-0 ${childIconClass(entry)}`}
                          />
                          <span className="flex flex-col min-w-0">
                            <span className="font-body text-body-md text-on-surface truncate" dir="auto" title={entry.name}>
                              {entry.name}
                              {entry.isDir ? '/' : ''}
                            </span>
                            {query.trim() ? (
                              <span className="font-mono text-[10px] text-on-surface-variant truncate" dir="ltr" title={entry.rel}>
                                {entry.rel}
                              </span>
                            ) : null}
                          </span>
                          {entry.encrypted ? (
                            <Icon name="lock" className="text-[14px] text-warning shrink-0" />
                          ) : null}
                        </span>
                        <span className="font-mono text-mono-sm text-on-surface-variant text-end tnum" dir="ltr">
                          {entry.isDir ? '—' : formatBytes(entry.size)}
                        </span>
                        <span className="font-mono text-mono-sm text-on-surface-variant tnum truncate" dir="ltr">
                          {entry.modified ? formatStampDateTime(entry.modified) : '—'}
                        </span>
                        <span className="font-label text-label-sm text-on-surface-variant truncate" dir="auto">
                          {entry.isDir
                            ? pick(lang, 'مجلد', 'Folder')
                            : ext
                              ? extTypeLabel(ext, lang)
                              : pick(lang, 'ملف', 'File')}
                        </span>
                      </div>
                    );
                  })}
                  {list.length > MAX_ROWS ? (
                    <div className="px-gutter-lg py-2 text-center font-label text-label-sm text-on-surface-variant">
                      {pick(
                        lang,
                        `يُعرض أول ${MAX_ROWS} عنصر من أصل ${list.length} — استخدم البحث لتضييق النتائج.`,
                        `Showing the first ${MAX_ROWS} of ${list.length} entries — use search to narrow the results.`,
                      )}
                    </div>
                  ) : null}
                </>
              )}
            </div>

            {/* Extraction result banner */}
            {lastExtract ? (
              <div className="flex flex-wrap items-center justify-between gap-gutter-sm px-gutter-lg py-1.5 bg-success/10 border-t border-success/40 shrink-0">
                <div className="flex items-center gap-gutter-sm min-w-0">
                  <Icon name="check_circle" filled className="text-label-lg text-success shrink-0" />
                  <span className="font-label text-label-sm text-on-surface">
                    {pick(
                      lang,
                      `تم استخراج ${lastExtract.extracted} ملفًا إلى مجلد مؤقت${lastExtract.skipped > 0 ? ` (تم تخطي ${lastExtract.skipped})` : ''}`,
                      `Extracted ${lastExtract.extracted} file(s) to a temp folder${lastExtract.skipped > 0 ? ` (${lastExtract.skipped} skipped)` : ''}`,
                    )}
                  </span>
                  <span className="font-mono text-[10px] text-on-surface-variant truncate hidden lg:inline" dir="ltr" title={lastExtract.destDir}>
                    {lastExtract.destDir}
                  </span>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    className="inline-flex items-center gap-1 px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary font-label text-label-sm transition-colors"
                    onClick={() => {
                      void bridge.platform.openExternal(lastExtract.destDir).catch((e) => {
                        pushToast('error', `${pick(lang, 'تعذّر فتح المجلد', 'Could not open the folder')}: ${errorText(e)}`);
                      });
                    }}
                  >
                    <Icon name="folder_open" className="text-[15px] text-secondary" />
                    {pick(lang, 'فتح المجلد', 'Open Folder')}
                  </button>
                  <button
                    type="button"
                    aria-label={pick(lang, 'إخفاء', 'Dismiss')}
                    className="text-on-surface-variant hover:text-on-surface"
                    onClick={() => setLastExtract(null)}
                  >
                    <Icon name="close" className="text-label-lg" />
                  </button>
                </div>
              </div>
            ) : null}

            {/* Footer actions */}
            <div className="flex flex-wrap items-center justify-between gap-gutter-sm px-gutter-lg py-gutter-sm bg-surface-container-low border-t border-outline shrink-0">
              <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
                {list.length} {pick(lang, 'عنصر', 'items')}
                {checkedList.length > 0 ? ` · ${checkedList.length} ${pick(lang, 'محدد', 'selected')}` : ''}
                {cur.cwd ? ` · /${cur.cwd}` : ''}
              </span>
              <div className="flex flex-wrap items-center gap-gutter-xs">
                <button
                  type="button"
                  className={toolBtn}
                  disabled={!selectedEntry}
                  title={pick(lang, 'فتح العنصر المحدد (Enter / نقر مزدوج)', 'Open the selected item (Enter / double-click)')}
                  onClick={() => {
                    if (selectedEntry) void openEntry(selectedEntry);
                  }}
                >
                  <Icon name="open_in_new" className="text-label-lg text-secondary" />
                  <span>{pick(lang, 'فتح', 'Open')}</span>
                </button>
                <button
                  type="button"
                  className={toolBtn}
                  disabled={extractBusy || (checkedList.length === 0 && !selectedEntry)}
                  onClick={() => void extractSelected()}
                >
                  {extractBusy ? (
                    <span className="w-3 h-3 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
                  ) : (
                    <Icon name="unarchive" className="text-label-lg text-secondary" />
                  )}
                  <span>
                    {pick(lang, 'استخراج المحدد', 'Extract Selected')}
                    {checkedList.length > 0 ? ` (${checkedList.length})` : ''}
                  </span>
                </button>
                <button
                  type="button"
                  className={`${toolBtn} !bg-primary !text-on-primary !border-primary hover:!bg-primary-container hover:!text-on-primary-container`}
                  disabled={extractBusy || !listing}
                  onClick={() => void runExtract(null)}
                >
                  <Icon name="folder_zip" className="text-label-lg" />
                  <span>{pick(lang, 'استخراج الكل', 'Extract All')}</span>
                </button>
              </div>
            </div>
          </div>

          {/* Inline preview drawer */}
          {preview ? (
            <aside className="w-[380px] xl:w-[420px] shrink-0 min-h-0 border-s border-outline bg-surface-container flex flex-col overflow-hidden">
              <div className="flex items-center justify-between gap-gutter-sm px-gutter-md py-1.5 bg-surface-container-low border-b border-outline shrink-0">
                <div className="flex flex-col min-w-0">
                  <span className="font-mono text-mono-sm text-on-surface truncate" dir="auto" title={preview.name}>
                    {preview.name}
                  </span>
                  <span className="font-mono text-[10px] text-on-surface-variant truncate" dir="ltr" title={preview.rel}>
                    /{preview.rel}
                  </span>
                </div>
                <button
                  type="button"
                  aria-label={pick(lang, 'إغلاق المعاينة', 'Close preview')}
                  title={pick(lang, 'إغلاق المعاينة', 'Close preview')}
                  className="inline-flex items-center justify-center w-7 h-7 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-error hover:border-error transition-colors shrink-0"
                  onClick={() => setPreview(null)}
                >
                  <Icon name="close" className="text-title-md" />
                </button>
              </div>
              <div className="flex-1 min-h-0 overflow-auto p-gutter-sm">
                <PreviewFileByExt
                  path={preview.fullPath}
                  name={preview.name}
                  ext={preview.ext}
                  lang={lang}
                  compact
                  onArchiveOpen={(p, n) => {
                    setPreview(null);
                    pushLevel(p, n);
                  }}
                  onDwg={(p, n) => {
                    setPreview(null);
                    onOpenExtracted({ fullPath: p, name: n, rel: preview.rel, ext: preview.ext });
                  }}
                  onOpenExternal={(p, n) => {
                    void bridge.platform.openExternal(p).then(
                      () => pushToast('info', pick(lang, `فُتح «${n}» في التطبيق الافتراضي`, `"${n}" opened in the default app`)),
                      (e) => pushToast('error', `${pick(lang, 'تعذّر فتح الملف', 'Could not open the file')}: ${errorText(e)}`),
                    );
                  }}
                />
              </div>
            </aside>
          ) : null}
        </div>

        {/* Password prompt */}
        {pwOpen ? (
          <div
            className="absolute inset-0 z-10 bg-black/60 backdrop-blur-[2px] flex items-center justify-center p-gutter-md"
            onMouseDown={(e) => {
              if (e.target === e.currentTarget) {
                setPwOpen(false);
                setPendingAction(null);
              }
            }}
          >
            <form
              className="w-full max-w-sm rounded-md bg-surface-container border border-secondary p-gutter-lg flex flex-col gap-gutter-md animate-surface-enter"
              onSubmit={(e) => {
                e.preventDefault();
                submitPassword();
              }}
            >
              <div className="flex items-center gap-gutter-sm">
                <span className="inline-flex items-center justify-center w-9 h-9 rounded-full bg-warning/15 border border-warning/50 text-warning shrink-0">
                  <Icon name="lock" className="text-title-md" />
                </span>
                <div className="flex flex-col min-w-0">
                  <span className="font-label text-label-lg text-on-surface">
                    {pick(lang, 'كلمة مرور الأرشيف', 'Archive password')}
                  </span>
                  <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="auto">
                    {cur.name}
                  </span>
                </div>
              </div>
              <input
                ref={pwInputRef}
                type="password"
                value={pwValue}
                onChange={(e) => setPwValue(e.target.value)}
                placeholder={pick(lang, 'أدخل كلمة المرور…', 'Enter password…')}
                aria-label={pick(lang, 'كلمة مرور الأرشيف', 'Archive password')}
                autoComplete="off"
                dir="ltr"
                className={`w-full h-9 px-3 rounded-sm bg-surface border text-on-surface font-mono text-mono-md focus:outline-none ${
                  wrongPw ? 'border-error focus:border-error' : 'border-outline focus:border-secondary'
                }`}
              />
              {wrongPw ? (
                <span className="font-body text-body-md text-error flex items-center gap-1" dir="auto">
                  <Icon name="error" className="text-label-lg" />
                  {pick(lang, 'كلمة المرور غير صحيحة — حاول مرة أخرى.', 'Wrong password — please try again.')}
                </span>
              ) : (
                <span className="font-body text-label-sm text-on-surface-variant">
                  {pick(
                    lang,
                    'الأرشيفات المشفّرة تتطلب كلمة المرور الصحيحة للاستعراض والاستخراج.',
                    'Encrypted archives require the correct password to list and extract.',
                  )}
                </span>
              )}
              <div className="flex items-center justify-end gap-gutter-sm">
                <button
                  type="button"
                  className="px-gutter-md py-1.5 rounded-sm bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors"
                  onClick={() => {
                    setPwOpen(false);
                    setPendingAction(null);
                    setPwValue('');
                  }}
                >
                  {pick(lang, 'إلغاء', 'Cancel')}
                </button>
                <button
                  type="submit"
                  disabled={!pwValue}
                  className="inline-flex items-center gap-gutter-xs px-gutter-lg py-1.5 rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors disabled:opacity-40"
                >
                  <Icon name="lock_open" className="text-label-lg" />
                  {pick(lang, 'تأكيد', 'Unlock')}
                </button>
              </div>
            </form>
          </div>
        ) : null}
      </div>
    </div>
  );
}
