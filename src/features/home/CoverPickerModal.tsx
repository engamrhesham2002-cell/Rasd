// Local modal: pick a project cover from images found inside the project folder, a
// manual absolute/relative image path, or remove the custom cover (falls back to the
// first project image / gradient).

import { useEffect, useState } from 'react';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import { projectFileUrl } from '../../lib/thumb';
import { useAppStore } from '../../stores/app';
import { useProjectsStore } from '../../stores/projectsStore';
import { Icon } from '../../components/Icon';
import { Modal } from '../../components/Modal';

export interface CoverPickerModalProps {
  project: string;
  onClose: () => void;
}

export function CoverPickerModal({ project, onClose }: CoverPickerModalProps) {
  const lang = useAppStore((s) => s.lang);
  const summary = useProjectsStore((s) => s.projects.find((p) => p.project === project));
  const setCover = useProjectsStore((s) => s.setCover);
  const clearCover = useProjectsStore((s) => s.clearCover);

  const [images, setImages] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  const [manualPath, setManualPath] = useState('');

  useEffect(() => {
    let alive = true;
    setLoading(true);
    bridge.projects
      .listImages(project, 120)
      .then((list) => {
        if (!alive) return;
        setImages(list);
        setError(null);
      })
      .catch((e) => {
        if (!alive) return;
        setImages([]);
        setError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [project]);

  const applyCover = async (sourcePath: string) => {
    if (!sourcePath.trim() || busy) return;
    setBusy(sourcePath);
    const result = await setCover(project, sourcePath.trim());
    setBusy(null);
    if (result) onClose();
  };

  const removeCover = async () => {
    if (busy) return;
    setBusy('__remove__');
    const ok = await clearCover(project);
    setBusy(null);
    if (ok) onClose();
  };

  const browseCoverImage = async () => {
    if (busy !== null || picking) return;
    setPicking(true);
    try {
      const picked = await bridge.platform.pickFile(
        pick(lang, 'اختر صورة الغلاف', 'Select Cover Image'),
        pick(lang, 'الصور', 'Images'),
        'png;jpg;jpeg;webp;bmp;gif',
      );
      if (picked) {
        setManualPath(picked);
        setError(null);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setPicking(false);
    }
  };

  return (
    <Modal
      title={pick(lang, 'تعيين غلاف المشروع', 'Set Project Cover')}
      subtitle={`root@rasd:~/${project} // list-images`}
      icon="image"
      onClose={onClose}
      maxWidthClass="max-w-3xl"
      footer={
        <>
          {summary?.coverKind === 'custom' ? (
            <button
              type="button"
              onClick={() => void removeCover()}
              disabled={busy !== null}
              className="px-gutter-md py-gutter-xs rounded-sm border border-error text-error hover:bg-error-container hover:text-on-error-container font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
            >
              {pick(lang, 'إزالة الغلاف المخصص', 'Remove custom cover')}
            </button>
          ) : null}
          <button
            type="button"
            onClick={onClose}
            className="px-gutter-md py-gutter-xs rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-outline-variant font-label text-label-md transition-colors duration-state-change cursor-pointer"
          >
            {pick(lang, 'إغلاق', 'Close')}
          </button>
        </>
      }
    >
      {/* Manual path */}
      <div className="flex flex-col gap-gutter-xs">
        <label className="font-label text-label-md text-on-surface-variant" htmlFor="cover-manual-path">
          {pick(lang, 'أو أدخل مسار صورة داخل المشروع', 'Or enter an image path inside the project')}
        </label>
        <div className="flex flex-wrap items-center gap-gutter-sm">
          <input
            id="cover-manual-path"
            type="text"
            value={manualPath}
            onChange={(e) => setManualPath(e.target.value)}
            placeholder="Drawings/cover.png"
            dir="ltr"
            disabled={busy !== null || picking}
            className="flex-1 min-w-[200px] rounded bg-surface border border-outline px-gutter-md py-gutter-xs font-mono text-mono-md text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none disabled:opacity-60"
          />
          <button
            type="button"
            onClick={() => void browseCoverImage()}
            disabled={busy !== null || picking}
            title={pick(lang, 'استعراض لاختيار صورة غلاف', 'Browse for a cover image')}
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-secondary font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
          >
            <Icon name={picking ? 'hourglass_top' : 'folder_open'} className="text-label-lg text-secondary" />
            <span>{pick(lang, 'استعراض', 'Browse')}</span>
          </button>
          <button
            type="button"
            onClick={() => void applyCover(manualPath)}
            disabled={!manualPath.trim() || busy !== null || picking}
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
          >
            <Icon name="check" className="text-label-lg" />
            <span>{pick(lang, 'تعيين', 'Set')}</span>
          </button>
        </div>
      </div>

      <div className="border-t border-outline pt-gutter-md flex flex-col gap-gutter-sm">
        <div className="flex items-center justify-between">
          <span className="font-label text-label-md text-on-surface">
            {pick(lang, 'الصور الموجودة داخل المشروع', 'Images found inside the project')}
          </span>
          <span className="font-mono text-mono-sm text-on-surface-variant tnum">{images.length}</span>
        </div>

        {loading ? (
          <div className="p-gutter-lg text-center font-mono text-mono-md text-on-surface-variant">
            {pick(lang, 'جارٍ فحص مجلد المشروع...', 'Scanning project folder...')}
          </div>
        ) : error ? (
          <div className="p-gutter-md rounded bg-error-container/40 border border-error text-on-error-container font-label text-label-md flex items-start gap-gutter-sm">
            <Icon name="error" className="text-title-md text-error shrink-0" />
            <span>
              {pick(lang, 'تعذّر قراءة الصور:', 'Could not list images:')} {error}
            </span>
          </div>
        ) : images.length === 0 ? (
          <div className="p-gutter-lg rounded bg-surface-container-low border border-outline text-center font-label text-label-md text-on-surface-variant">
            {pick(
              lang,
              'لا توجد صور مدعومة داخل هذا المشروع. يمكنك كتابة مسار صورة يدويًا أعلاه.',
              'No supported images inside this project. You can type an image path above.',
            )}
          </div>
        ) : (
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-gutter-sm">
            {images.map((path) => {
              const url = projectFileUrl(path);
              const fileName = path.split(/[\\/]/).pop() ?? path;
              const isBusy = busy === path;
              return (
                <button
                  key={path}
                  type="button"
                  title={path}
                  disabled={busy !== null}
                  onClick={() => void applyCover(path)}
                  className="group rounded overflow-hidden border border-outline bg-surface-container-highest hover:border-secondary transition-colors duration-state-change cursor-pointer relative disabled:opacity-60"
                >
                  {url ? (
                    <img src={url} alt={fileName} loading="lazy" className="w-full h-20 object-cover" />
                  ) : (
                    <div className="w-full h-20 flex items-center justify-center bg-surface-container-high text-on-surface-variant">
                      <Icon name="image" className="text-headline-md" />
                    </div>
                  )}
                  <span
                    className="block px-gutter-xs py-1 font-mono text-mono-sm text-on-surface-variant truncate text-start"
                    dir="ltr"
                  >
                    {isBusy ? '...' : fileName}
                  </span>
                </button>
              );
            })}
          </div>
        )}
      </div>
    </Modal>
  );
}
