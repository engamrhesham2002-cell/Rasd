// Phase 6 — Selective Backup & Smart Import.
// Two-tab full-screen surface:
//  * Export: project/file tree with 3-state checkboxes, metadata options, optional
//    password when the database is locked, live progress, safe cancel and the
//    resulting archive path with reveal.
//  * Import: archive picker (previous exports + native file picker), Zip-Slip
//    guarded inspection, 3-state tree with new/identical/different/newer badges,
//    smart-merge / merge / overwrite / into-existing modes, live progress and a
//    result summary. The backend rescans imported projects in the background.
// No client-side file lists are fabricated: every tree comes from Rust.

import { useEffect, useMemo, useRef, useState } from 'react';
import { bridge, isTauri } from '../../lib/bridge';
import { formatBytes, formatInt } from '../../lib/format';
import { dirFor, pick } from '../../lib/i18n';
import type {
  ExportResult,
  ExportSelection,
  ExportTree,
  ExportTreeProject,
  ImportInspection,
  ImportProjectInfo,
  ImportResult,
  ImportSelection,
  SyncExportOptions,
  SyncProgressPayload,
} from '../../lib/types';
import type { SyncRequest, SyncTab } from '../../stores/phase6Store';
import { useAppStore } from '../../stores/app';
import { useProjectsStore } from '../../stores/projectsStore';
import { Icon } from '../../components/Icon';

type Tri = 'on' | 'off' | 'mixed';

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function newJobId(prefix: string): string {
  const rnd = Math.random().toString(36).slice(2, 10);
  return `${prefix}-${Date.now().toString(36)}-${rnd}`;
}

function triOf(selected: number, total: number): Tri {
  if (total <= 0 || selected <= 0) return 'off';
  return selected >= total ? 'on' : 'mixed';
}

const selectClass =
  'w-full rounded bg-surface border border-outline px-gutter-sm py-1 font-body text-label-md text-on-surface focus:border-secondary focus:outline-none disabled:opacity-50';

function TriCheckbox({
  state,
  onChange,
  disabled,
  label,
}: {
  state: Tri;
  onChange: () => void;
  disabled?: boolean;
  label: string;
}) {
  const ref = useRef<HTMLInputElement | null>(null);
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = state === 'mixed';
  }, [state]);
  return (
    <input
      ref={ref}
      type="checkbox"
      checked={state === 'on'}
      disabled={disabled}
      onChange={onChange}
      aria-label={label}
      className="w-4 h-4 shrink-0 rounded-sm bg-surface border-outline-variant text-primary focus:ring-secondary disabled:opacity-50"
    />
  );
}

function CheckRow({
  checked,
  onChange,
  label,
  disabled,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <label className="inline-flex items-center gap-gutter-sm cursor-pointer min-w-0">
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
        className="w-4 h-4 rounded-sm bg-surface border-outline-variant text-primary focus:ring-secondary disabled:opacity-50"
      />
      <span className={`font-body text-label-md ${disabled ? 'text-on-surface-variant/50' : 'text-on-surface'}`}>{label}</span>
    </label>
  );
}

function ProgressCard({
  progress,
  onCancel,
  cancelling,
  lang,
}: {
  progress: SyncProgressPayload | null;
  onCancel: () => void;
  cancelling: boolean;
  lang: 'ar' | 'en';
}) {
  const percent = progress ? Math.max(0, Math.min(100, Math.round(progress.percent))) : 0;
  return (
    <div className="rounded-md bg-surface-container-low border border-secondary p-gutter-md flex flex-col gap-gutter-sm">
      <div className="flex items-center justify-between gap-gutter-sm">
        <span className="inline-flex items-center gap-gutter-xs font-label text-label-md text-secondary">
          <Icon name="progress_activity" className="text-title-md animate-spin" />
          {progress ? progress.phase : pick(lang, 'جارٍ التحضير…', 'Preparing…')}
        </span>
        <span className="font-mono text-mono-sm text-on-surface tabular-nums">{percent}%</span>
      </div>
      <div
        className="h-1.5 rounded-full bg-surface border border-outline overflow-hidden"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
      >
        <div className="h-full bg-secondary transition-[width] duration-150" style={{ width: `${percent}%` }} />
      </div>
      <div className="flex items-center justify-between gap-gutter-sm min-w-0">
        <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr">
          {progress?.file || '—'}
        </span>
        <span className="font-mono text-mono-sm text-on-surface-variant tabular-nums shrink-0" dir="ltr">
          {progress ? `${formatInt(progress.current)} / ${formatInt(progress.total)}` : ''}
        </span>
      </div>
      <button
        type="button"
        disabled={cancelling}
        onClick={onCancel}
        className="self-start inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-error font-label text-label-sm disabled:opacity-50"
      >
        <Icon name="cancel" className="text-label-lg" />
        {cancelling ? pick(lang, 'جارٍ الإلغاء…', 'Cancelling…') : pick(lang, 'إلغاء آمن', 'Safe cancel')}
      </button>
    </div>
  );
}

function ResultCard({
  title,
  lines,
  path,
  lang,
  onReveal,
  onReset,
}: {
  title: string;
  lines: string[];
  path?: string | null;
  lang: 'ar' | 'en';
  onReveal?: () => void;
  onReset: () => void;
}) {
  return (
    <div className="rounded-md bg-surface-container-low border border-secondary p-gutter-md flex flex-col gap-gutter-sm">
      <div className="flex items-center gap-gutter-xs">
        <Icon name="check_circle" className="text-title-md text-secondary" filled />
        <span className="font-label text-label-md text-on-surface">{title}</span>
      </div>
      <div className="font-mono text-mono-sm text-on-surface-variant flex flex-col gap-1" dir="ltr">
        {lines.map((line) => (
          <span key={line}>{line}</span>
        ))}
      </div>
      {path ? (
        <span className="font-mono text-mono-sm text-secondary break-all" dir="ltr">
          {path}
        </span>
      ) : null}
      <div className="flex items-center gap-gutter-sm">
        {path && onReveal ? (
          <button
            type="button"
            onClick={onReveal}
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-outline text-on-surface hover:border-primary font-label text-label-sm"
          >
            <Icon name="folder_open" className="text-label-lg text-primary" />
            {pick(lang, 'إظهار في المستكشف', 'Reveal in Explorer')}
          </button>
        ) : null}
        <button
          type="button"
          onClick={onReset}
          className="px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-sm"
        >
          {pick(lang, 'بدء عملية أخرى', 'Start another')}
        </button>
      </div>
    </div>
  );
}

export interface SyncModalProps {
  request: SyncRequest;
  onClose: () => void;
}

export function SyncModal({ request, onClose }: SyncModalProps) {
  const lang = useAppStore((s) => s.lang);
  const pushToast = useAppStore((s) => s.pushToast);
  const localProjects = useProjectsStore((s) => s.projects);
  const desktopOnly = !isTauri();

  const [tab, setTab] = useState<SyncTab>(request.tab);

  // Shared job state.
  const jobRef = useRef<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState<SyncProgressPayload | null>(null);
  const [cancelling, setCancelling] = useState(false);

  // Export state.
  const [exportTree, setExportTree] = useState<ExportTree | null>(null);
  const [exportLoading, setExportLoading] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exportScope, setExportScope] = useState<'all' | 'focused'>(request.project ? 'focused' : 'all');
  const [exportSel, setExportSel] = useState<Record<string, string[]>>({});
  const [exportOpts, setExportOpts] = useState<SyncExportOptions>({
    includeTags: true,
    includeFavorites: true,
    includeSpecialties: true,
    includeRelations: true,
  });
  const [password, setPassword] = useState('');
  const [exportResult, setExportResult] = useState<ExportResult | null>(null);

  // Import state.
  const [exports, setExports] = useState<string[]>([]);
  const [zipPath, setZipPath] = useState<string>('');
  const [inspection, setInspection] = useState<ImportInspection | null>(null);
  const [inspectLoading, setInspectLoading] = useState(false);
  const [inspectError, setInspectError] = useState<string | null>(null);
  const [importSel, setImportSel] = useState<Record<string, { files: string[]; meta: boolean }>>({});
  const [importMode, setImportMode] = useState('smart_merge');
  const [targetProject, setTargetProject] = useState('');
  const [importResult, setImportResult] = useState<ImportResult | null>(null);

  useEffect(() => {
    setTab(request.tab);
  }, [request.tab]);

  // Live progress filtered to the active job.
  useEffect(() => {
    let disposed = false;
    let dispose: (() => void) | undefined;
    void bridge.onSyncProgress((payload: SyncProgressPayload) => {
      if (disposed) return;
      if (jobRef.current && payload.jobId === jobRef.current) setProgress(payload);
    }).then((fn) => {
      if (disposed) fn();
      else dispose = fn;
    });
    return () => {
      disposed = true;
      if (dispose) dispose();
    };
  }, []);

  const loadExportTree = async (scope: 'all' | 'focused') => {
    if (desktopOnly) return;
    setExportLoading(true);
    setExportError(null);
    setExportResult(null);
    try {
      const tree = await bridge.sync.exportTree(scope === 'focused' ? request.project : null);
      setExportTree(tree);
      const next: Record<string, string[]> = {};
      for (const p of tree.projects) next[p.project] = p.files.map((f) => f.rel);
      setExportSel(next);
    } catch (e) {
      setExportError(errorText(e));
      setExportTree(null);
      setExportSel({});
    } finally {
      setExportLoading(false);
    }
  };

  useEffect(() => {
    if (tab !== 'export' || desktopOnly) return;
    void loadExportTree(exportScope);
    // Reloading is explicit: `request.project` and desktop capability define the scope.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, exportScope, request.project, desktopOnly]);

  const loadExports = async () => {
    if (desktopOnly) return;
    try {
      const list = await bridge.sync.listExports();
      setExports(list);
      setZipPath((prev) => prev || list[0] || '');
    } catch (e) {
      pushToast('error', errorText(e));
    }
  };

  useEffect(() => {
    if (tab !== 'import' || desktopOnly) return;
    void loadExports();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, desktopOnly]);

  const inspect = async (path: string) => {
    const trimmed = path.trim();
    if (!trimmed) return;
    setInspectLoading(true);
    setInspectError(null);
    setImportResult(null);
    setInspection(null);
    try {
      const next = await bridge.sync.inspectZip(trimmed);
      setInspection(next);
      const sel: Record<string, { files: string[]; meta: boolean }> = {};
      for (const p of next.projects) {
        sel[p.project] = {
          files: p.files.filter((f) => f.status !== 'identical').map((f) => f.rel),
          meta: p.hasMetadata,
        };
      }
      setImportSel(sel);
    } catch (e) {
      setInspectError(errorText(e));
    } finally {
      setInspectLoading(false);
    }
  };

  const pickZip = async () => {
    try {
      const picked = await bridge.platform.pickFile(
        pick(lang, 'اختر أرشيف نسخة احتياطية', 'Choose a backup archive'),
        'ZIP',
        'zip',
      );
      if (!picked) return;
      setZipPath(picked);
      await inspect(picked);
    } catch (e) {
      pushToast('error', errorText(e));
    }
  };

  // --- export helpers -----------------------------------------------------
  const exportCounts = useMemo(() => {
    const map: Record<string, { selected: number; total: number }> = {};
    for (const p of exportTree?.projects ?? []) {
      map[p.project] = {
        selected: exportSel[p.project]?.length ?? 0,
        total: p.files.length,
      };
    }
    return map;
  }, [exportTree, exportSel]);

  const exportSelectedCount = useMemo(
    () => Object.values(exportCounts).reduce((acc, c) => acc + c.selected, 0),
    [exportCounts],
  );

  const toggleProject = (p: ExportTreeProject) => {
    setExportSel((prev) => {
      const current = prev[p.project] ?? [];
      const all = current.length >= p.files.length;
      return { ...prev, [p.project]: all ? [] : p.files.map((f) => f.rel) };
    });
  };

  const toggleFile = (project: string, rel: string) => {
    setExportSel((prev) => {
      const current = new Set(prev[project] ?? []);
      if (current.has(rel)) current.delete(rel);
      else current.add(rel);
      return { ...prev, [project]: Array.from(current) };
    });
  };

  const runExport = async () => {
    if (busy) return;
    if (exportSelectedCount === 0) {
      pushToast('warning', pick(lang, 'اختر ملفًا واحدًا على الأقل.', 'Select at least one file.'));
      return;
    }
    if (exportTree?.locked && !password) {
      pushToast('warning', pick(lang, 'قاعدة البيانات مقفلة — أدخل كلمة المرور.', 'The database is locked — enter the password.'));
      return;
    }
    const selection: ExportSelection = {
      projects: Object.entries(exportSel)
        .map(([project, files]) => ({ project, files }))
        .filter((p) => p.files.length > 0),
    };
    const jobId = newJobId('export');
    jobRef.current = jobId;
    setBusy(true);
    setCancelling(false);
    setProgress(null);
    setExportResult(null);
    try {
      const result = await bridge.sync.export(jobId, selection, exportOpts, exportTree?.locked ? password : null);
      setExportResult(result);
      pushToast(
        'success',
        pick(
          lang,
          `اكتملت النسخة الاحتياطية: ${formatInt(result.fileCount)} ملف في ${formatInt(result.projectCount)} مشروع.`,
          `Backup complete: ${formatInt(result.fileCount)} files across ${formatInt(result.projectCount)} projects.`,
        ),
      );
    } catch (e) {
      const message = errorText(e);
      if (message.toLowerCase().includes('cancel')) {
        pushToast('info', pick(lang, 'أُلغيت العملية — لم تُكتب أي نسخة جزئية.', 'Cancelled — no partial archive was kept.'));
      } else {
        pushToast('error', message);
        setExportError(message);
      }
    } finally {
      jobRef.current = null;
      setBusy(false);
      setCancelling(false);
      setProgress(null);
    }
  };

  const cancelJob = async () => {
    const jobId = jobRef.current;
    if (!jobId || cancelling) return;
    setCancelling(true);
    try {
      await bridge.sync.cancel(jobId);
    } catch (e) {
      pushToast('error', errorText(e));
    }
  };

  // --- import helpers -----------------------------------------------------
  const importCounts = useMemo(() => {
    const map: Record<string, { selected: number; total: number }> = {};
    for (const p of inspection?.projects ?? []) {
      map[p.project] = { selected: importSel[p.project]?.files.length ?? 0, total: p.files.length };
    }
    return map;
  }, [inspection, importSel]);

  const importSelectedCount = useMemo(
    () => Object.values(importCounts).reduce((acc, c) => acc + c.selected, 0),
    [importCounts],
  );

  const toggleImportProject = (p: ImportProjectInfo) => {
    setImportSel((prev) => {
      const current = prev[p.project]?.files ?? [];
      const all = current.length >= p.files.length;
      return {
        ...prev,
        [p.project]: {
          files: all ? [] : p.files.map((f) => f.rel),
          meta: prev[p.project]?.meta ?? p.hasMetadata,
        },
      };
    });
  };

  const toggleImportFile = (project: string, rel: string) => {
    setImportSel((prev) => {
      const entry = prev[project] ?? { files: [], meta: false };
      const files = new Set(entry.files);
      if (files.has(rel)) files.delete(rel);
      else files.add(rel);
      return { ...prev, [project]: { ...entry, files: Array.from(files) } };
    });
  };

  const toggleMeta = (project: string, value: boolean) => {
    setImportSel((prev) => ({
      ...prev,
      [project]: { files: prev[project]?.files ?? [], meta: value },
    }));
  };

  const runImport = async () => {
    if (busy) return;
    if (!inspection) {
      pushToast('warning', pick(lang, 'افحص الأرشيف أولًا.', 'Inspect an archive first.'));
      return;
    }
    if (importSelectedCount === 0) {
      pushToast('warning', pick(lang, 'اختر ملفًا واحدًا على الأقل.', 'Select at least one file.'));
      return;
    }
    if (importMode === 'into_existing' && !targetProject.trim()) {
      pushToast('warning', pick(lang, 'أدخل اسم المشروع الهدف.', 'Enter the target project name.'));
      return;
    }
    const selection: ImportSelection = {
      projects: Object.entries(importSel)
        .map(([project, entry]) => ({
          project,
          files: entry.files,
          includeMetadata: entry.meta,
        }))
        .filter((p) => p.files.length > 0),
    };
    const jobId = newJobId('import');
    jobRef.current = jobId;
    setBusy(true);
    setCancelling(false);
    setProgress(null);
    setImportResult(null);
    try {
      const result = await bridge.sync.import(jobId, zipPath, selection, {
        mode: importMode,
        targetProject: importMode === 'into_existing' ? targetProject.trim() : null,
      });
      setImportResult(result);
      pushToast(
        'success',
        pick(
          lang,
          `اكتمل الاستيراد: ${formatInt(result.imported)} جديد · ${formatInt(result.updated)} محدّث · ${formatInt(result.skipped)} متجاوَز.`,
          `Import complete: ${formatInt(result.imported)} new · ${formatInt(result.updated)} updated · ${formatInt(result.skipped)} skipped.`,
        ),
      );
    } catch (e) {
      const message = errorText(e);
      if (message.toLowerCase().includes('cancel')) {
        pushToast('info', pick(lang, 'أُلغي الاستيراد — لم تُكتب ملفات جزئية.', 'Import cancelled — no partial files were written.'));
      } else {
        pushToast('error', message);
        setInspectError(message);
      }
    } finally {
      jobRef.current = null;
      setBusy(false);
      setCancelling(false);
      setProgress(null);
    }
  };

  const statusBadge = (status: string): { label: string; className: string } => {
    switch (status) {
      case 'new':
        return { label: pick(lang, 'جديد', 'new'), className: 'bg-secondary-container text-on-secondary-container' };
      case 'identical':
        return { label: pick(lang, 'مطابق', 'identical'), className: 'bg-surface-container-high text-on-surface-variant' };
      case 'different':
        return { label: pick(lang, 'مختلف', 'different'), className: 'bg-warning/20 text-warning' };
      case 'newer_archive':
        return { label: pick(lang, 'أحدث في الأرشيف', 'newer in archive'), className: 'bg-primary-container text-on-primary-container' };
      case 'newer_local':
        return { label: pick(lang, 'أحدث محليًا', 'newer locally'), className: 'bg-error-container text-on-error-container' };
      default:
        return { label: status, className: 'bg-surface-container-high text-on-surface-variant' };
    }
  };

  const tabButton = (id: SyncTab, icon: string, label: string) => (
    <button
      key={id}
      type="button"
      disabled={busy}
      onClick={() => setTab(id)}
      aria-pressed={tab === id}
      className={
        tab === id
          ? 'inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-secondary-container text-on-secondary-container font-label text-label-md disabled:opacity-50'
          : 'inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm text-on-surface-variant hover:text-on-surface font-label text-label-md disabled:opacity-50'
      }
    >
      <Icon name={icon} className="text-title-md" />
      {label}
    </button>
  );

  return (
    <div
      dir={dirFor(lang)}
      className="fixed inset-0 z-[85] bg-surface/80 backdrop-blur-sm flex items-center justify-center p-gutter-lg"
      role="dialog"
      aria-modal="true"
      aria-label={pick(lang, 'النسخ الاحتياطي والاستيراد', 'Selective Backup & Smart Import')}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !busy) onClose();
      }}
    >
      <section className="w-full max-w-6xl max-h-[94vh] rounded-md bg-surface-container border border-secondary overflow-hidden flex flex-col">
        <header className="shrink-0 px-gutter-lg py-gutter-sm bg-surface-container-low border-b border-outline flex items-center justify-between gap-gutter-md">
          <div className="flex items-center gap-gutter-sm min-w-0">
            <span className="w-2.5 h-2.5 rounded-full bg-primary shrink-0" aria-hidden="true" />
            <Icon name="swap_vert" className="text-title-md text-secondary shrink-0" />
            <div className="flex flex-col min-w-0">
              <h2 className="font-headline text-title-md text-on-surface truncate">
                {pick(lang, 'النسخ الاحتياطي الانتقائي والاستيراد الذكي', 'Selective Backup & Smart Import')}
              </h2>
              <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr">
                sync {request.project ? `--project=${request.project}` : '--all-projects'}
              </span>
            </div>
          </div>
          <div className="flex items-center gap-gutter-sm shrink-0">
            <div className="inline-flex items-center p-0.5 rounded-sm bg-surface border border-outline">
              {tabButton('export', 'archive', pick(lang, 'نسخ احتياطي', 'Export'))}
              {tabButton('import', 'unarchive', pick(lang, 'استيراد ذكي', 'Import'))}
            </div>
            <button
              type="button"
              onClick={onClose}
              disabled={busy}
              aria-label={pick(lang, 'إغلاق', 'Close')}
              className="w-7 h-7 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-error flex items-center justify-center disabled:opacity-50"
            >
              <Icon name="close" className="text-title-md" />
            </button>
          </div>
        </header>

        {desktopOnly ? (
          <div className="flex-1 min-h-0 flex items-center justify-center p-gutter-lg">
            <div className="max-w-lg rounded-md bg-surface-container border border-outline p-gutter-lg flex flex-col items-center text-center gap-gutter-md">
              <div className="w-14 h-14 rounded-md bg-secondary-container text-on-secondary-container flex items-center justify-center">
                <Icon name="desktop_windows" className="text-display-md" />
              </div>
              <h3 className="font-headline text-headline-md text-on-surface">
                {pick(lang, 'النسخ الاحتياطي والاستيراد يتطلبان تطبيق راصد المكتبي', 'Backup & import require the Rasd desktop runtime')}
              </h3>
              <p className="font-body text-body-md text-on-surface-variant">
                {pick(
                  lang,
                  'تُبنى أرشيفات ZIP وتُفحص عبر نواة Rust مع حماية Zip-Slip. افتح التطبيق المكتبي — لا تُعرض أشجار ملفات وهمية هنا.',
                  'ZIP archives are built and inspected by the Rust core with Zip-Slip guards. Open the desktop app — no file trees are fabricated here.',
                )}
              </p>
              <span className="font-mono text-mono-sm text-warning">DESKTOP_ONLY</span>
            </div>
          </div>
        ) : (
          <div className="flex-1 min-h-0 overflow-y-auto p-gutter-lg flex flex-col gap-gutter-lg">
            {busy ? <ProgressCard progress={progress} onCancel={() => void cancelJob()} cancelling={cancelling} lang={lang} /> : null}

            {tab === 'export' ? (
              <>
                {exportResult ? (
                  <ResultCard
                    title={pick(lang, 'اكتملت النسخة الاحتياطية', 'Backup complete')}
                    lines={[
                      `files=${formatInt(exportResult.fileCount)} · projects=${formatInt(exportResult.projectCount)} · size=${formatBytes(exportResult.totalBytes)}`,
                      `metadata=${exportResult.hasMetadata ? 'yes' : 'no'}`,
                    ]}
                    path={exportResult.path}
                    lang={lang}
                    onReveal={() => {
                      void bridge.platform.revealInFileManager(exportResult.path).catch((e) => pushToast('error', errorText(e)));
                    }}
                    onReset={() => {
                      setExportResult(null);
                      void loadExportTree(exportScope);
                    }}
                  />
                ) : null}

                <div className="grid grid-cols-1 lg:grid-cols-3 gap-gutter-lg min-h-0">
                  <div className="lg:col-span-2 min-w-0 flex flex-col gap-gutter-md">
                    <section className="rounded-md bg-surface-container-low border border-outline p-gutter-md flex flex-col gap-gutter-sm">
                      <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
                        <span className="font-label text-label-md text-on-surface">
                          {pick(lang, 'اختر ما تريد نسخه', 'Choose what to back up')}
                        </span>
                        <div className="flex items-center gap-gutter-xs">
                          <div className="inline-flex items-center p-0.5 rounded-sm bg-surface border border-outline">
                            <button
                              type="button"
                              disabled={busy || !request.project}
                              aria-pressed={exportScope === 'focused'}
                              onClick={() => setExportScope('focused')}
                              className={
                                exportScope === 'focused'
                                  ? 'px-gutter-sm py-0.5 rounded-sm bg-secondary-container text-on-secondary-container font-label text-label-sm disabled:opacity-50'
                                  : 'px-gutter-sm py-0.5 rounded-sm text-on-surface-variant hover:text-on-surface font-label text-label-sm disabled:opacity-50'
                              }
                            >
                              {pick(lang, 'المشروع المركّز', 'Focused project')}
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              aria-pressed={exportScope === 'all'}
                              onClick={() => setExportScope('all')}
                              className={
                                exportScope === 'all'
                                  ? 'px-gutter-sm py-0.5 rounded-sm bg-secondary-container text-on-secondary-container font-label text-label-sm disabled:opacity-50'
                                  : 'px-gutter-sm py-0.5 rounded-sm text-on-surface-variant hover:text-on-surface font-label text-label-sm disabled:opacity-50'
                              }
                            >
                              {pick(lang, 'كل المشاريع', 'All projects')}
                            </button>
                          </div>
                          <button
                            type="button"
                            disabled={busy || exportLoading}
                            onClick={() => void loadExportTree(exportScope)}
                            aria-label={pick(lang, 'تحديث الشجرة', 'Refresh tree')}
                            className="w-7 h-7 rounded-sm bg-surface border border-outline text-on-surface-variant hover:text-on-surface flex items-center justify-center disabled:opacity-50"
                          >
                            <Icon name={exportLoading ? 'progress_activity' : 'refresh'} className={`text-label-lg ${exportLoading ? 'animate-spin' : ''}`} />
                          </button>
                        </div>
                      </div>

                      {exportError ? (
                        <span className="rounded bg-surface border border-error/50 px-gutter-sm py-gutter-xs font-mono text-mono-sm text-error break-words">
                          {exportError}
                        </span>
                      ) : null}

                      {exportLoading && !exportTree ? (
                        <div className="py-gutter-lg flex items-center justify-center gap-gutter-xs">
                          <Icon name="progress_activity" className="text-title-md text-secondary animate-spin" />
                          <span className="font-mono text-mono-sm text-on-surface-variant">LOADING TREE…</span>
                        </div>
                      ) : !exportTree || exportTree.projects.length === 0 ? (
                        <div className="rounded bg-surface border border-dashed border-outline p-gutter-md flex flex-col items-center text-center gap-gutter-xs">
                          <Icon name="folder_off" className="text-headline-md text-on-surface-variant" />
                          <span className="font-body text-label-md text-on-surface-variant">
                            {pick(lang, 'لا توجد ملفات قابلة للنسخ في هذا النطاق.', 'No files to back up in this scope.')}
                          </span>
                        </div>
                      ) : (
                        <div className="max-h-[48vh] overflow-y-auto flex flex-col gap-gutter-sm pe-0.5">
                          {exportTree.projects.map((p) => {
                            const counts = exportCounts[p.project] ?? { selected: 0, total: 0 };
                            const state = triOf(counts.selected, counts.total);
                            return (
                              <div key={p.project} className="rounded bg-surface border border-outline overflow-hidden">
                                <div className="px-gutter-sm py-1 bg-surface-container flex items-center gap-gutter-sm">
                                  <TriCheckbox
                                    state={state}
                                    disabled={busy}
                                    onChange={() => toggleProject(p)}
                                    label={pick(lang, `تحديد مشروع ${p.project}`, `Select project ${p.project}`)}
                                  />
                                  <Icon name="folder" className="text-label-lg text-secondary shrink-0" filled />
                                  <span className="font-label text-label-md text-on-surface truncate min-w-0 flex-1" dir="auto">
                                    {p.project}
                                  </span>
                                  <span className="font-mono text-mono-sm text-on-surface-variant tabular-nums shrink-0" dir="ltr">
                                    {formatInt(counts.selected)}/{formatInt(counts.total)} · {formatBytes(p.totalSize)}
                                  </span>
                                </div>
                                <ul className="divide-y divide-outline/50 max-h-48 overflow-y-auto">
                                  {p.files.map((f) => {
                                    const checked = (exportSel[p.project] ?? []).includes(f.rel);
                                    return (
                                      <li key={f.rel} className="px-gutter-sm py-0.5 flex items-center gap-gutter-sm hover:bg-surface-container-high/50">
                                        <input
                                          type="checkbox"
                                          checked={checked}
                                          disabled={busy}
                                          onChange={() => toggleFile(p.project, f.rel)}
                                          aria-label={f.name}
                                          className="w-3.5 h-3.5 shrink-0 rounded-sm bg-surface border-outline-variant text-primary focus:ring-secondary disabled:opacity-50"
                                        />
                                        <span className="font-mono text-mono-sm text-on-surface truncate min-w-0 flex-1" dir="ltr" title={f.rel}>
                                          {f.rel}
                                        </span>
                                        <span className="font-mono text-[10px] text-on-surface-variant tabular-nums shrink-0" dir="ltr">
                                          {formatBytes(f.size)}
                                        </span>
                                      </li>
                                    );
                                  })}
                                </ul>
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </section>
                  </div>

                  <aside className="min-w-0 flex flex-col gap-gutter-md">
                    <section className="rounded-md bg-surface-container-low border border-outline p-gutter-md flex flex-col gap-gutter-sm">
                      <span className="font-label text-label-md text-on-surface">{pick(lang, 'بيانات وصفية', 'Metadata')}</span>
                      <div className="flex flex-col gap-gutter-xs">
                        <CheckRow checked={exportOpts.includeTags} onChange={(v) => setExportOpts((o) => ({ ...o, includeTags: v }))} label={pick(lang, 'الوسوم', 'Tags')} disabled={busy} />
                        <CheckRow checked={exportOpts.includeFavorites} onChange={(v) => setExportOpts((o) => ({ ...o, includeFavorites: v }))} label={pick(lang, 'المفضلة', 'Favorites')} disabled={busy} />
                        <CheckRow checked={exportOpts.includeSpecialties} onChange={(v) => setExportOpts((o) => ({ ...o, includeSpecialties: v }))} label={pick(lang, 'تخصصات المجلدات', 'Folder specialties')} disabled={busy} />
                        <CheckRow checked={exportOpts.includeRelations} onChange={(v) => setExportOpts((o) => ({ ...o, includeRelations: v }))} label={pick(lang, 'شجرات العلاقات', 'Relation trees')} disabled={busy} />
                      </div>
                    </section>

                    {exportTree?.locked ? (
                      <section className="rounded-md bg-surface-container-low border border-warning/50 p-gutter-md flex flex-col gap-gutter-sm">
                        <span className="inline-flex items-center gap-gutter-xs font-label text-label-md text-warning">
                          <Icon name="lock" className="text-title-md" />
                          {pick(lang, 'قاعدة البيانات مقفلة', 'Database locked')}
                        </span>
                        <input
                          type="password"
                          value={password}
                          disabled={busy}
                          onChange={(e) => setPassword(e.target.value)}
                          placeholder={pick(lang, 'كلمة المرور', 'Password')}
                          className={selectClass}
                          autoComplete="off"
                        />
                      </section>
                    ) : null}

                    <section className="rounded-md bg-surface-container-low border border-outline p-gutter-md flex flex-col gap-gutter-sm">
                      <div className="flex items-center justify-between gap-gutter-sm">
                        <span className="font-label text-label-sm text-on-surface-variant">{pick(lang, 'الملفات المحددة', 'Selected files')}</span>
                        <span className="font-mono text-mono-sm text-secondary tabular-nums">{formatInt(exportSelectedCount)}</span>
                      </div>
                      <div className="flex items-center justify-between gap-gutter-sm">
                        <span className="font-label text-label-sm text-on-surface-variant">{pick(lang, 'الحجم الكلي', 'Total size')}</span>
                        <span className="font-mono text-mono-sm text-on-surface tabular-nums" dir="ltr">
                          {formatBytes(exportTree?.totalSize ?? 0)}
                        </span>
                      </div>
                      <button
                        type="button"
                        disabled={busy || exportSelectedCount === 0 || (exportTree?.locked === true && !password)}
                        onClick={() => void runExport()}
                        className="inline-flex items-center justify-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md disabled:opacity-50"
                      >
                        <Icon name={busy ? 'progress_activity' : 'archive'} className={`text-title-md ${busy ? 'animate-spin' : ''}`} />
                        {pick(lang, 'إنشاء نسخة احتياطية', 'Create backup')}
                      </button>
                    </section>
                  </aside>
                </div>
              </>
            ) : (
              <>
                {importResult ? (
                  <ResultCard
                    title={pick(lang, 'اكتمل الاستيراد الذكي', 'Smart import complete')}
                    lines={[
                      `projects=${importResult.projects.join(', ') || '—'}`,
                      `imported=${formatInt(importResult.imported)} · updated=${formatInt(importResult.updated)} · skipped=${formatInt(importResult.skipped)}`,
                      `metadata=${formatInt(importResult.metadataApplied)} · relation_trees=${formatInt(importResult.relationTreesImported)}`,
                    ]}
                    lang={lang}
                    onReset={() => {
                      setImportResult(null);
                      void loadExports();
                    }}
                  />
                ) : null}

                <div className="grid grid-cols-1 lg:grid-cols-3 gap-gutter-lg min-h-0">
                  <div className="lg:col-span-2 min-w-0 flex flex-col gap-gutter-md">
                    <section className="rounded-md bg-surface-container-low border border-outline p-gutter-md flex flex-col gap-gutter-sm">
                      <span className="font-label text-label-md text-on-surface">{pick(lang, 'الأرشيف', 'Archive')}</span>
                      <div className="flex flex-col sm:flex-row items-stretch gap-gutter-xs">
                        <select
                          value={exports.includes(zipPath) ? zipPath : ''}
                          disabled={busy || inspectLoading}
                          onChange={(e) => {
                            setZipPath(e.target.value);
                            void inspect(e.target.value);
                          }}
                          className={selectClass}
                          aria-label={pick(lang, 'أرشيفات سابقة', 'Previous archives')}
                        >
                          <option value="">{pick(lang, 'اختر أرشيفًا سابقًا…', 'Choose a previous archive…')}</option>
                          {exports.map((p) => (
                            <option key={p} value={p}>
                              {p}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          disabled={busy || inspectLoading}
                          onClick={() => void pickZip()}
                          className="inline-flex items-center justify-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface border border-outline text-on-surface hover:border-primary font-label text-label-sm shrink-0 disabled:opacity-50"
                        >
                          <Icon name="folder_open" className="text-label-lg text-primary" />
                          {pick(lang, 'تصفح…', 'Browse…')}
                        </button>
                        <button
                          type="button"
                          disabled={busy || inspectLoading || !zipPath.trim()}
                          onClick={() => void inspect(zipPath)}
                          className="inline-flex items-center justify-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface border border-outline text-on-surface hover:border-primary font-label text-label-sm shrink-0 disabled:opacity-50"
                        >
                          <Icon name={inspectLoading ? 'progress_activity' : 'search'} className={`text-label-lg ${inspectLoading ? 'animate-spin' : ''}`} />
                          {pick(lang, 'فحص', 'Inspect')}
                        </button>
                      </div>
                      <input
                        type="text"
                        value={zipPath}
                        disabled={busy || inspectLoading}
                        onChange={(e) => setZipPath(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') void inspect(zipPath);
                        }}
                        placeholder={pick(lang, 'مسار الأرشيف الكامل', 'Full archive path')}
                        className="w-full rounded bg-surface border border-outline px-gutter-sm py-1 font-mono text-mono-sm text-on-surface focus:border-secondary focus:outline-none disabled:opacity-50"
                        dir="ltr"
                      />
                      {inspectError ? (
                        <span className="rounded bg-surface border border-error/50 px-gutter-sm py-gutter-xs font-mono text-mono-sm text-error break-words">
                          {inspectError}
                        </span>
                      ) : null}
                      {inspection ? (
                        <div className="rounded bg-surface border border-outline px-gutter-sm py-gutter-xs grid grid-cols-2 sm:grid-cols-4 gap-gutter-xs">
                          <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">format={inspection.format}</span>
                          <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">files={formatInt(inspection.totalFiles)}</span>
                          <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">size={formatBytes(inspection.totalBytes)}</span>
                          <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">ignored={formatInt(inspection.ignoredEntries)}</span>
                        </div>
                      ) : null}
                    </section>

                    {inspection ? (
                      <section className="rounded-md bg-surface-container-low border border-outline p-gutter-md flex flex-col gap-gutter-sm">
                        <div className="flex items-center justify-between gap-gutter-sm">
                          <span className="font-label text-label-md text-on-surface">{pick(lang, 'محتوى الأرشيف', 'Archive contents')}</span>
                          <span className="font-mono text-mono-sm text-secondary tabular-nums" dir="ltr">
                            {formatInt(importSelectedCount)} / {formatInt(inspection.totalFiles)}
                          </span>
                        </div>
                        <div className="max-h-[46vh] overflow-y-auto flex flex-col gap-gutter-sm pe-0.5">
                          {inspection.projects.map((p) => {
                            const counts = importCounts[p.project] ?? { selected: 0, total: 0 };
                            const state = triOf(counts.selected, counts.total);
                            const entry = importSel[p.project];
                            return (
                              <div key={p.project} className="rounded bg-surface border border-outline overflow-hidden">
                                <div className="px-gutter-sm py-1 bg-surface-container flex items-center gap-gutter-sm">
                                  <TriCheckbox
                                    state={state}
                                    disabled={busy}
                                    onChange={() => toggleImportProject(p)}
                                    label={pick(lang, `تحديد مشروع ${p.project}`, `Select project ${p.project}`)}
                                  />
                                  <Icon name="folder_zip" className="text-label-lg text-secondary shrink-0" filled />
                                  <span className="font-label text-label-md text-on-surface truncate min-w-0 flex-1" dir="auto">
                                    {p.project}
                                  </span>
                                  {p.targetExists ? (
                                    <span className="font-mono text-[10px] px-1 rounded bg-warning/20 text-warning shrink-0">
                                      {pick(lang, 'موجود', 'exists')}
                                    </span>
                                  ) : null}
                                  <span className="font-mono text-mono-sm text-on-surface-variant tabular-nums shrink-0" dir="ltr">
                                    {formatInt(counts.selected)}/{formatInt(counts.total)} · {formatBytes(p.totalBytes)}
                                  </span>
                                </div>
                                {p.hasMetadata ? (
                                  <div className="px-gutter-sm py-0.5 border-t border-outline/50">
                                    <CheckRow
                                      checked={entry?.meta ?? false}
                                      disabled={busy}
                                      onChange={(v) => toggleMeta(p.project, v)}
                                      label={pick(
                                        lang,
                                        `استيراد البيانات الوصفية (${formatInt(p.meta.tags)} وسم · ${formatInt(p.meta.relations)} علاقة)`,
                                        `Import metadata (${formatInt(p.meta.tags)} tags · ${formatInt(p.meta.relations)} relations)`,
                                      )}
                                    />
                                  </div>
                                ) : null}
                                <ul className="divide-y divide-outline/50 max-h-52 overflow-y-auto">
                                  {p.files.map((f) => {
                                    const checked = (entry?.files ?? []).includes(f.rel);
                                    const badge = statusBadge(f.status);
                                    return (
                                      <li key={f.rel} className="px-gutter-sm py-0.5 flex items-center gap-gutter-sm hover:bg-surface-container-high/50">
                                        <input
                                          type="checkbox"
                                          checked={checked}
                                          disabled={busy}
                                          onChange={() => toggleImportFile(p.project, f.rel)}
                                          aria-label={f.rel}
                                          className="w-3.5 h-3.5 shrink-0 rounded-sm bg-surface border-outline-variant text-primary focus:ring-secondary disabled:opacity-50"
                                        />
                                        <span className="font-mono text-mono-sm text-on-surface truncate min-w-0 flex-1" dir="ltr" title={f.rel}>
                                          {f.rel}
                                        </span>
                                        <span className={`font-mono text-[10px] px-1 rounded shrink-0 ${badge.className}`} dir="ltr">
                                          {badge.label}
                                        </span>
                                        <span className="font-mono text-[10px] text-on-surface-variant tabular-nums shrink-0" dir="ltr">
                                          {formatBytes(f.size)}
                                        </span>
                                      </li>
                                    );
                                  })}
                                </ul>
                              </div>
                            );
                          })}
                        </div>
                      </section>
                    ) : (
                      <div className="rounded-md bg-surface-container-low border border-dashed border-outline p-gutter-lg flex flex-col items-center text-center gap-gutter-xs">
                        <Icon name="unarchive" className="text-headline-md text-on-surface-variant" />
                        <span className="font-body text-label-md text-on-surface-variant">
                          {pick(
                            lang,
                            'اختر أرشيفًا سابقًا أو تصفح ملف ZIP لبدء الفحص الآمن.',
                            'Choose a previous archive or browse for a ZIP to start a safe inspection.',
                          )}
                        </span>
                      </div>
                    )}
                  </div>

                  <aside className="min-w-0 flex flex-col gap-gutter-md">
                    <section className="rounded-md bg-surface-container-low border border-outline p-gutter-md flex flex-col gap-gutter-sm">
                      <span className="font-label text-label-md text-on-surface">{pick(lang, 'وضع الاستيراد', 'Import mode')}</span>
                      <select
                        value={importMode}
                        disabled={busy}
                        onChange={(e) => setImportMode(e.target.value)}
                        className={selectClass}
                      >
                        <option value="smart_merge">{pick(lang, 'دمج ذكي (الأحدث يفوز)', 'Smart merge (newest wins)')}</option>
                        <option value="merge">{pick(lang, 'دمج (تجاوز المتعارض)', 'Merge (overwrite conflicts)')}</option>
                        <option value="overwrite">{pick(lang, 'استبدال المشاريع', 'Overwrite projects')}</option>
                        <option value="into_existing">{pick(lang, 'داخل مشروع موجود', 'Into existing project')}</option>
                      </select>
                      {importMode === 'into_existing' ? (
                        <input
                          type="text"
                          list="sync-target-projects"
                          value={targetProject}
                          disabled={busy}
                          onChange={(e) => setTargetProject(e.target.value)}
                          placeholder={pick(lang, 'اسم المشروع الهدف', 'Target project name')}
                          className={selectClass}
                        />
                      ) : null}
                      <datalist id="sync-target-projects">
                        {Array.from(
                          new Set([
                            ...localProjects.map((p) => p.project),
                            ...(inspection?.projects.map((p) => p.project) ?? []),
                          ]),
                        ).map((name) => (
                          <option key={name} value={name} />
                        ))}
                      </datalist>
                      <p className="font-body text-[11px] text-on-surface-variant">
                        {importMode === 'smart_merge'
                          ? pick(lang, 'يستورد الجديد ويحدّث الأقدم فقط، ويترك الملفات المحلية الأحدث.', 'Imports new files and updates older ones; keeps newer local files.')
                          : importMode === 'merge'
                            ? pick(lang, 'يستورد كل المحدد ويستبدل الملفات المتعارضة.', 'Imports every selected file and replaces conflicts.')
                            : importMode === 'overwrite'
                              ? pick(lang, 'يستبدل محتوى المشاريع الهدف بالكامل.', 'Replaces target project contents completely.')
                              : pick(lang, 'يفك الأرشيف داخل مشروع واحد موجود.', 'Extracts the archive into one existing project.')}
                      </p>
                    </section>

                    <section className="rounded-md bg-surface-container-low border border-outline p-gutter-md flex flex-col gap-gutter-sm">
                      <div className="flex items-center justify-between gap-gutter-sm">
                        <span className="font-label text-label-sm text-on-surface-variant">{pick(lang, 'الملفات المحددة', 'Selected files')}</span>
                        <span className="font-mono text-mono-sm text-secondary tabular-nums">{formatInt(importSelectedCount)}</span>
                      </div>
                      <button
                        type="button"
                        disabled={
                          busy ||
                          !inspection ||
                          importSelectedCount === 0 ||
                          (importMode === 'into_existing' && !targetProject.trim())
                        }
                        onClick={() => void runImport()}
                        className="inline-flex items-center justify-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md disabled:opacity-50"
                      >
                        <Icon name={busy ? 'progress_activity' : 'unarchive'} className={`text-title-md ${busy ? 'animate-spin' : ''}`} />
                        {pick(lang, 'بدء الاستيراد', 'Start import')}
                      </button>
                      <p className="font-body text-[11px] text-on-surface-variant">
                        {pick(
                          lang,
                          'يُعاد فحص المشاريع المستوردة تلقائيًا في الخلفية بعد الانتهاء.',
                          'Imported projects are rescanned automatically in the background.',
                        )}
                      </p>
                    </section>
                  </aside>
                </div>
              </>
            )}
          </div>
        )}

        <footer className="shrink-0 px-gutter-lg py-gutter-sm bg-surface-container-low border-t border-outline flex flex-wrap items-center justify-between gap-gutter-md">
          <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
            {desktopOnly ? 'DESKTOP_ONLY' : busy ? `job=${jobRef.current ?? '—'} · ${progress?.percent ?? 0}%` : `tab=${tab}`}
          </span>
          <div className="flex items-center gap-gutter-sm">
            <button
              type="button"
              disabled={busy}
              onClick={onClose}
              className="px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-md disabled:opacity-50"
            >
              {pick(lang, 'إغلاق', 'Close')}
            </button>
          </div>
        </footer>
      </section>
    </div>
  );
}

/** Re-exported for callers that need the tab type without importing the store. */
export type { SyncTab };
