// Local modal: Delete projects with two explicit modes —
//  • Hibernate: renames the folder to `.<name>` (hidden) and removes it from the index.
//  • Deep Delete: moves the folder to the OS Recycle Bin and purges all DB rows.

import { useState } from 'react';
import { pick } from '../../lib/i18n';
import { useAppStore } from '../../stores/app';
import { useProjectsStore } from '../../stores/projectsStore';
import { useTabsStore } from '../../stores/tabsStore';
import { Icon } from '../../components/Icon';
import { Modal } from '../../components/Modal';

export interface DeleteProjectModalProps {
  projects: string[];
  onClose: () => void;
  onDeleted?: (projects: string[]) => void;
}

type DeleteMode = 'hibernate' | 'deep';

export function DeleteProjectModal({ projects, onClose, onDeleted }: DeleteProjectModalProps) {
  const lang = useAppStore((s) => s.lang);
  const hibernate = useProjectsStore((s) => s.hibernate);
  const deleteProjects = useProjectsStore((s) => s.deleteProjects);
  const closeTabsForProject = useTabsStore((s) => s.closeTabsForProject);

  const [mode, setMode] = useState<DeleteMode>('hibernate');
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  const single = projects.length === 1 ? projects[0] : null;
  const none = projects.length === 0;

  const confirm = async () => {
    if (busy || none) return;
    setBusy(true);
    setFailure(null);
    if (mode === 'hibernate') {
      const hibernated: string[] = [];
      for (const name of projects) {
        const result = await hibernate(name);
        if (result) {
          hibernated.push(name);
          closeTabsForProject(name);
        }
      }
      setBusy(false);
      if (hibernated.length > 0) {
        onDeleted?.(hibernated);
        if (hibernated.length === projects.length) {
          onClose();
        } else {
          setFailure(
            pick(
              lang,
              `تم تجميد ${hibernated.length} من ${projects.length} مشروع. راجع الإشعارات للمشاريع المتبقية.`,
              `Hibernated ${hibernated.length} of ${projects.length} projects. Check notifications for failures.`,
            ),
          );
        }
      } else {
        setFailure(pick(lang, 'تعذّر تجميد المشروع. راجع الإشعارات للأسباب.', 'Could not hibernate the project. Check notifications.'));
      }
      return;
    }
    const result = await deleteProjects(projects);
    setBusy(false);
    if (!result) {
      setFailure(pick(lang, 'تعذّر حذف المشروع. راجع الإشعارات للأسباب.', 'Could not delete the project. Check notifications.'));
      return;
    }
    for (const name of result.deleted) closeTabsForProject(name);
    if (result.deleted.length > 0) onDeleted?.(result.deleted);
    if (result.failed.length > 0) {
      setFailure(
        result.failed
          .map((f) => `${f.project}: ${f.error}`)
          .join(' · '),
      );
    } else {
      onClose();
    }
  };

  return (
    <Modal
      title={single ? `${pick(lang, 'حذف المشروع', 'Delete project')}: ${single}` : pick(lang, `حذف ${projects.length} مشاريع`, `Delete ${projects.length} projects`)}
      subtitle="rm --interactive // hibernate | deep-delete"
      icon="delete"
      iconClass="text-error"
      onClose={onClose}
      maxWidthClass="max-w-xl"
      footer={
        <>
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            className="px-gutter-md py-gutter-xs rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-outline-variant font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
          >
            {pick(lang, 'إلغاء', 'Cancel')}
          </button>
          <button
            type="button"
            onClick={() => void confirm()}
            disabled={busy || none}
            className={`inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-xs rounded-sm font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50 ${
              mode === 'deep'
                ? 'bg-error text-on-error hover:bg-error/85'
                : 'bg-warning text-on-warning hover:bg-warning/85'
            }`}
          >
            <Icon name={busy ? 'hourglass_top' : mode === 'deep' ? 'delete_forever' : 'ac_unit'} className="text-label-lg" />
            <span>
              {busy
                ? pick(lang, 'جارٍ التنفيذ...', 'Working...')
                : mode === 'deep'
                  ? pick(lang, 'حذف نهائي إلى سلة المحذوفات', 'Deep delete to Recycle Bin')
                  : pick(lang, 'تجميد المشروع', 'Hibernate project')}
            </span>
          </button>
        </>
      }
    >
      {single ? (
        <div className="px-gutter-md py-gutter-sm rounded bg-surface-container-low border border-outline font-mono text-mono-md text-secondary flex items-center gap-gutter-sm" dir="ltr">
          <Icon name="folder" className="text-title-md text-primary" />
          <span className="truncate">root@rasd:~/{single}</span>
        </div>
      ) : (
        <div className="flex flex-wrap gap-gutter-xs">
          {projects.map((name) => (
            <span
              key={name}
              className="px-gutter-sm py-0.5 rounded-sm bg-surface-container-low border border-outline font-mono text-mono-sm text-secondary"
              dir="ltr"
            >
              {name}
            </span>
          ))}
        </div>
      )}

      <div className="flex flex-col gap-gutter-sm" role="radiogroup" aria-label={pick(lang, 'طريقة الحذف', 'Delete mode')}>
        <button
          type="button"
          role="radio"
          aria-checked={mode === 'hibernate'}
          onClick={() => setMode('hibernate')}
          className={`p-gutter-md rounded-md border text-start flex items-start gap-gutter-md transition-colors duration-state-change cursor-pointer ${
            mode === 'hibernate'
              ? 'bg-surface-container-high border-warning'
              : 'bg-surface-container-low border-outline hover:border-outline-variant'
          }`}
        >
          <span
            className={`mt-0.5 w-4 h-4 rounded-full border-2 flex items-center justify-center shrink-0 ${
              mode === 'hibernate' ? 'border-warning' : 'border-outline-variant'
            }`}
            aria-hidden="true"
          >
            {mode === 'hibernate' ? <span className="w-2 h-2 rounded-full bg-warning" /> : null}
          </span>
          <span className="flex flex-col gap-gutter-xs min-w-0">
            <span className="flex items-center gap-gutter-xs font-headline text-title-md text-on-surface">
              <Icon name="ac_unit" className="text-title-md text-warning" />
              {pick(lang, 'تجميد (إخفاء مؤقت)', 'Hibernate (hide temporarily)')}
            </span>
            <span className="font-body text-body-md text-on-surface-variant">
              {pick(
                lang,
                'يُعاد تسمية مجلد المشروع إلى اسم مخفي يبدأ بنقطة (.<name>) وتُزال بياناته من الفهرس مع الاحتفاظ بالملفات على القرص للإحياء لاحقًا.',
                'Renames the project folder to a hidden dot-name (.<name>) and removes it from the index. Files stay on disk for later revival.',
              )}
            </span>
            <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
              LOG/{single ?? '<project>'} → LOG/.{single ?? '<project>'}
            </span>
          </span>
        </button>

        <button
          type="button"
          role="radio"
          aria-checked={mode === 'deep'}
          onClick={() => setMode('deep')}
          className={`p-gutter-md rounded-md border text-start flex items-start gap-gutter-md transition-colors duration-state-change cursor-pointer ${
            mode === 'deep'
              ? 'bg-surface-container-high border-error'
              : 'bg-surface-container-low border-outline hover:border-outline-variant'
          }`}
        >
          <span
            className={`mt-0.5 w-4 h-4 rounded-full border-2 flex items-center justify-center shrink-0 ${
              mode === 'deep' ? 'border-error' : 'border-outline-variant'
            }`}
            aria-hidden="true"
          >
            {mode === 'deep' ? <span className="w-2 h-2 rounded-full bg-error" /> : null}
          </span>
          <span className="flex flex-col gap-gutter-xs min-w-0">
            <span className="flex items-center gap-gutter-xs font-headline text-title-md text-on-surface">
              <Icon name="delete_forever" className="text-title-md text-error" />
              {pick(lang, 'حذف عميق (سلة محذوفات النظام)', 'Deep delete (OS Recycle Bin)')}
            </span>
            <span className="font-body text-body-md text-on-surface-variant">
              {pick(
                lang,
                'يُنقل مجلد المشروع إلى سلة محذوفات Windows، وتُحذف كل صفوفه من قاعدة البيانات: الملفات، الوسوم، المفضلة، الغلاف المخصص، الإشارات والأدوات المرتبطة به.',
                'Moves the project folder to the Windows Recycle Bin and purges every DB row: files, tags, favorites, custom cover, bookmarks and tools scoped to it.',
              )}
            </span>
          </span>
        </button>
      </div>

      {failure ? (
        <div className="p-gutter-sm rounded bg-error-container/40 border border-error text-on-error-container font-label text-label-sm flex items-start gap-gutter-sm">
          <Icon name="error" className="text-title-md text-error shrink-0" />
          <span>{failure}</span>
        </div>
      ) : null}
    </Modal>
  );
}
