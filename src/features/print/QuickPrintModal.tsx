// Phase 6 — Quick Print Suite.
// Full print dialog shared by Ctrl+P, Explorer context menus / preview actions
// and the CAD viewer: printer picker + refresh + properties, copies, collation,
// page range (All / Current / Custom with Arabic-Indic digits), subset, reverse,
// duplex, N-up, paper, orientation, colour, fit mode, margins (persisted custom
// margins), centre H/V, Excel sheet/scaling options and a live paper preview.
// Everything is planned by the Rust `print_files_plan` command; no client-side
// fabrication of page counts.

import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { bridge, isTauri } from '../../lib/bridge';
import { formatInt } from '../../lib/format';
import { dirFor, pick } from '../../lib/i18n';
import type { CustomMargins, PrintOptions, PrintPlan } from '../../lib/types';
import type { QuickPrintRequest } from '../../stores/phase6Store';
import { useAppStore } from '../../stores/app';
import { Icon } from '../../components/Icon';

const LAST_MARGINS_KEY = 'last_custom_margins';
const EXCEL_EXT = new Set(['xlsx', 'xls', 'xlsm', 'xlsb', 'csv', 'ods']);

const PAPER_MM: Record<string, { w: number; h: number }> = {
  A4: { w: 210, h: 297 },
  A3: { w: 297, h: 420 },
  A5: { w: 148, h: 210 },
  Letter: { w: 215.9, h: 279.4 },
  Legal: { w: 215.9, h: 355.6 },
  default: { w: 210, h: 297 },
};

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function extOf(p: string): string {
  const base = p.replace(/\\/g, '/').split('/').pop() ?? p;
  const i = base.lastIndexOf('.');
  return i >= 0 ? base.slice(i + 1).toLowerCase() : '';
}

function baseName(p: string): string {
  return p.replace(/\\/g, '/').split('/').pop() ?? p;
}

function readLastMargins(): CustomMargins {
  try {
    const raw = localStorage.getItem(LAST_MARGINS_KEY);
    if (!raw) return { top: 12.7, right: 12.7, bottom: 12.7, left: 12.7 };
    const parsed = JSON.parse(raw) as Partial<CustomMargins>;
    const num = (v: unknown, fallback: number) =>
      typeof v === 'number' && Number.isFinite(v) && v >= 0 && v <= 100 ? v : fallback;
    return {
      top: num(parsed.top, 12.7),
      right: num(parsed.right, 12.7),
      bottom: num(parsed.bottom, 12.7),
      left: num(parsed.left, 12.7),
    };
  } catch {
    return { top: 12.7, right: 12.7, bottom: 12.7, left: 12.7 };
  }
}

function defaultOptions(currentPage: number): PrintOptions {
  return {
    printer: null,
    copies: 1,
    collate: true,
    pageRangeMode: 'all',
    currentPage: Math.max(1, currentPage || 1),
    pageRangeCustom: '',
    subset: 'all',
    reverseOrder: false,
    duplex: 'simplex',
    nUp: 1,
    paperSize: 'default',
    orientation: 'portrait',
    colorMode: 'color',
    fitMode: 'fit',
    customScale: 100,
    margins: 'default',
    customMargins: readLastMargins(),
    centerH: false,
    centerV: false,
    excelSheets: 'active',
    excelSheet: null,
    excelScaling: 'fit_sheet',
    printGridlines: true,
    ignorePrintArea: false,
  };
}

function nupGrid(n: number): { cols: number; rows: number } {
  switch (n) {
    case 2:
      return { cols: 2, rows: 1 };
    case 4:
      return { cols: 2, rows: 2 };
    case 6:
      return { cols: 3, rows: 2 };
    default:
      return { cols: 1, rows: 1 };
  }
}

const selectClass =
  'w-full rounded bg-surface border border-outline px-gutter-sm py-1 font-body text-label-md text-on-surface focus:border-secondary focus:outline-none disabled:opacity-50';
const inputClass =
  'w-full rounded bg-surface border border-outline px-gutter-sm py-1 font-mono text-mono-sm text-on-surface tabular-nums focus:border-secondary focus:outline-none disabled:opacity-50';

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="flex flex-col gap-gutter-xs min-w-0">
      <span className="font-label text-label-sm text-on-surface">{label}</span>
      {children}
      {hint ? <span className="font-body text-[11px] text-on-surface-variant">{hint}</span> : null}
    </label>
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

export interface QuickPrintModalProps {
  request: QuickPrintRequest;
  onClose: () => void;
}

export function QuickPrintModal({ request, onClose }: QuickPrintModalProps) {
  const lang = useAppStore((s) => s.lang);
  const pushToast = useAppStore((s) => s.pushToast);
  const printers = useAppStore((s) => s.printers);
  const refreshPrinters = useAppStore((s) => s.refreshPrinters);
  const desktopOnly = !isTauri();

  const [paths, setPaths] = useState<string[]>(request.paths);
  const [opts, setOpts] = useState<PrintOptions>(() => defaultOptions(request.currentPage ?? 1));
  const [plan, setPlan] = useState<PrintPlan | null>(null);
  const [planning, setPlanning] = useState(false);
  const [planError, setPlanError] = useState<string | null>(null);
  const [printing, setPrinting] = useState(false);
  const [printersBusy, setPrintersBusy] = useState(false);
  const [excelSheets, setExcelSheets] = useState<string[]>([]);

  useEffect(() => {
    setPaths(request.paths);
    setOpts(defaultOptions(request.currentPage ?? 1));
    setPlan(null);
    setPlanError(null);
  }, [request]);

  useEffect(() => {
    void refreshPrinters();
  }, [refreshPrinters]);

  useEffect(() => {
    try {
      localStorage.setItem(LAST_MARGINS_KEY, JSON.stringify(opts.customMargins));
    } catch {
      // storage unavailable — margins still apply to this job
    }
  }, [opts.customMargins]);

  const patch = (next: Partial<PrintOptions>) => setOpts((prev) => ({ ...prev, ...next }));
  const patchMargin = (key: keyof CustomMargins, value: number) =>
    setOpts((prev) => ({
      ...prev,
      customMargins: { ...prev.customMargins, [key]: Math.max(0, Math.min(100, value || 0)) },
    }));

  const hasExcel = paths.some((p) => EXCEL_EXT.has(extOf(p)));
  const firstExcel = paths.find((p) => EXCEL_EXT.has(extOf(p))) ?? null;
  // Explorer, Search, CAD and the native "Add file" picker always supply absolute
  // paths. The Rust resolver only allows absolute paths outside the project when
  // no project scope is passed, so drop the scope for absolute path lists.
  const effectiveProject =
    paths.length > 0 && paths.every((p) => /^([A-Za-z]:[\\/]|\\\\|\/)/.test(p.trim()))
      ? null
      : request.project;

  useEffect(() => {
    if (!firstExcel || desktopOnly) {
      setExcelSheets([]);
      return;
    }
    let alive = true;
    void bridge.preview
      .excelPage(firstExcel, null, 0, 1)
      .then((page) => {
        if (alive) setExcelSheets(page.sheets.map((s) => s.name));
      })
      .catch(() => {
        if (alive) setExcelSheets([]);
      });
    return () => {
      alive = false;
    };
  }, [firstExcel, desktopOnly]);

  // Debounced live plan from the Rust engine.
  useEffect(() => {
    if (desktopOnly) return;
    if (paths.length === 0) {
      setPlan(null);
      setPlanError(null);
      setPlanning(false);
      return;
    }
    let alive = true;
    setPlanning(true);
    const timer = window.setTimeout(() => {
      void bridge.print
        .plan(paths, opts, effectiveProject)
        .then((next) => {
          if (!alive) return;
          setPlan(next);
          setPlanError(null);
        })
        .catch((e) => {
          if (!alive) return;
          setPlanError(errorText(e));
        })
        .finally(() => {
          if (alive) setPlanning(false);
        });
    }, 320);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [paths, opts, effectiveProject, desktopOnly]);

  const addFiles = async () => {
    try {
      const picked = await bridge.platform.pickFile(
        pick(lang, 'اختر ملفًا للطباعة', 'Choose a file to print'),
        pick(lang, 'كل الملفات', 'All files'),
        '',
      );
      if (!picked) return;
      setPaths((prev) => (prev.includes(picked) ? prev : [...prev, picked]));
    } catch (e) {
      pushToast('error', errorText(e));
    }
  };

  const refreshPrinterList = async () => {
    setPrintersBusy(true);
    try {
      await refreshPrinters();
    } finally {
      setPrintersBusy(false);
    }
  };

  const openProperties = async () => {
    if (!opts.printer) {
      pushToast('info', pick(lang, 'اختر طابعة أولًا.', 'Select a printer first.'));
      return;
    }
    try {
      await bridge.platform.openPrinterProperties(opts.printer);
    } catch (e) {
      pushToast('error', errorText(e));
    }
  };

  const doPrint = async () => {
    if (paths.length === 0 || printing) return;
    setPrinting(true);
    try {
      const result = await bridge.print.job(paths, opts, effectiveProject);
      pushToast(
        'success',
        pick(
          lang,
          `أُرسلت مهمة الطباعة: ${formatInt(result.fileCount)} ملف · ${formatInt(result.plan.totalSheets)} ورقة · الوضع ${result.mode}.`,
          `Print job sent: ${formatInt(result.fileCount)} files · ${formatInt(result.plan.totalSheets)} sheets · mode ${result.mode}.`,
        ),
      );
      if (result.notes.length > 0) {
        pushToast('info', result.notes.slice(0, 2).join(' · '));
      }
      onClose();
    } catch (e) {
      pushToast('error', errorText(e));
    } finally {
      setPrinting(false);
    }
  };

  const paper = plan
    ? { w: plan.paperWmm, h: plan.paperHmm }
    : (() => {
        const base = PAPER_MM[opts.paperSize] ?? PAPER_MM.default;
        return opts.orientation === 'landscape' ? { w: base.h, h: base.w } : base;
      })();
  const grid = plan ? { cols: plan.nupCols, rows: plan.nupRows } : nupGrid(opts.nUp);
  const front = plan?.placements.filter((p) => p.sheet === 0 && p.side === 0) ?? [];
  const back = plan?.placements.filter((p) => p.sheet === 0 && p.side === 1) ?? [];
  const marginStyle = useMemo(() => {
    const m = plan?.margins ?? { top: 12.7, right: 12.7, bottom: 12.7, left: 12.7 };
    return {
      paddingTop: `${Math.min(30, (m.top / paper.h) * 100)}%`,
      paddingRight: `${Math.min(30, (m.right / paper.w) * 100)}%`,
      paddingBottom: `${Math.min(30, (m.bottom / paper.h) * 100)}%`,
      paddingLeft: `${Math.min(30, (m.left / paper.w) * 100)}%`,
    };
  }, [plan?.margins, paper.h, paper.w]);

  const canPrint = paths.length > 0 && !printing && !planning && Boolean(plan) && !planError && !desktopOnly;

  return (
    <div
      dir={dirFor(lang)}
      className="fixed inset-0 z-[85] bg-surface/80 backdrop-blur-sm flex items-center justify-center p-gutter-lg"
      role="dialog"
      aria-modal="true"
      aria-label={pick(lang, 'الطباعة السريعة', 'Quick Print')}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !printing) onClose();
      }}
    >
      <section className="w-full max-w-6xl max-h-[94vh] rounded-md bg-surface-container border border-secondary overflow-hidden flex flex-col">
        <header className="shrink-0 px-gutter-lg py-gutter-sm bg-surface-container-low border-b border-outline flex items-center justify-between gap-gutter-md">
          <div className="flex items-center gap-gutter-sm min-w-0">
            <span className="w-2.5 h-2.5 rounded-full bg-primary shrink-0" aria-hidden="true" />
            <Icon name="print" className="text-title-md text-secondary shrink-0" />
            <div className="flex flex-col min-w-0">
              <h2 className="font-headline text-title-md text-on-surface truncate">
                {pick(lang, 'الطباعة السريعة', 'Quick Print')}
              </h2>
              <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr">
                print --files={paths.length} {effectiveProject ? `--project=${effectiveProject}` : '--paths'}
              </span>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={printing}
            aria-label={pick(lang, 'إغلاق', 'Close')}
            className="w-7 h-7 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-error flex items-center justify-center disabled:opacity-50 shrink-0"
          >
            <Icon name="close" className="text-title-md" />
          </button>
        </header>

        {desktopOnly ? (
          <div className="flex-1 min-h-0 flex items-center justify-center p-gutter-lg">
            <div className="max-w-lg rounded-md bg-surface-container border border-outline p-gutter-lg flex flex-col items-center text-center gap-gutter-md">
              <div className="w-14 h-14 rounded-md bg-secondary-container text-on-secondary-container flex items-center justify-center">
                <Icon name="desktop_windows" className="text-display-md" />
              </div>
              <h3 className="font-headline text-headline-md text-on-surface">
                {pick(lang, 'الطباعة السريعة تتطلب تطبيق راصد المكتبي', 'Quick Print requires the Rasd desktop runtime')}
              </h3>
              <p className="font-body text-body-md text-on-surface-variant">
                {pick(
                  lang,
                  'تُنفَّذ خطة الصفحات والطباعة الأصلية عبر نواة Rust وطابعات النظام. افتح التطبيق المكتبي للطباعة الفعلية — لا تُعرض أعداد صفحات وهمية هنا.',
                  'Page planning and native printing run through the Rust core and system printers. Open the desktop app to print — no page counts are fabricated here.',
                )}
              </p>
              <span className="font-mono text-mono-sm text-warning">DESKTOP_ONLY</span>
            </div>
          </div>
        ) : (
          <div className="flex-1 min-h-0 overflow-y-auto p-gutter-lg grid grid-cols-1 lg:grid-cols-12 gap-gutter-lg">
            {/* Options */}
            <div className="lg:col-span-7 min-w-0 flex flex-col gap-gutter-md">
              <section className="rounded-md bg-surface-container-low border border-outline p-gutter-md flex flex-col gap-gutter-sm">
                <div className="flex items-center justify-between gap-gutter-sm">
                  <span className="font-label text-label-md text-on-surface">
                    {pick(lang, 'الملفات', 'Files')}
                  </span>
                  <div className="flex items-center gap-gutter-xs">
                    <span className="font-mono text-mono-sm text-secondary tabular-nums">{paths.length}</span>
                    <button
                      type="button"
                      disabled={printing}
                      onClick={() => void addFiles()}
                      className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface hover:border-primary font-label text-label-sm disabled:opacity-50"
                    >
                      <Icon name="add" className="text-label-lg text-primary" />
                      <span>{pick(lang, 'إضافة ملف', 'Add file')}</span>
                    </button>
                  </div>
                </div>
                {paths.length === 0 ? (
                  <div className="rounded bg-surface border border-dashed border-outline p-gutter-md flex flex-col items-center text-center gap-gutter-xs">
                    <Icon name="print_disabled" className="text-headline-md text-on-surface-variant" />
                    <span className="font-body text-label-md text-on-surface-variant">
                      {pick(
                        lang,
                        'لم تُحدَّد ملفات للطباعة. أضف ملفًا أو افتح الطباعة من مستكشف الملفات بعد تحديد ملف أو أكثر.',
                        'No files selected. Add a file, or open Quick Print from the Explorer with one or more files selected.',
                      )}
                    </span>
                  </div>
                ) : (
                  <ul className="flex flex-col gap-gutter-xs max-h-32 overflow-y-auto pe-0.5">
                    {paths.map((p) => (
                      <li
                        key={p}
                        className="px-gutter-sm py-1 rounded bg-surface border border-outline flex items-center justify-between gap-gutter-sm"
                      >
                        <span className="min-w-0 flex items-center gap-gutter-sm">
                          <Icon
                            name={EXCEL_EXT.has(extOf(p)) ? 'table_chart' : extOf(p) === 'pdf' ? 'picture_as_pdf' : 'description'}
                            className="text-label-lg text-secondary shrink-0"
                          />
                          <span className="font-mono text-mono-sm text-on-surface truncate" dir="ltr">
                            {baseName(p)}
                          </span>
                        </span>
                        <button
                          type="button"
                          disabled={printing}
                          onClick={() => setPaths((prev) => prev.filter((x) => x !== p))}
                          aria-label={pick(lang, 'إزالة الملف', 'Remove file')}
                          className="w-5 h-5 rounded-sm text-on-surface-variant hover:text-error hover:bg-surface-container-high flex items-center justify-center disabled:opacity-50 shrink-0"
                        >
                          <Icon name="close" className="text-label-md" />
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              <section className="rounded-md bg-surface-container-low border border-outline p-gutter-md grid grid-cols-1 sm:grid-cols-2 gap-gutter-md">
                <Field label={pick(lang, 'الطابعة', 'Printer')}>
                  <div className="flex items-center gap-gutter-xs">
                    <select
                      value={opts.printer ?? ''}
                      disabled={printing}
                      onChange={(e) => patch({ printer: e.target.value || null })}
                      className={selectClass}
                    >
                      <option value="">{pick(lang, 'الطابعة الافتراضية للنظام', 'System default printer')}</option>
                      {printers.map((p) => (
                        <option key={p.name} value={p.name}>
                          {p.name}
                          {p.isDefault ? ' (default)' : ''}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      disabled={printing || printersBusy}
                      onClick={() => void refreshPrinterList()}
                      aria-label={pick(lang, 'تحديث الطابعات', 'Refresh printers')}
                      className="w-7 h-7 rounded-sm bg-surface border border-outline text-on-surface-variant hover:text-on-surface flex items-center justify-center shrink-0 disabled:opacity-50"
                    >
                      <Icon name={printersBusy ? 'progress_activity' : 'refresh'} className={`text-label-lg ${printersBusy ? 'animate-spin' : ''}`} />
                    </button>
                    <button
                      type="button"
                      disabled={printing}
                      onClick={() => void openProperties()}
                      className="px-gutter-sm py-1 rounded-sm bg-surface border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-sm shrink-0 disabled:opacity-50"
                    >
                      {pick(lang, 'خصائص', 'Properties')}
                    </button>
                  </div>
                </Field>

                <Field label={pick(lang, 'عدد النسخ', 'Copies')}>
                  <div className="flex items-center gap-gutter-xs">
                    <button
                      type="button"
                      disabled={printing || opts.copies <= 1}
                      onClick={() => patch({ copies: Math.max(1, opts.copies - 1) })}
                      className="w-7 h-7 rounded-sm bg-surface border border-outline text-on-surface-variant hover:text-on-surface flex items-center justify-center disabled:opacity-50"
                    >
                      <Icon name="remove" className="text-label-lg" />
                    </button>
                    <input
                      type="number"
                      min={1}
                      max={99}
                      value={opts.copies}
                      disabled={printing}
                      onChange={(e) => patch({ copies: Math.max(1, Math.min(99, Number(e.target.value) || 1)) })}
                      className={`${inputClass} text-center`}
                    />
                    <button
                      type="button"
                      disabled={printing || opts.copies >= 99}
                      onClick={() => patch({ copies: Math.min(99, opts.copies + 1) })}
                      className="w-7 h-7 rounded-sm bg-surface border border-outline text-on-surface-variant hover:text-on-surface flex items-center justify-center disabled:opacity-50"
                    >
                      <Icon name="add" className="text-label-lg" />
                    </button>
                    <span className="font-label text-label-sm text-on-surface-variant">
                      {pick(lang, 'نسخة', 'copies')}
                    </span>
                  </div>
                </Field>

                <Field label={pick(lang, 'نطاق الصفحات', 'Page Range')}>
                  <div className="flex flex-col gap-gutter-xs">
                    <select
                      value={opts.pageRangeMode}
                      disabled={printing}
                      onChange={(e) => patch({ pageRangeMode: e.target.value })}
                      className={selectClass}
                    >
                      <option value="all">{pick(lang, 'كل الصفحات', 'All pages')}</option>
                      <option value="current">{pick(lang, 'الصفحة الحالية فقط', 'Current page only')}</option>
                      <option value="custom">{pick(lang, 'نطاق مخصص', 'Custom range')}</option>
                    </select>
                    {opts.pageRangeMode === 'custom' ? (
                      <input
                        type="text"
                        value={opts.pageRangeCustom}
                        disabled={printing}
                        onChange={(e) => patch({ pageRangeCustom: e.target.value })}
                        placeholder="١-٣، ٥"
                        className={inputClass}
                        aria-label={pick(lang, 'نطاق الصفحات المخصص', 'Custom page range')}
                      />
                    ) : opts.pageRangeMode === 'current' ? (
                      <input
                        type="number"
                        min={1}
                        value={opts.currentPage}
                        disabled={printing}
                        onChange={(e) => patch({ currentPage: Math.max(1, Number(e.target.value) || 1) })}
                        className={inputClass}
                        aria-label={pick(lang, 'رقم الصفحة الحالية', 'Current page number')}
                      />
                    ) : null}
                  </div>
                </Field>

                <Field label={pick(lang, 'مجموعة الصفحات', 'Subset')}>
                  <select
                    value={opts.subset}
                    disabled={printing}
                    onChange={(e) => patch({ subset: e.target.value })}
                    className={selectClass}
                  >
                    <option value="all">{pick(lang, 'كل الصفحات', 'All')}</option>
                    <option value="odd">{pick(lang, 'الفردية فقط', 'Odd pages')}</option>
                    <option value="even">{pick(lang, 'الزوجية فقط', 'Even pages')}</option>
                  </select>
                </Field>

                <Field label={pick(lang, 'الطباعة على الوجهين', 'Duplex')}>
                  <select
                    value={opts.duplex}
                    disabled={printing}
                    onChange={(e) => patch({ duplex: e.target.value })}
                    className={selectClass}
                  >
                    <option value="simplex">{pick(lang, 'وجه واحد', 'Single-sided')}</option>
                    <option value="long_edge">{pick(lang, 'وجهان — قلب طويل', 'Two-sided — long edge')}</option>
                    <option value="short_edge">{pick(lang, 'وجهان — قلب قصير', 'Two-sided — short edge')}</option>
                  </select>
                </Field>

                <Field label={pick(lang, 'صفحات في الورقة', 'Pages per Sheet')}>
                  <div className="inline-flex items-center p-0.5 rounded-sm bg-surface border border-outline w-fit">
                    {[1, 2, 4, 6].map((n) => (
                      <button
                        key={n}
                        type="button"
                        disabled={printing}
                        aria-pressed={opts.nUp === n}
                        onClick={() => patch({ nUp: n })}
                        className={
                          opts.nUp === n
                            ? 'px-gutter-sm py-0.5 rounded-sm bg-secondary-container text-on-secondary-container font-mono text-mono-sm'
                            : 'px-gutter-sm py-0.5 rounded-sm text-on-surface-variant hover:text-on-surface font-mono text-mono-sm disabled:opacity-50'
                        }
                      >
                        {n}
                      </button>
                    ))}
                  </div>
                </Field>

                <Field label={pick(lang, 'مقاس الورق', 'Paper Size')}>
                  <select
                    value={opts.paperSize}
                    disabled={printing}
                    onChange={(e) => patch({ paperSize: e.target.value })}
                    className={selectClass}
                  >
                    <option value="default">{pick(lang, 'افتراضي الطابعة', 'Printer default')}</option>
                    <option value="A4">A4</option>
                    <option value="A3">A3</option>
                    <option value="A5">A5</option>
                    <option value="Letter">Letter</option>
                    <option value="Legal">Legal</option>
                  </select>
                </Field>

                <Field label={pick(lang, 'الاتجاه', 'Orientation')}>
                  <select
                    value={opts.orientation}
                    disabled={printing}
                    onChange={(e) => patch({ orientation: e.target.value })}
                    className={selectClass}
                  >
                    <option value="portrait">{pick(lang, 'طولي', 'Portrait')}</option>
                    <option value="landscape">{pick(lang, 'عرضي', 'Landscape')}</option>
                  </select>
                </Field>

                <Field label={pick(lang, 'اللون', 'Colour')}>
                  <select
                    value={opts.colorMode}
                    disabled={printing}
                    onChange={(e) => patch({ colorMode: e.target.value })}
                    className={selectClass}
                  >
                    <option value="color">{pick(lang, 'ملون', 'Colour')}</option>
                    <option value="grayscale">{pick(lang, 'تدرج رمادي', 'Grayscale')}</option>
                  </select>
                </Field>

                <Field label={pick(lang, 'وضع الملاءمة', 'Fit Mode')}>
                  <div className="flex flex-col gap-gutter-xs">
                    <select
                      value={opts.fitMode}
                      disabled={printing}
                      onChange={(e) => patch({ fitMode: e.target.value })}
                      className={selectClass}
                    >
                      <option value="fit">{pick(lang, 'ملاءمة الصفحة', 'Fit to page')}</option>
                      <option value="fill">{pick(lang, 'ملء الصفحة', 'Fill page')}</option>
                      <option value="actual">{pick(lang, 'الحجم الفعلي', 'Actual size')}</option>
                      <option value="custom_scale">{pick(lang, 'مقياس مخصص', 'Custom scale')}</option>
                    </select>
                    {opts.fitMode === 'custom_scale' ? (
                      <div className="flex items-center gap-gutter-xs">
                        <input
                          type="number"
                          min={10}
                          max={400}
                          value={opts.customScale}
                          disabled={printing}
                          onChange={(e) => patch({ customScale: Math.max(10, Math.min(400, Number(e.target.value) || 100)) })}
                          className={inputClass}
                        />
                        <span className="font-mono text-mono-sm text-on-surface-variant">%</span>
                      </div>
                    ) : null}
                  </div>
                </Field>

                <Field label={pick(lang, 'الهوامش', 'Margins')}>
                  <div className="flex flex-col gap-gutter-xs">
                    <select
                      value={opts.margins}
                      disabled={printing}
                      onChange={(e) => patch({ margins: e.target.value })}
                      className={selectClass}
                    >
                      <option value="default">{pick(lang, 'افتراضي', 'Default')}</option>
                      <option value="normal">{pick(lang, 'عادي', 'Normal')}</option>
                      <option value="narrow">{pick(lang, 'ضيق', 'Narrow')}</option>
                      <option value="wide">{pick(lang, 'واسع', 'Wide')}</option>
                      <option value="none">{pick(lang, 'بلا هوامش', 'None')}</option>
                      <option value="custom">{pick(lang, 'مخصص (مم)', 'Custom (mm)')}</option>
                    </select>
                    {opts.margins === 'custom' ? (
                      <div className="grid grid-cols-2 gap-gutter-xs">
                        {(
                          [
                            ['top', pick(lang, 'أعلى', 'Top')],
                            ['right', pick(lang, 'يمين', 'Right')],
                            ['bottom', pick(lang, 'أسفل', 'Bottom')],
                            ['left', pick(lang, 'يسار', 'Left')],
                          ] as Array<[keyof CustomMargins, string]>
                        ).map(([key, label]) => (
                          <label key={key} className="flex items-center gap-gutter-xs">
                            <span className="font-label text-[11px] text-on-surface-variant w-10 shrink-0">{label}</span>
                            <input
                              type="number"
                              min={0}
                              max={100}
                              step={0.5}
                              value={opts.customMargins[key]}
                              disabled={printing}
                              onChange={(e) => patchMargin(key, Number(e.target.value))}
                              className={inputClass}
                            />
                          </label>
                        ))}
                      </div>
                    ) : null}
                  </div>
                </Field>

                <div className="flex flex-col gap-gutter-xs sm:col-span-2">
                  <span className="font-label text-label-sm text-on-surface">{pick(lang, 'خيارات إضافية', 'More Options')}</span>
                  <div className="flex flex-wrap items-center gap-x-gutter-lg gap-y-gutter-xs">
                    <CheckRow
                      checked={opts.collate}
                      onChange={(v) => patch({ collate: v })}
                      label={pick(lang, 'ترتيب النسخ (Collate)', 'Collate copies')}
                      disabled={printing}
                    />
                    <CheckRow
                      checked={opts.reverseOrder}
                      onChange={(v) => patch({ reverseOrder: v })}
                      label={pick(lang, 'عكس ترتيب الصفحات', 'Reverse page order')}
                      disabled={printing}
                    />
                    <CheckRow
                      checked={opts.centerH}
                      onChange={(v) => patch({ centerH: v })}
                      label={pick(lang, 'توسيط أفقي', 'Centre horizontally')}
                      disabled={printing}
                    />
                    <CheckRow
                      checked={opts.centerV}
                      onChange={(v) => patch({ centerV: v })}
                      label={pick(lang, 'توسيط رأسي', 'Centre vertically')}
                      disabled={printing}
                    />
                  </div>
                </div>
              </section>

              {hasExcel ? (
                <section className="rounded-md bg-surface-container-low border border-outline p-gutter-md flex flex-col gap-gutter-md">
                  <div className="flex items-center gap-gutter-xs">
                    <Icon name="table_chart" className="text-title-md text-primary" />
                    <span className="font-label text-label-md text-on-surface">
                      {pick(lang, 'خيارات طباعة Excel', 'Excel Print Options')}
                    </span>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-gutter-md">
                    <Field label={pick(lang, 'الأوراق', 'Sheets')}>
                      <select
                        value={opts.excelSheets}
                        disabled={printing}
                        onChange={(e) => patch({ excelSheets: e.target.value })}
                        className={selectClass}
                      >
                        <option value="active">{pick(lang, 'الورقة/الأوراق النشطة', 'Active sheet')}</option>
                        <option value="all">{pick(lang, 'كل الأوراق', 'All sheets')}</option>
                      </select>
                    </Field>
                    <Field label={pick(lang, 'تحديد ورقة', 'Sheet selector')} hint={pick(lang, 'اتركه فارغًا لاستخدام الافتراضي.', 'Leave empty to use the default.')}>
                      <input
                        type="text"
                        list="qp-excel-sheets"
                        value={opts.excelSheet ?? ''}
                        disabled={printing}
                        onChange={(e) => patch({ excelSheet: e.target.value || null })}
                        placeholder={pick(lang, 'اسم ورقة العمل (اختياري)', 'Worksheet name (optional)')}
                        className={selectClass}
                      />
                      <datalist id="qp-excel-sheets">
                        {excelSheets.map((name) => (
                          <option key={name} value={name} />
                        ))}
                      </datalist>
                    </Field>
                    <Field label={pick(lang, 'مقياس Excel', 'Excel scaling')}>
                      <select
                        value={opts.excelScaling}
                        disabled={printing}
                        onChange={(e) => patch({ excelScaling: e.target.value })}
                        className={selectClass}
                      >
                        <option value="fit_sheet">{pick(lang, 'ملاءمة الورقة', 'Fit sheet on one page')}</option>
                        <option value="fit_all_cols">{pick(lang, 'ملاءمة كل الأعمدة', 'Fit all columns')}</option>
                        <option value="fit_all_rows">{pick(lang, 'ملاءمة كل الصفوف', 'Fit all rows')}</option>
                        <option value="actual">{pick(lang, 'الحجم الفعلي', 'Actual size')}</option>
                      </select>
                    </Field>
                    <div className="flex flex-col gap-gutter-xs justify-center">
                      <CheckRow
                        checked={opts.printGridlines}
                        onChange={(v) => patch({ printGridlines: v })}
                        label={pick(lang, 'طباعة خطوط الشبكة', 'Print gridlines')}
                        disabled={printing}
                      />
                      <CheckRow
                        checked={opts.ignorePrintArea}
                        onChange={(v) => patch({ ignorePrintArea: v })}
                        label={pick(lang, 'تجاهل منطقة الطباعة', 'Ignore print area')}
                        disabled={printing}
                      />
                    </div>
                  </div>
                </section>
              ) : null}
            </div>

            {/* Live preview */}
            <aside className="lg:col-span-5 min-w-0 flex flex-col gap-gutter-md">
              <div className="rounded-md bg-surface-container-low border border-outline overflow-hidden flex flex-col">
                <div className="px-gutter-md py-gutter-xs bg-surface-container-low border-b border-outline flex items-center justify-between gap-gutter-sm">
                  <span className="font-mono text-mono-sm text-secondary" dir="ltr">
                    preview --paper
                  </span>
                  <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
                    {plan ? plan.paperKey : opts.paperSize} · {plan?.landscape || opts.orientation === 'landscape' ? 'landscape' : 'portrait'}
                  </span>
                </div>

                <div className="p-gutter-lg flex flex-col items-center gap-gutter-md bg-surface">
                  <div
                    className="w-full max-w-[17rem] rounded-sm bg-white text-slate-900 shadow-xl border border-slate-300"
                    style={{ aspectRatio: `${paper.w} / ${paper.h}` }}
                  >
                    <div className="w-full h-full flex flex-col" style={marginStyle}>
                      <div className="flex-1 flex flex-col gap-1 min-h-0">
                        {planning ? (
                          <div className="flex-1 flex items-center justify-center gap-gutter-xs">
                            <Icon name="progress_activity" className="text-title-md text-slate-500 animate-spin" />
                            <span className="font-mono text-[10px] text-slate-500">PLANNING…</span>
                          </div>
                        ) : front.length === 0 ? (
                          <div className="flex-1 flex items-center justify-center text-center px-2">
                            <span className="font-mono text-[10px] text-slate-500">
                              {paths.length === 0 ? 'NO FILES' : '—'}
                            </span>
                          </div>
                        ) : (
                          <div
                            className="flex-1 grid gap-1 min-h-0"
                            style={{
                              gridTemplateColumns: `repeat(${grid.cols}, minmax(0, 1fr))`,
                              gridTemplateRows: `repeat(${grid.rows}, minmax(0, 1fr))`,
                            }}
                          >
                            {Array.from({ length: grid.cols * grid.rows }).map((_, slot) => {
                              const placement = front.find((p) => p.slot === slot);
                              return (
                                <div
                                  key={slot}
                                  className="rounded-[2px] border border-slate-300 bg-slate-50 flex items-center justify-center min-h-0"
                                >
                                  <span className="font-mono text-[9px] text-slate-500 tabular-nums">
                                    {placement?.page ?? ''}
                                  </span>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </div>
                      {plan && plan.duplexSides === 2 ? (
                        <div className="mt-1 pt-1 border-t border-dashed border-slate-300">
                          <div
                            className="grid gap-1"
                            style={{
                              gridTemplateColumns: `repeat(${grid.cols}, minmax(0, 1fr))`,
                              gridTemplateRows: `repeat(${grid.rows}, minmax(0, 1fr))`,
                            }}
                          >
                            {Array.from({ length: grid.cols * grid.rows }).map((_, slot) => {
                              const placement = back.find((p) => p.slot === slot);
                              return (
                                <div
                                  key={slot}
                                  className="rounded-[2px] border border-slate-200 bg-slate-100 flex items-center justify-center min-h-0"
                                >
                                  <span className="font-mono text-[9px] text-slate-400 tabular-nums">
                                    {placement?.page ?? ''}
                                  </span>
                                </div>
                              );
                            })}
                          </div>
                        </div>
                      ) : null}
                    </div>
                  </div>

                  <div className="w-full grid grid-cols-2 gap-gutter-xs">
                    <div className="rounded-sm bg-surface-container border border-outline px-gutter-sm py-gutter-xs flex items-center justify-between gap-gutter-xs">
                      <span className="font-label text-label-sm text-on-surface-variant">{pick(lang, 'صفحات', 'Pages')}</span>
                      <span className="font-mono text-mono-sm text-on-surface tabular-nums">
                        {plan ? `${formatInt(plan.selectedPages.length)} / ${formatInt(plan.totalPages)}` : '—'}
                      </span>
                    </div>
                    <div className="rounded-sm bg-surface-container border border-outline px-gutter-sm py-gutter-xs flex items-center justify-between gap-gutter-xs">
                      <span className="font-label text-label-sm text-on-surface-variant">{pick(lang, 'أوراق', 'Sheets')}</span>
                      <span className="font-mono text-mono-sm text-on-surface tabular-nums">
                        {plan ? formatInt(plan.totalSheets) : '—'}
                      </span>
                    </div>
                    <div className="rounded-sm bg-surface-container border border-outline px-gutter-sm py-gutter-xs flex items-center justify-between gap-gutter-xs">
                      <span className="font-label text-label-sm text-on-surface-variant">{pick(lang, 'لكل نسخة', 'Per copy')}</span>
                      <span className="font-mono text-mono-sm text-on-surface tabular-nums">
                        {plan ? formatInt(plan.sheetsPerCopy) : '—'}
                      </span>
                    </div>
                    <div className="rounded-sm bg-surface-container border border-outline px-gutter-sm py-gutter-xs flex items-center justify-between gap-gutter-xs">
                      <span className="font-label text-label-sm text-on-surface-variant">{pick(lang, 'نسخ', 'Copies')}</span>
                      <span className="font-mono text-mono-sm text-on-surface tabular-nums">
                        {plan ? formatInt(plan.copies) : formatInt(opts.copies)}
                      </span>
                    </div>
                  </div>
                </div>
              </div>

              <div className="rounded-md bg-surface-container-low border border-outline p-gutter-md flex flex-col gap-gutter-xs">
                <span className="font-label text-label-sm text-secondary">
                  {pick(lang, 'ملخص المهمة', 'Job Summary')}
                </span>
                <div className="font-mono text-mono-sm text-on-surface-variant flex flex-col gap-1" dir="ltr">
                  <span>
                    files={paths.length} · nup={opts.nUp} · duplex={opts.duplex}
                  </span>
                  <span>
                    range={opts.pageRangeMode}
                    {opts.pageRangeMode === 'custom' && opts.pageRangeCustom ? ` (${opts.pageRangeCustom})` : ''}
                    {opts.pageRangeMode === 'current' ? ` (${opts.currentPage})` : ''}
                  </span>
                  <span>
                    paper={plan?.paperKey ?? opts.paperSize} · fit={opts.fitMode}
                    {opts.fitMode === 'custom_scale' ? ` ${opts.customScale}%` : ''} · {opts.colorMode}
                  </span>
                  <span>
                    margins={opts.margins}
                    {opts.margins === 'custom'
                      ? ` (${opts.customMargins.top}/${opts.customMargins.right}/${opts.customMargins.bottom}/${opts.customMargins.left} mm)`
                      : ''}
                  </span>
                </div>
                {plan?.estimatedPages ? (
                  <span className="font-label text-label-sm text-warning">
                    {pick(lang, 'أعداد الصفحات تقديرية لهذا النوع من الملفات.', 'Page counts are estimated for this file type.')}
                  </span>
                ) : null}
                {planError ? (
                  <span className="rounded bg-surface border border-error/50 px-gutter-sm py-gutter-xs font-mono text-mono-sm text-error break-words">
                    {planError}
                  </span>
                ) : null}
              </div>
            </aside>
          </div>
        )}

        <footer className="shrink-0 px-gutter-lg py-gutter-sm bg-surface-container-low border-t border-outline flex flex-wrap items-center justify-between gap-gutter-md">
          <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
            {desktopOnly
              ? 'DESKTOP_ONLY'
              : planning
                ? 'planning…'
                : plan
                  ? `total_sheets=${formatInt(plan.totalSheets)} · selected=${formatInt(plan.selectedPages.length)}`
                  : 'no plan'}
          </span>
          <div className="flex items-center gap-gutter-sm">
            <button
              type="button"
              disabled={printing}
              onClick={onClose}
              className="px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-md disabled:opacity-50"
            >
              {pick(lang, 'إلغاء', 'Cancel')}
            </button>
            <button
              type="button"
              disabled={!canPrint}
              onClick={() => void doPrint()}
              className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md disabled:opacity-50"
            >
              <Icon name={printing ? 'progress_activity' : 'print'} className={`text-title-md ${printing ? 'animate-spin' : ''}`} />
              <span>
                {printing
                  ? pick(lang, 'جارٍ إرسال الطباعة…', 'Sending to printer…')
                  : pick(lang, 'طباعة', 'Print')}
              </span>
            </button>
          </div>
        </footer>
      </section>
    </div>
  );
}
