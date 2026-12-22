// Save Path (LOG root) modal: shows the current LOG root, lets the user move it
// to a new folder (rebase report shown after success) or restore the default path.
// All work is done by the Rust core (`change_log_path`); the UI never writes files.

import { useState, type FormEvent } from 'react';
import { bridge } from '../../lib/bridge';
import { displayPath, formatInt } from '../../lib/format';
import { pick } from '../../lib/i18n';
import type { ChangeLogPathResult } from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { useProjectsStore } from '../../stores/projectsStore';
import { Icon } from '../../components/Icon';
import { Modal } from '../../components/Modal';

export function ChangeLogPathModal() {
  const lang = useAppStore((s) => s.lang);
  const setModal = useAppStore((s) => s.setModal);
  const appInfo = useAppStore((s) => s.appInfo);
  const pushToast = useAppStore((s) => s.pushToast);

  const logRoot = useProjectsStore((s) => s.logRoot);
  const changeLogPath = useProjectsStore((s) => s.changeLogPath);

  const [newPath, setNewPath] = useState('');
  const [busy, setBusy] = useState(false);
  const [picking, setPicking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ChangeLogPathResult | null>(null);

  const close = () => setModal(null);
  const currentRoot = displayPath(result?.logRoot || logRoot || appInfo?.logRoot);
  const isCustom = result ? result.custom : Boolean(appInfo?.customLogPath);

  const apply = async (raw: string) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const res = await changeLogPath(raw.trim());
      if (!res) {
        setError(pick(lang, 'تعذّر تحديث مسار الحفظ. تحقّق من المسار وصلاحيات الكتابة.', 'Could not update the save path. Check the path and write permissions.'));
        return;
      }
      setResult(res);
      setNewPath('');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = newPath.trim();
    if (!trimmed) {
      setError(pick(lang, 'أدخل مسارًا جديدًا أو استخدم زر استعادة المسار الافتراضي.', 'Enter a new path or use Restore default path.'));
      return;
    }
    if (currentRoot && trimmed === currentRoot) {
      setError(pick(lang, 'هذا هو المسار الحالي بالفعل.', 'That is already the current path.'));
      return;
    }
    void apply(trimmed);
  };

  const restoreDefault = () => {
    if (busy) return;
    void apply('');
  };

  const openFolder = (target: string) => {
    void bridge.platform.openExternal(target).catch((e) => {
      pushToast('error', `${pick(lang, 'تعذّر فتح المجلد', 'Could not open folder')}: ${e instanceof Error ? e.message : String(e)}`);
    });
  };

  const browseFolder = async () => {
    if (busy || picking) return;
    setPicking(true);
    setError(null);
    try {
      const picked = await bridge.platform.pickFolder(
        pick(lang, 'اختر مجلد الحفظ (LOG)', 'Select LOG folder'),
        newPath.trim() || currentRoot || null,
      );
      if (picked) {
        setNewPath(picked);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setPicking(false);
    }
  };

  const report = result?.report ?? null;
  const hasReport =
    report != null &&
    (report.rebasedProjects > 0 ||
      report.updatedFiles > 0 ||
      report.updatedTags > 0 ||
      report.updatedFavorites > 0 ||
      report.updatedLinks > 0 ||
      report.updatedHistory > 0 ||
      report.skippedMissingProjects.length > 0);

  return (
    <Modal
      title={pick(lang, 'مسار الحفظ (LOG)', 'Save Path (LOG)')}
      subtitle="config --log-root --rebase-index"
      icon="folder_open"
      iconClass="text-secondary"
      onClose={close}
      maxWidthClass="max-w-2xl"
      footer={
        <>
          <button
            type="button"
            disabled={busy}
            onClick={restoreDefault}
            className="me-auto inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-secondary font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
          >
            <Icon name="settings_backup_restore" className="text-label-lg text-secondary" />
            <span>{pick(lang, 'استعادة المسار الافتراضي', 'Restore default path')}</span>
          </button>
          <button
            type="button"
            onClick={close}
            disabled={busy}
            className="px-gutter-md py-gutter-xs rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-outline-variant font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
          >
            {pick(lang, 'إغلاق', 'Close')}
          </button>
          <button
            type="submit"
            form="log-path-form"
            disabled={busy || !newPath.trim()}
            className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-xs rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
          >
            <Icon name={busy ? 'hourglass_top' : 'drive_file_move'} className="text-label-lg" />
            <span>{busy ? pick(lang, 'جارٍ إعادة الربط...', 'Rebasing...') : pick(lang, 'تطبيق ونقل الفهرس', 'Apply & Rebase Index')}</span>
          </button>
        </>
      }
    >
      {/* Current path */}
      <div className="p-gutter-md rounded-md bg-surface-container-low border border-outline flex flex-col gap-gutter-sm">
        <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
          <span className="font-mono text-mono-sm text-secondary" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
            {pick(lang, 'مسار الحفظ الحالي', '// CURRENT LOG ROOT')}
          </span>
          <span
            className={`px-gutter-sm py-0.5 rounded-sm border font-label text-label-sm ${
              isCustom
                ? 'bg-warning/15 text-warning border-warning'
                : 'bg-primary-container text-on-primary-container border-primary'
            }`}
          >
            {isCustom ? pick(lang, 'مسار مخصص', 'Custom path') : pick(lang, 'المسار الافتراضي', 'Default path')}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-gutter-sm">
          <span className="flex-1 min-w-0 font-mono text-mono-md text-on-surface break-all" dir="ltr">
            {currentRoot || '—'}
          </span>
          {currentRoot ? (
            <>
              <button
                type="button"
                onClick={() => openFolder(currentRoot)}
                title={pick(lang, 'فتح المجلد', 'Open folder')}
                className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary font-label text-label-sm cursor-pointer"
              >
                <Icon name="open_in_new" className="text-label-md text-secondary" />
                <span>{pick(lang, 'فتح', 'Open')}</span>
              </button>
              <button
                type="button"
                onClick={() => {
                  void bridge.platform.revealInFileManager(currentRoot).catch((e) => {
                    pushToast('error', `${pick(lang, 'تعذّر الإظهار في المستكشف', 'Could not reveal')}: ${e instanceof Error ? e.message : String(e)}`);
                  });
                }}
                title={pick(lang, 'إظهار في المستكشف', 'Reveal in File Explorer')}
                className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary font-label text-label-sm cursor-pointer"
              >
                <Icon name="folder_open" className="text-label-md text-secondary" />
                <span>{pick(lang, 'إظهار', 'Reveal')}</span>
              </button>
            </>
          ) : null}
        </div>
      </div>

      {/* New path form */}
      <form id="log-path-form" onSubmit={submit} className="flex flex-col gap-gutter-sm">
        <label htmlFor="log-path-input" className="font-label text-label-md text-on-surface">
          {pick(lang, 'المسار الجديد لمجلد المشاريع', 'New LOG folder path')}
        </label>
        <div className="flex items-stretch gap-gutter-sm">
          <input
            id="log-path-input"
            type="text"
            value={newPath}
            onChange={(e) => {
              setNewPath(e.target.value);
              if (error) setError(null);
            }}
            placeholder={pick(lang, 'مثال: D:\\Projects\\RasdLOG', 'e.g. D:\\Projects\\RasdLOG')}
            dir="ltr"
            spellCheck={false}
            autoComplete="off"
            disabled={busy || picking}
            className="flex-1 min-w-0 rounded bg-surface border border-outline px-gutter-md py-gutter-sm font-mono text-mono-md text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none disabled:opacity-60"
          />
          <button
            type="button"
            onClick={() => void browseFolder()}
            disabled={busy || picking}
            title={pick(lang, 'استعراض لاختيار مجلد الحفظ', 'Browse for a LOG folder')}
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-container-high border border-outline text-on-surface hover:border-secondary font-label text-label-md transition-colors duration-state-change shrink-0 cursor-pointer disabled:opacity-50"
          >
            <Icon name={picking ? 'hourglass_top' : 'folder_open'} className="text-label-lg text-secondary" />
            <span>{pick(lang, 'استعراض', 'Browse')}</span>
          </button>
        </div>
        <p className="font-label text-label-sm text-on-surface-variant">
          {pick(
            lang,
            'سيُنشأ المجلد إن لم يكن موجودًا، ثم يُحدَّث config.json وتُعاد ربط مسارات المشاريع والملفات والوسوم والمفضلة وسجل الفتح في قاعدة البيانات تلقائيًا.',
            'The folder is created if missing, config.json is updated, and project paths, files, tags, favorites and open history are rebased in the database automatically.',
          )}
        </p>
      </form>

      {error ? (
        <div className="p-gutter-sm rounded bg-error-container/40 border border-error text-on-error-container font-label text-label-sm flex items-start gap-gutter-sm" role="alert">
          <Icon name="error" className="text-title-md text-error shrink-0" />
          <span className="break-words">{error}</span>
        </div>
      ) : null}

      {/* Rebase report */}
      {result && report ? (
        <div className="p-gutter-md rounded-md bg-primary-container/30 border border-primary flex flex-col gap-gutter-sm">
          <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
            <span className="inline-flex items-center gap-gutter-xs font-label text-label-md text-primary">
              <Icon name="check_circle" className="text-title-md" />
              <span>
                {result.custom
                  ? pick(lang, 'تم تحديث مسار الحفظ وإعادة ربط الفهرس', 'Save path updated and index rebased')
                  : pick(lang, 'تمت استعادة المسار الافتراضي وإعادة الربط', 'Default path restored and index rebased')}
              </span>
            </span>
            <span className="font-mono text-mono-sm text-on-surface-variant break-all" dir="ltr">
              {displayPath(result.logRoot)}
            </span>
          </div>

          {hasReport ? (
            <>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-gutter-xs font-mono text-mono-sm">
                {[
                  { label: pick(lang, 'مشاريع', 'Projects'), value: report.rebasedProjects, color: 'text-primary' },
                  { label: pick(lang, 'ملفات', 'Files'), value: report.updatedFiles, color: 'text-secondary' },
                  { label: pick(lang, 'وسوم', 'Tags'), value: report.updatedTags, color: 'text-secondary' },
                  { label: pick(lang, 'مفضلة', 'Favorites'), value: report.updatedFavorites, color: 'text-warning' },
                  { label: pick(lang, 'روابط', 'Links'), value: report.updatedLinks, color: 'text-secondary' },
                  { label: pick(lang, 'سجل الفتح', 'History'), value: report.updatedHistory, color: 'text-secondary' },
                ].map((row) => (
                  <div key={row.label} className="px-gutter-sm py-gutter-xs rounded-sm bg-surface-container border border-outline flex items-center justify-between gap-gutter-sm">
                    <span className="text-on-surface-variant">{row.label}</span>
                    <span className={`${row.color} tnum`} dir="ltr">{formatInt(row.value)}</span>
                  </div>
                ))}
              </div>
              {report.skippedMissingProjects.length > 0 ? (
                <div className="px-gutter-sm py-gutter-xs rounded-sm bg-warning/10 border border-warning flex flex-col gap-gutter-xs">
                  <span className="font-label text-label-sm text-warning">
                    {pick(
                      lang,
                      'مشاريع غير موجودة في المسار الجديد وتم تخطيها:',
                      'Projects missing at the new path were skipped:',
                    )}
                  </span>
                  <span className="font-mono text-mono-sm text-on-surface break-words" dir="auto">
                    {report.skippedMissingProjects.join(' · ')}
                  </span>
                </div>
              ) : null}
            </>
          ) : (
            <span className="font-label text-label-sm text-on-surface-variant">
              {pick(lang, 'لم تكن هناك حاجة لتغيير أي مسار مسجل.', 'No stored paths needed rebasing.')}
            </span>
          )}
        </div>
      ) : null}
    </Modal>
  );
}
