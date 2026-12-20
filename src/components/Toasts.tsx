// Toast stack — feedback for live backend actions (config save, password, shortcut,
// folder open, refresh). Rendered at the bottom-end corner above all overlays.

import { t } from '../lib/i18n';
import type { ToastKind } from '../lib/types';
import { useAppStore } from '../stores/app';

const KIND_STYLE: Record<ToastKind, { border: string; icon: string; iconClass: string; text: string }> = {
  info: {
    border: 'border-secondary',
    icon: 'info',
    iconClass: 'text-secondary',
    text: 'text-on-surface',
  },
  success: {
    border: 'border-primary',
    icon: 'check_circle',
    iconClass: 'text-primary',
    text: 'text-on-surface',
  },
  warning: {
    border: 'border-warning',
    icon: 'warning',
    iconClass: 'text-warning',
    text: 'text-on-surface',
  },
  error: {
    border: 'border-error',
    icon: 'error',
    iconClass: 'text-error',
    text: 'text-on-surface',
  },
};

export function Toasts() {
  const lang = useAppStore((s) => s.lang);
  const toasts = useAppStore((s) => s.toasts);
  const dismissToast = useAppStore((s) => s.dismissToast);

  if (toasts.length === 0) return null;

  return (
    <div
      className="fixed bottom-gutter-lg end-gutter-lg z-[100] flex flex-col gap-gutter-sm max-w-[420px] w-[calc(100vw-48px)] pointer-events-none"
      role="status"
      aria-live="polite"
    >
      {toasts.map((toast) => {
        const style = KIND_STYLE[toast.kind];
        return (
          <div
            key={toast.id}
            className={`pointer-events-auto flex items-start gap-gutter-sm rounded-md bg-surface-container border ${style.border} px-gutter-md py-gutter-sm shadow-lg animate-surface-enter`}
            data-toast-kind={toast.kind}
          >
            <span
              className={`material-symbols-outlined text-title-md shrink-0 ${style.iconClass}`}
              aria-hidden="true"
            >
              {style.icon}
            </span>
            <p className={`flex-1 min-w-0 font-body text-body-md break-words ${style.text}`} dir="auto">
              {toast.message}
            </p>
            <button
              type="button"
              onClick={() => dismissToast(toast.id)}
              aria-label={t(lang, 'close')}
              className="shrink-0 inline-flex items-center justify-center w-5 h-5 rounded-sm text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface transition-colors duration-state-change cursor-pointer"
            >
              <span className="material-symbols-outlined text-label-md" aria-hidden="true">
                close
              </span>
            </button>
          </div>
        );
      })}
    </div>
  );
}

export default Toasts;
