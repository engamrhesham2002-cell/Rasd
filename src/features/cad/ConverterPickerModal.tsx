// Converter picker shown when a DWG file needs an external DWG→DXF converter
// (ODA File Converter, accoreconsole / AutoCAD, dwg2dxf, ...). The chosen path
// is persisted by the Rust core as `cad_converter_path`; clearing the input
// removes the manual override so auto-detection can take over again.

import { useCallback, useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react';
import { Icon } from '../../components/Icon';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import type { CadConverterStatus, Lang } from '../../lib/types';
import { errorMessage } from './cadFormat';

export interface ConverterPickerModalProps {
  lang: Lang;
  /** Source drawing path/name for context. */
  filePath: string;
  onClose: () => void;
  /** Called after a converter was saved and `hasConverter` is true. */
  onApplied: () => void;
}

export function ConverterPickerModal({
  lang,
  filePath,
  onClose,
  onApplied,
}: ConverterPickerModalProps) {
  const [status, setStatus] = useState<CadConverterStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [path, setPath] = useState('');
  const [busy, setBusy] = useState(false);
  const [browsing, setBrowsing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const mountedRef = useRef(true);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadStatus = useCallback(() => {
    setLoading(true);
    setLoadError(null);
    void bridge.cad
      .converterStatus()
      .then((st) => {
        if (!mountedRef.current) return;
        setStatus(st);
        setPath(st.configuredPath ?? st.detectedPath ?? '');
      })
      .catch((e) => {
        if (!mountedRef.current) return;
        setLoadError(errorMessage(e));
      })
      .finally(() => {
        if (mountedRef.current) setLoading(false);
      });
  }, []);

  useEffect(() => {
    loadStatus();
  }, [loadStatus]);

  const applyPath = useCallback(
    (rawPath: string) => {
      if (busy) return;
      if (typeof bridge.cad?.setConverterPath !== 'function') {
        setError(pick(lang, 'يتطلب Rasd سطح المكتب.', 'Requires the Rasd desktop runtime.'));
        return;
      }
      setBusy(true);
      setError(null);
      void bridge.cad
        .setConverterPath(rawPath.trim())
        .then((next) => {
          if (!mountedRef.current) return;
          setStatus(next);
          if (!next.hasConverter) {
            setError(
              pick(
                lang,
                'لم يتم العثور على محوّل DWG صالح. اختر ملفاً تنفيذياً موجوداً مثل ODA File Converter أو accoreconsole.exe أو dwg2dxf.',
                'No valid DWG converter was found. Choose an existing executable such as ODA File Converter, accoreconsole.exe or dwg2dxf.',
              ),
            );
            return;
          }
          onApplied();
        })
        .catch((e) => {
          if (!mountedRef.current) return;
          setError(errorMessage(e));
        })
        .finally(() => {
          if (mountedRef.current) setBusy(false);
        });
    },
    [busy, lang, onApplied],
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === 'Escape' && !busy) {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [busy, onClose]);

  const onInputKeyDown = (e: ReactKeyboardEvent<HTMLInputElement>): void => {
    if (e.key === 'Enter') {
      e.preventDefault();
      applyPath(path);
    }
  };

  const browseExecutable = async (): Promise<void> => {
    if (busy || browsing) return;
    setBrowsing(true);
    setError(null);
    try {
      const picked = await bridge.platform.pickFile(
        pick(lang, 'اختر الملف التنفيذي لمحوّل DWG', 'Select DWG converter executable'),
        pick(lang, 'برامج تنفيذية', 'Executables'),
        'exe',
      );
      if (mountedRef.current && picked) {
        setPath(picked);
      }
    } catch (e) {
      if (mountedRef.current) setError(errorMessage(e));
    } finally {
      if (mountedRef.current) setBrowsing(false);
    }
  };

  const candidates = status?.candidates ?? [];
  const statusOk = Boolean(status?.hasConverter);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 backdrop-blur-[2px] p-gutter-lg"
      role="dialog"
      aria-modal="true"
      aria-labelledby="cad-converter-title"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !busy) onClose();
      }}
    >
      <div className="w-full max-w-[640px] max-h-[88vh] flex flex-col rounded-md bg-surface-container border border-outline shadow-2xl overflow-hidden">
        {/* Header */}
        <div className="flex items-start justify-between gap-gutter-md px-gutter-lg py-gutter-md border-b border-outline bg-surface-container-low shrink-0">
          <div className="flex items-start gap-gutter-sm min-w-0">
            <span className="inline-flex items-center justify-center w-9 h-9 rounded-sm bg-warning/15 text-warning shrink-0">
              <Icon name="conversion_path" className="text-title-lg" />
            </span>
            <div className="min-w-0">
              <h2
                id="cad-converter-title"
                className="font-title text-title-md text-on-surface"
              >
                {pick(lang, 'اختيار محوّل DWG', 'Choose a DWG Converter')}
              </h2>
              <p
                className="font-body text-body-md text-on-surface-variant truncate"
                dir="auto"
                title={filePath}
              >
                {pick(
                  lang,
                  'لا يمكن للمحرك قراءة ملفات DWG مباشرةً بدون أداة تحويل خارجية.',
                  'The engine needs an external converter to read DWG drawings.',
                )}
              </p>
            </div>
          </div>
          <button
            type="button"
            className="inline-flex items-center justify-center w-7 h-7 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-error hover:border-error transition-colors shrink-0 disabled:opacity-40"
            onClick={onClose}
            disabled={busy}
            aria-label={pick(lang, 'إغلاق', 'Close')}
            title={pick(lang, 'إغلاق', 'Close')}
          >
            <Icon name="close" className="text-title-md" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 min-h-0 overflow-y-auto px-gutter-lg py-gutter-md flex flex-col gap-gutter-md">
          <div className="flex flex-wrap items-center gap-gutter-sm">
            <span
              className={`inline-flex items-center gap-gutter-xs px-2 py-1 rounded-full border font-label text-label-sm ${
                statusOk
                  ? 'border-primary/50 bg-primary/10 text-primary'
                  : 'border-warning/50 bg-warning/10 text-warning'
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${statusOk ? 'bg-primary' : 'bg-warning'}`}
                aria-hidden="true"
              />
              {loading
                ? pick(lang, 'جارٍ فحص المحوّلات...', 'Checking converters...')
                : statusOk
                  ? pick(lang, 'محوّل جاهز', 'Converter available')
                  : pick(lang, 'لا يوجد محوّل جاهز', 'No converter available')}
            </span>
            {status?.effectivePath ? (
              <span
                className="flex-1 min-w-0 font-mono text-mono-sm text-on-surface-variant truncate"
                dir="ltr"
                title={status.effectivePath}
              >
                {status.effectivePath}
              </span>
            ) : null}
          </div>

          {loading && !status ? (
            <div className="flex items-center justify-center gap-gutter-sm py-gutter-lg font-body text-body-md text-on-surface-variant">
              <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
              {pick(lang, 'جارٍ قراءة حالة المحوّلات من المحرك...', 'Reading converter status from the engine...')}
            </div>
          ) : null}

          {loadError ? (
            <div className="rounded-sm border border-error/50 bg-error-container/20 px-gutter-md py-gutter-sm flex items-start justify-between gap-gutter-sm">
              <div className="min-w-0">
                <p className="font-label text-label-md text-error">
                  {pick(lang, 'تعذّر قراءة حالة المحوّلات', 'Could not read converter status')}
                </p>
                <p className="font-mono text-mono-sm text-on-surface-variant break-words" dir="auto">
                  {loadError}
                </p>
              </div>
              <button
                type="button"
                className="px-2 py-1 rounded-sm bg-surface-container-high border border-outline text-on-surface font-label text-label-sm hover:border-secondary transition-colors shrink-0"
                onClick={loadStatus}
              >
                {pick(lang, 'إعادة المحاولة', 'Retry')}
              </button>
            </div>
          ) : null}

          {/* Detected / configured candidates */}
          <section className="flex flex-col gap-gutter-xs">
            <h3 className="font-label text-label-lg text-on-surface">
              {pick(lang, 'المحوّلات المكتشفة والمهيأة', 'Detected & configured converters')}
            </h3>
            {candidates.length === 0 && !loading && !loadError ? (
              <p className="rounded-sm border border-dashed border-outline px-gutter-md py-gutter-sm font-body text-body-md text-on-surface-variant">
                {pick(
                  lang,
                  'لم يُعثر على أي محوّل تلقائياً. ثبّت ODA File Converter أو AutoCAD، أو أدخل مسار الملف التنفيذي يدوياً أدناه.',
                  'No converter was auto-detected. Install ODA File Converter or AutoCAD, or enter an executable path manually below.',
                )}
              </p>
            ) : null}
            {candidates.length > 0 ? (
              <ul className="flex flex-col gap-gutter-xs">
                {candidates.map((cand) => (
                  <li
                    key={`${cand.source}:${cand.path}`}
                    className={`flex items-center gap-gutter-sm px-gutter-sm py-gutter-sm rounded-sm border ${
                      cand.exists
                        ? 'bg-surface-container-low border-outline'
                        : 'bg-surface border-outline opacity-65'
                    }`}
                  >
                    <span
                      className={`inline-flex items-center justify-center w-8 h-8 rounded-sm shrink-0 ${
                        cand.exists
                          ? 'bg-secondary/15 text-secondary'
                          : 'bg-surface-container-high text-on-surface-variant'
                      }`}
                    >
                      <Icon name={cand.exists ? 'verified' : 'report'} className="text-title-md" />
                    </span>
                    <div className="flex-1 min-w-0">
                      <div className="flex flex-wrap items-center gap-x-gutter-sm gap-y-0.5">
                        <span className="font-label text-label-lg text-on-surface">
                          {cand.name}
                        </span>
                        <span className="font-mono text-mono-sm px-1.5 py-0.5 rounded-sm bg-surface-container-high text-on-surface-variant">
                          {cand.kind}
                        </span>
                        <span
                          className={`font-label text-label-sm ${
                            cand.source === 'configured' ? 'text-secondary' : 'text-primary'
                          }`}
                        >
                          {cand.source === 'configured'
                            ? pick(lang, 'مهيأ', 'configured')
                            : pick(lang, 'مكتشف', 'detected')}
                        </span>
                        {!cand.exists ? (
                          <span className="font-label text-label-sm text-error">
                            {pick(lang, 'غير موجود', 'missing')}
                          </span>
                        ) : null}
                      </div>
                      <div
                        className="font-mono text-mono-sm text-on-surface-variant truncate"
                        dir="ltr"
                        title={cand.path}
                      >
                        {cand.path}
                      </div>
                    </div>
                    <button
                      type="button"
                      className="px-3 py-1.5 rounded-sm bg-secondary text-on-secondary hover:bg-secondary-container hover:text-on-secondary-container font-label text-label-md transition-colors shrink-0 disabled:opacity-40 disabled:cursor-not-allowed"
                      disabled={!cand.exists || busy}
                      onClick={() => applyPath(cand.path)}
                    >
                      {pick(lang, 'استخدام', 'Use')}
                    </button>
                  </li>
                ))}
              </ul>
            ) : null}
          </section>

          {/* Manual path */}
          <section className="flex flex-col gap-gutter-xs">
            <label
              htmlFor="cad-converter-path-input"
              className="font-label text-label-lg text-on-surface"
            >
              {pick(lang, 'مسار المحوّل اليدوي', 'Manual converter path')}
            </label>
            <div className="flex flex-col sm:flex-row gap-gutter-sm">
              <input
                ref={inputRef}
                id="cad-converter-path-input"
                type="text"
                value={path}
                onChange={(e) => {
                  setPath(e.target.value);
                  if (error) setError(null);
                }}
                onKeyDown={onInputKeyDown}
                placeholder={pick(
                  lang,
                  'مثال: C:\\Program Files\\ODA\\ODAFileConverter.exe',
                  'e.g. C:\\Program Files\\ODA\\ODAFileConverter.exe',
                )}
                className="flex-1 min-w-0 px-gutter-sm py-2 rounded-sm bg-surface border border-outline text-on-surface font-mono text-mono-md outline-none focus:border-secondary placeholder:text-on-surface-variant/50"
                dir="ltr"
                spellCheck={false}
                autoComplete="off"
                disabled={busy || browsing}
              />
              <button
                type="button"
                className="inline-flex items-center justify-center gap-1 px-3 py-2 rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary hover:text-secondary font-label text-label-md transition-colors shrink-0 disabled:opacity-40 disabled:cursor-not-allowed"
                disabled={busy || browsing}
                onClick={() => void browseExecutable()}
                title={pick(lang, 'تصفح لاختيار الملف التنفيذي', 'Browse for executable')}
              >
                <Icon name="folder_open" className="text-label-lg" />
                <span>{pick(lang, 'تصفح…', 'Browse…')}</span>
              </button>
              <button
                type="button"
                className="px-4 py-2 rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-lg transition-colors shrink-0 disabled:opacity-40 disabled:cursor-not-allowed"
                disabled={busy || browsing}
                onClick={() => applyPath(path)}
              >
                {busy
                  ? pick(lang, 'جارٍ التطبيق...', 'Applying...')
                  : pick(lang, 'تطبيق وإعادة التحميل', 'Apply & Reload')}
              </button>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
              <p className="font-body text-body-md text-on-surface-variant">
                {pick(
                  lang,
                  'اترك الحقل فارغاً ثم طبّق لمسح المسار المهيأ والعودة إلى الاكتشاف التلقائي.',
                  'Leave the field empty and apply to clear the configured path and return to auto-detection.',
                )}
              </p>
              <button
                type="button"
                className="px-2.5 py-1 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant font-label text-label-sm transition-colors shrink-0 disabled:opacity-40"
                disabled={busy || browsing || !status?.configuredPath}
                onClick={() => {
                  setPath('');
                  applyPath('');
                }}
                title={pick(
                  lang,
                  'مسح المسار المهيأ يدوياً',
                  'Clear the manually configured converter path',
                )}
              >
                {pick(lang, 'مسح التجاوز التلقائي', 'Clear manual override')}
              </button>
            </div>
          </section>

          {error ? (
            <div className="rounded-sm border border-error/50 bg-error-container/25 px-gutter-md py-gutter-sm flex items-start gap-gutter-sm">
              <Icon name="error" className="text-title-md text-error shrink-0 mt-0.5" />
              <p className="font-body text-body-md text-on-error-container break-words" dir="auto">
                {error}
              </p>
            </div>
          ) : null}

          <p className="font-body text-body-md text-on-surface-variant/80">
            {pick(
              lang,
              'أمثلة مدعومة: ODA File Converter أو accoreconsole.exe (AutoCAD) أو dwg2dxf. لا يتم تعديل ملف DWG الأصلي أبداً؛ تتم القراءة من نسخة مؤقتة داخل بيانات التطبيق.',
              'Supported examples: ODA File Converter, accoreconsole.exe (AutoCAD) or dwg2dxf. The original DWG is never modified; conversion works on a temporary copy inside app data.',
            )}
          </p>
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between gap-gutter-sm px-gutter-lg py-gutter-sm border-t border-outline bg-surface-container-low shrink-0">
          <span
            className="font-mono text-mono-sm text-on-surface-variant truncate"
            dir="ltr"
            title={filePath}
          >
            {filePath}
          </span>
          <button
            type="button"
            className="px-3 py-1.5 rounded-sm bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors shrink-0 disabled:opacity-40"
            onClick={onClose}
            disabled={busy}
          >
            {pick(lang, 'إلغاء', 'Cancel')}
          </button>
        </div>
      </div>
    </div>
  );
}
