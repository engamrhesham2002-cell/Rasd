// Global modal: create a new project folder inside the real LOG root via the Rust core,
// then close and open it in a workspace tab.

import { useEffect, useRef, useState, type FormEvent } from 'react';
import { pick } from '../../lib/i18n';
import { useAppStore } from '../../stores/app';
import { useProjectsStore } from '../../stores/projectsStore';
import { useTabsStore } from '../../stores/tabsStore';
import { Icon } from '../../components/Icon';
import { Modal } from '../../components/Modal';

export function NewProjectModal() {
  const lang = useAppStore((s) => s.lang);
  const setModal = useAppStore((s) => s.setModal);
  const logRoot = useProjectsStore((s) => s.logRoot);
  const createProject = useProjectsStore((s) => s.createProject);
  const openProject = useTabsStore((s) => s.openProject);

  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const t = window.setTimeout(() => inputRef.current?.focus(), 20);
    return () => window.clearTimeout(t);
  }, []);

  const close = () => setModal(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = name.trim();
    if (!trimmed || busy) {
      if (!trimmed) setError(pick(lang, 'أدخل اسم المشروع', 'Enter a project name'));
      return;
    }
    if (/[<>:"/\\|?*\u0000-\u001f]/.test(trimmed)) {
      setError(
        pick(
          lang,
          'اسم المشروع يحتوي على رموز غير مسموحة ( < > : " / \\ | ? * ).',
          'Project name contains invalid characters ( < > : " / \\ | ? * ).',
        ),
      );
      return;
    }
    if (trimmed.startsWith('.')) {
      setError(pick(lang, 'لا يبدأ اسم المشروع بنقطة.', 'Project name cannot start with a dot.'));
      return;
    }
    setBusy(true);
    setError(null);
    const created = await createProject(trimmed);
    setBusy(false);
    if (!created) {
      setError(
        pick(
          lang,
          'تعذّر إنشاء المشروع. قد يكون الاسم مستخدمًا أو مجلد LOG غير قابل للكتابة.',
          'Could not create the project. The name may already exist or the LOG folder is not writable.',
        ),
      );
      return;
    }
    setModal(null);
    openProject(created.project);
  };

  const cleanPreview = name.trim() || '<project-name>';

  return (
    <Modal
      title={pick(lang, 'مشروع جديد', 'New Project')}
      subtitle="mkdir -p $LOG_ROOT/<project>"
      icon="create_new_folder"
      onClose={close}
      maxWidthClass="max-w-lg"
      footer={
        <>
          <button
            type="button"
            onClick={close}
            disabled={busy}
            className="px-gutter-md py-gutter-xs rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-outline-variant font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
          >
            {pick(lang, 'إلغاء', 'Cancel')}
          </button>
          <button
            type="submit"
            form="new-project-form"
            disabled={busy || !name.trim()}
            className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-xs rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
          >
            <Icon name={busy ? 'hourglass_top' : 'add'} className="text-label-lg" />
            <span>{busy ? pick(lang, 'جارٍ الإنشاء...', 'Creating...') : pick(lang, 'إنشاء وفتح', 'Create & Open')}</span>
          </button>
        </>
      }
    >
      <form id="new-project-form" onSubmit={(e) => void submit(e)} className="flex flex-col gap-gutter-md">
        <div className="flex flex-col gap-gutter-xs">
          <label htmlFor="new-project-name" className="font-label text-label-md text-on-surface">
            {pick(lang, 'اسم المشروع', 'Project name')}
          </label>
          <input
            ref={inputRef}
            id="new-project-name"
            type="text"
            value={name}
            onChange={(e) => {
              setName(e.target.value);
              if (error) setError(null);
            }}
            placeholder={pick(lang, 'مثال: برج النخيل، فيلا سموحة...', 'e.g. Palm Tower, Smouha Villa...')}
            dir="auto"
            autoComplete="off"
            spellCheck={false}
            disabled={busy}
            maxLength={120}
            className="w-full rounded bg-surface border border-outline px-gutter-md py-gutter-sm font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none disabled:opacity-60"
          />
        </div>

        <div className="px-gutter-md py-gutter-sm rounded bg-surface-container-low border border-outline font-mono text-mono-sm flex items-center gap-gutter-sm">
          <Icon name="terminal" className="text-label-lg text-secondary shrink-0" />
          <span className="text-secondary shrink-0" dir="ltr">root@rasd:~$</span>
          <span className="text-on-surface truncate" dir="ltr">
            mkdir "{logRoot || '$LOG_ROOT'}/{cleanPreview}"
          </span>
        </div>

        <p className="font-label text-label-sm text-on-surface-variant">
          {pick(
            lang,
            'يُنشئ المشروع مجلدًا جديدًا داخل مجلد LOG الحقيقي ويضيفه إلى فهرس المشاريع. يمكنك لاحقًا تعيين غلاف ووسوم وتخصصات.',
            'Creates a new folder under the real LOG root and registers it in the projects index. You can set a cover, tags and specialties afterwards.',
          )}
        </p>

        {error ? (
          <div className="p-gutter-sm rounded bg-error-container/40 border border-error text-on-error-container font-label text-label-sm flex items-start gap-gutter-sm" role="alert">
            <Icon name="error" className="text-title-md text-error shrink-0" />
            <span>{error}</span>
          </div>
        ) : null}
      </form>
    </Modal>
  );
}
