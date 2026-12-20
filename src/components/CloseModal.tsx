// System-tray & full-exit close modal (Phase 7). The desktop runtime intercepts
// the main window's close and emits `rasd://close-requested` with any in-flight
// long tasks; this dialog lets the user hide to tray, exit fully, or cancel.
// In the browser preview `window_close` dispatches the same close request.

import { pick } from '../lib/i18n';
import type { Lang } from '../lib/types';
import { useAppStore } from '../stores/app';
import { useCloseStore } from '../stores/closeStore';
import { Icon } from './Icon';

function busyLabel(key: string, lang: Lang): string {
  switch (key) {
    case 'print':
      return pick(lang, 'طباعة جارية', 'Print job running');
    case 'scan':
      return pick(lang, 'فحص/فهرسة مشروع', 'Project scan/indexing');
    case 'update':
      return pick(lang, 'تنزيل تحديث والتحقق منه', 'Update download/verification');
    case 'export':
      return pick(lang, 'تصدير/تجهيز حزمة', 'Export / packaging');
    case 'import':
      return pick(lang, 'استيراد/دمج حزمة', 'Smart import / merging');
    default:
      return key;
  }
}

export function CloseModal() {
  const lang = useAppStore((s) => s.lang);
  const closeRequested = useCloseStore((s) => s.closeRequested);
  const busyTasks = useCloseStore((s) => s.busyTasks);
  const hiding = useCloseStore((s) => s.hiding);
  const cancel = useCloseStore((s) => s.cancel);
  const hideToTray = useCloseStore((s) => s.hideToTray);
  const exitApp = useCloseStore((s) => s.exitApp);

  if (!closeRequested) return null;

  return (
    <div
      className="fixed inset-0 z-[98] flex items-center justify-center bg-surface/75 backdrop-blur-sm p-gutter-md"
      role="dialog"
      aria-modal="true"
      aria-labelledby="rasd-close-modal-title"
      data-modal="close"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !hiding) cancel();
      }}
    >
      <div className="w-full max-w-lg rounded-md bg-surface-container border border-outline p-gutter-lg flex flex-col gap-gutter-md animate-surface-enter">
        <div className="flex items-start gap-gutter-md">
          <div className="w-12 h-12 rounded-full bg-secondary-container text-on-secondary-container flex items-center justify-center shrink-0">
            <Icon name="close" className="text-headline-md" />
          </div>
          <div className="flex flex-col gap-1 min-w-0">
            <h2 id="rasd-close-modal-title" className="font-title text-headline-md text-on-surface">
              {pick(lang, 'إغلاق راصد؟', 'Close Rasd?')}
            </h2>
            <p className="font-body text-body-md text-on-surface-variant leading-relaxed">
              {pick(
                lang,
                'تقدر تصغّر راصد في شريط المهام (التراي) وتفضل شغّال في الخلفية، أو تقفله بالكامل. الإغلاق التام يوقف الفحص التلقائي والتراي.',
                'You can hide Rasd to the system tray and keep it running in the background, or exit completely. A full exit stops the tray icon and background watchers.',
              )}
            </p>
          </div>
        </div>

        {busyTasks.length > 0 ? (
          <div
            className="px-gutter-md py-gutter-sm rounded-sm bg-error-container/30 border border-error text-error font-label text-label-sm flex items-start gap-gutter-sm"
            role="alert"
            data-close-busy="true"
          >
            <Icon name="warning" className="text-title-md shrink-0" />
            <div className="flex flex-col gap-1 min-w-0">
              <span className="font-label text-label-md">
                {pick(
                  lang,
                  'توجد عمليات جارية الآن — الإغلاق التام سيقطعها:',
                  'Tasks are still running — a full exit will interrupt them:',
                )}
              </span>
              <ul className="list-disc ps-5 flex flex-col gap-0.5">
                {busyTasks.map((task) => (
                  <li key={task} className="break-words">
                    {busyLabel(task, lang)}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        ) : null}

        <div className="flex flex-col gap-gutter-sm">
          <button
            type="button"
            onClick={() => void hideToTray()}
            disabled={hiding}
            className="w-full inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors duration-state-change disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
          >
            <Icon name={hiding ? 'hourglass_top' : 'keyboard_arrow_down'} className="text-title-md" />
            <span>{pick(lang, '⬇ تصغير في التراي (خلفية)', '⬇ Minimize to tray (background)')}</span>
          </button>

          <button
            type="button"
            onClick={() => void exitApp()}
            disabled={hiding}
            className="w-full inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-surface-container border border-error text-error font-label text-label-md hover:bg-error hover:text-on-error transition-colors duration-state-change disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
          >
            <Icon name="power_settings_new" className="text-title-md" />
            <span>{pick(lang, '✕ إغلاق تام', '✕ Exit completely')}</span>
          </button>

          <button
            type="button"
            onClick={cancel}
            disabled={hiding}
            className="w-full inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-transparent border border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant font-label text-label-md transition-colors duration-state-change disabled:opacity-50 cursor-pointer"
          >
            <span>{pick(lang, 'إلغاء', 'Cancel')}</span>
          </button>
        </div>
      </div>
    </div>
  );
}

export default CloseModal;
