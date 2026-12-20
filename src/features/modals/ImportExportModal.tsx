// Import / Export modal: full application backups (create, list, restore, reveal)
// and per-project JSON snapshot exports. Backups live in APP_DATA_DIR/backups and
// are created/restored exclusively through the Rust core bridge.

import { useCallback, useEffect, useState } from 'react';
import { bridge } from '../../lib/bridge';
import { formatBytes, formatInt, formatStampDateTime } from '../../lib/format';
import { pick } from '../../lib/i18n';
import type { BackupEntry, ProjectSummary } from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { usePrefsStore } from '../../stores/prefsStore';
import { useBookmarksStore } from '../../stores/bookmarksStore';
import { useProjectsStore } from '../../stores/projectsStore';
import { useTabsStore } from '../../stores/tabsStore';
import { Icon } from '../../components/Icon';
import { Modal } from '../../components/Modal';

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export function ImportExportModal() {
  const lang = useAppStore((s) => s.lang);
  const setModal = useAppStore((s) => s.setModal);
  const pushToast = useAppStore((s) => s.pushToast);
  const bootstrap = useAppStore((s) => s.bootstrap);
  const refreshDbStatus = useAppStore((s) => s.refreshDbStatus);

  const projects = useProjectsStore((s) => s.projects);
  const loadProjects = useProjectsStore((s) => s.load);

  const [backups, setBackups] = useState<BackupEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [restoringPath, setRestoringPath] = useState<string | null>(null);
  const [confirmRestore, setConfirmRestore] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [exportingProject, setExportingProject] = useState<string | null>(null);

  const close = () => setModal(null);

  const loadBackups = useCallback(async () => {
    setLoading(true);
    try {
      const list = await bridge.backups.list();
      setBackups(list);
      setListError(null);
    } catch (e) {
      setBackups([]);
      setListError(errorText(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadBackups();
  }, [loadBackups]);

  const createFull = async () => {
    if (creating) return;
    setCreating(true);
    setActionError(null);
    try {
      const entry = await bridge.backups.createFull();
      pushToast(
        'success',
        pick(lang, `تم إنشاء نسخة احتياطية كاملة: ${entry.name}`, `Full backup created: ${entry.name}`),
      );
      await loadBackups();
    } catch (e) {
      const msg = errorText(e);
      setActionError(msg);
      pushToast('error', `${pick(lang, 'تعذّر إنشاء النسخة الاحتياطية', 'Could not create backup')}: ${msg}`);
    } finally {
      setCreating(false);
    }
  };

  const restore = async (entry: BackupEntry) => {
    if (restoringPath) return;
    setRestoringPath(entry.path);
    setActionError(null);
    try {
      await bridge.backups.restore(entry.path);
      setConfirmRestore(null);
      pushToast(
        'success',
        pick(lang, 'تمت استعادة النسخة الاحتياطية — جارٍ إعادة تحميل البيانات', 'Backup restored — reloading data'),
      );
      // Reload every store because the database file was swapped underneath.
      await Promise.allSettled([
        bootstrap(),
        loadProjects(),
        useBookmarksStore.getState().load(),
        usePrefsStore.getState().hydrate(),
        useTabsStore.getState().hydrate(),
        refreshDbStatus(),
      ]);
      await loadBackups();
    } catch (e) {
      const msg = errorText(e);
      setActionError(msg);
      pushToast('error', `${pick(lang, 'تعذّرت الاستعادة', 'Restore failed')}: ${msg}`);
    } finally {
      setRestoringPath(null);
    }
  };

  const exportProject = async (p: ProjectSummary) => {
    if (exportingProject) return;
    setExportingProject(p.project);
    setActionError(null);
    try {
      const path = await bridge.projects.exportBackup(p.project);
      pushToast(
        'success',
        pick(lang, `تم تصدير نسخة المشروع «${p.project}»: ${path}`, `Project "${p.project}" snapshot exported: ${path}`),
      );
      await loadBackups();
    } catch (e) {
      const msg = errorText(e);
      setActionError(msg);
      pushToast('error', `${pick(lang, 'تعذّر تصدير المشروع', 'Could not export project')}: ${msg}`);
    } finally {
      setExportingProject(null);
    }
  };

  const reveal = (path: string) => {
    void bridge.platform.revealInFileManager(path).catch((e) => {
      pushToast('error', `${pick(lang, 'تعذّر الإظهار في المستكشف', 'Could not reveal in File Explorer')}: ${errorText(e)}`);
    });
  };

  const fullBackups = backups.filter((b) => b.kind === 'full');
  const projectBackups = backups.filter((b) => b.kind !== 'full');

  const renderBackupRow = (entry: BackupEntry) => {
    const isFull = entry.kind === 'full';
    const confirming = confirmRestore === entry.path;
    const busy = restoringPath === entry.path;
    return (
      <div
        key={`${entry.kind}-${entry.path}-${entry.created}`}
        className="px-gutter-md py-gutter-sm rounded-md bg-surface-container-low border border-outline flex flex-col gap-gutter-sm"
      >
        <div className="flex flex-wrap items-start justify-between gap-gutter-sm">
          <div className="flex items-start gap-gutter-sm min-w-0">
            <span
              className={`w-8 h-8 rounded-sm border flex items-center justify-center shrink-0 ${
                isFull
                  ? 'bg-primary-container text-on-primary-container border-primary'
                  : 'bg-secondary-container text-on-secondary-container border-secondary'
              }`}
            >
              <Icon name={isFull ? 'inventory_2' : 'folder_zip'} className="text-title-md" />
            </span>
            <div className="flex flex-col min-w-0">
              <span className="font-label text-label-md text-on-surface truncate" dir="ltr" title={entry.name}>
                {entry.name}
              </span>
              <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr" title={entry.path}>
                {entry.path}
              </span>
              <span className="flex flex-wrap items-center gap-gutter-xs pt-0.5 font-mono text-mono-sm text-on-surface-variant">
                <span
                  className={`px-gutter-xs py-0 rounded-sm border font-label text-[10px] ${
                    isFull
                      ? 'bg-primary-container text-on-primary-container border-primary'
                      : 'bg-surface-container border-outline text-secondary'
                  }`}
                >
                  {isFull ? pick(lang, 'نسخة كاملة', 'Full backup') : pick(lang, 'نسخة مشروع', 'Project snapshot')}
                </span>
                {entry.project ? (
                  <span className="px-gutter-xs py-0 rounded-sm bg-surface-container border border-outline text-on-surface" dir="auto">
                    {entry.project}
                  </span>
                ) : null}
                <span className="tnum" dir="ltr">{formatStampDateTime(entry.created)}</span>
                <span className="tnum" dir="ltr">{formatBytes(entry.size)}</span>
              </span>
            </div>
          </div>

          <div className="flex items-center gap-gutter-xs shrink-0">
            <button
              type="button"
              onClick={() => reveal(entry.path)}
              title={pick(lang, 'إظهار في المستكشف', 'Reveal in File Explorer')}
              className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface hover:border-secondary font-label text-label-sm transition-colors duration-state-change cursor-pointer"
            >
              <Icon name="folder_open" className="text-label-md text-secondary" />
              <span>{pick(lang, 'إظهار', 'Reveal')}</span>
            </button>
            {isFull && !confirming ? (
              <button
                type="button"
                disabled={Boolean(restoringPath)}
                onClick={() => setConfirmRestore(entry.path)}
                className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-warning text-warning hover:bg-warning hover:text-on-warning font-label text-label-sm transition-colors duration-state-change cursor-pointer disabled:opacity-50"
              >
                <Icon name="settings_backup_restore" className="text-label-md" />
                <span>{pick(lang, 'استعادة', 'Restore')}</span>
              </button>
            ) : null}
          </div>
        </div>

        {isFull && confirming ? (
          <div className="px-gutter-sm py-gutter-xs rounded-sm bg-warning/10 border border-warning flex flex-wrap items-center justify-between gap-gutter-sm">
            <span className="font-label text-label-sm text-warning flex items-start gap-gutter-xs">
              <Icon name="warning" className="text-title-md shrink-0" />
              <span>
                {pick(
                  lang,
                  'سيتم استبدال قاعدة البيانات والإعدادات والأغلفة الحالية بمحتوى هذه النسخة. هل أنت متأكد؟',
                  'The current database, settings and covers will be replaced with this backup. Are you sure?',
                )}
              </span>
            </span>
            <span className="flex items-center gap-gutter-xs shrink-0">
              <button
                type="button"
                disabled={busy}
                onClick={() => void restore(entry)}
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-0.5 rounded-sm bg-error text-on-error hover:bg-error/85 font-label text-label-sm transition-colors duration-state-change cursor-pointer disabled:opacity-50"
              >
                <Icon name={busy ? 'hourglass_top' : 'restore'} className="text-label-md" />
                <span>{busy ? pick(lang, 'جارٍ الاستعادة...', 'Restoring...') : pick(lang, 'تأكيد الاستعادة', 'Confirm restore')}</span>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => setConfirmRestore(null)}
                className="px-gutter-md py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-sm cursor-pointer disabled:opacity-50"
              >
                {pick(lang, 'إلغاء', 'Cancel')}
              </button>
            </span>
          </div>
        ) : null}
      </div>
    );
  };

  return (
    <Modal
      title={pick(lang, 'استيراد / تصدير', 'Import / Export')}
      subtitle="backup --full --projects"
      icon="sync_alt"
      iconClass="text-secondary"
      onClose={close}
      maxWidthClass="max-w-3xl"
      footer={
        <>
          <span className="me-auto font-mono text-mono-sm text-on-surface-variant tnum" dir="ltr">
            {formatInt(fullBackups.length)} full · {formatInt(projectBackups.length)} project
          </span>
          <button
            type="button"
            onClick={close}
            className="px-gutter-md py-gutter-xs rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-outline-variant font-label text-label-md transition-colors duration-state-change cursor-pointer"
          >
            {pick(lang, 'إغلاق', 'Close')}
          </button>
        </>
      }
    >
      {/* Create full backup */}
      <div className="p-gutter-md rounded-md bg-surface-container-low border border-primary flex flex-wrap items-center justify-between gap-gutter-md">
        <div className="flex items-start gap-gutter-sm min-w-0">
          <span className="w-9 h-9 rounded bg-primary-container text-on-primary-container flex items-center justify-center shrink-0">
            <Icon name="inventory_2" className="text-title-md" />
          </span>
          <div className="flex flex-col gap-0.5 min-w-0">
            <span className="font-label text-label-md text-on-surface">
              {pick(lang, 'نسخة احتياطية كاملة للمنظومة', 'Full application backup')}
            </span>
            <span className="font-label text-label-sm text-on-surface-variant">
              {pick(
                lang,
                'تضم قاعدة SQLite والإعدادات والأغلفة في مجلد واحد قابل للاستعادة لاحقًا.',
                'Bundles the SQLite database, config and covers into one restorable folder.',
              )}
            </span>
          </div>
        </div>
        <button
          type="button"
          disabled={creating}
          onClick={() => void createFull()}
          className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-xs rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50 shrink-0"
        >
          <Icon name={creating ? 'hourglass_top' : 'add_box'} className="text-label-lg" />
          <span>{creating ? pick(lang, 'جارٍ الإنشاء...', 'Creating...') : pick(lang, 'إنشاء نسخة كاملة الآن', 'Create full backup now')}</span>
        </button>
      </div>

      {actionError || listError ? (
        <div className="p-gutter-sm rounded bg-error-container/40 border border-error text-on-error-container font-label text-label-sm flex items-start gap-gutter-sm" role="alert">
          <Icon name="error" className="text-title-md text-error shrink-0" />
          <span className="break-words">{actionError ?? listError}</span>
        </div>
      ) : null}

      {/* Full backups list */}
      <section className="flex flex-col gap-gutter-sm">
        <div className="flex items-center justify-between gap-gutter-sm">
          <h3 className="font-headline text-title-md text-on-surface inline-flex items-center gap-gutter-xs">
            <Icon name="inventory_2" className="text-title-md text-primary" />
            <span>{pick(lang, 'النسخ الكاملة القابلة للاستعادة', 'Restorable full backups')}</span>
          </h3>
          <button
            type="button"
            disabled={loading}
            onClick={() => void loadBackups()}
            className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-sm transition-colors duration-state-change cursor-pointer disabled:opacity-50"
          >
            <Icon name="refresh" className={`text-label-md ${loading ? 'animate-spin' : ''}`} />
            <span>{pick(lang, 'تحديث', 'Refresh')}</span>
          </button>
        </div>
        {loading ? (
          <div className="p-gutter-lg rounded-md bg-surface-container-low border border-outline flex items-center justify-center gap-gutter-sm text-on-surface-variant">
            <Icon name="progress_activity" className="text-title-md text-secondary animate-spin" />
            <span className="font-mono text-mono-sm">{pick(lang, 'جارٍ قراءة النسخ الاحتياطية...', 'Reading backups...')}</span>
          </div>
        ) : fullBackups.length === 0 ? (
          <div className="p-gutter-lg rounded-md bg-surface-container-low border border-dashed border-outline-variant text-center font-label text-label-md text-on-surface-variant">
            {pick(lang, 'لا توجد نسخ كاملة بعد — أنشئ أول نسخة احتياطية من الزر أعلاه.', 'No full backups yet — create your first backup above.')}
          </div>
        ) : (
          <div className="flex flex-col gap-gutter-xs">{fullBackups.map(renderBackupRow)}</div>
        )}
      </section>

      {/* Project snapshots */}
      <section className="flex flex-col gap-gutter-sm">
        <h3 className="font-headline text-title-md text-on-surface inline-flex items-center gap-gutter-xs">
          <Icon name="folder_zip" className="text-title-md text-secondary" />
          <span>{pick(lang, 'لقطات المشاريع (JSON)', 'Project snapshots (JSON)')}</span>
        </h3>

        {projects.length > 0 ? (
          <div className="p-gutter-sm rounded-md bg-surface-container-low border border-outline flex flex-col gap-gutter-xs">
            <span className="font-label text-label-sm text-on-surface-variant">
              {pick(lang, 'تصدير لقطة فورية لمشروع:', 'Export a snapshot of a project now:')}
            </span>
            <div className="flex flex-wrap gap-gutter-xs">
              {projects.map((p) => {
                const busy = exportingProject === p.project;
                return (
                  <button
                    key={p.project}
                    type="button"
                    disabled={Boolean(exportingProject)}
                    onClick={() => void exportProject(p)}
                    className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary font-label text-label-sm transition-colors duration-state-change cursor-pointer disabled:opacity-50"
                  >
                    <Icon name={busy ? 'hourglass_top' : 'download'} className="text-label-md text-secondary" />
                    <span>{p.project}</span>
                  </button>
                );
              })}
            </div>
          </div>
        ) : null}

        {projectBackups.length === 0 ? (
          <div className="p-gutter-lg rounded-md bg-surface-container-low border border-dashed border-outline-variant text-center font-label text-label-md text-on-surface-variant">
            {pick(lang, 'لا توجد لقطات مشاريع بعد.', 'No project snapshots yet.')}
          </div>
        ) : (
          <div className="flex flex-col gap-gutter-xs">{projectBackups.map(renderBackupRow)}</div>
        )}

        <p className="font-label text-label-sm text-on-surface-variant">
          {pick(
            lang,
            'لقطات المشاريع تُحفظ في مجلد backups/projects داخل بيانات التطبيق. استعادة النسخ الكاملة فقط تعيد قاعدة البيانات والإعدادات؛ لاستعادة مشروع فردي انسخ مجلده يدويًا إلى LOG.',
            'Project snapshots are stored under backups/projects inside the app data folder. Only full backups restore the database and settings; to restore a single project, copy its folder into LOG manually.',
          )}
        </p>
      </section>
    </Modal>
  );
}
