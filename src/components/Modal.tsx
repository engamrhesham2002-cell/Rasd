// Shared modal shell: backdrop, terminal-style header with icon/title/subtitle and close
// button, scrollable body and optional sticky footer. Escape is coordinated globally in App.

import type { ReactNode } from 'react';
import { Icon } from './Icon';

export interface ModalProps {
  title: string;
  subtitle?: string;
  icon?: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  /** Tailwind max-width class for the card (default `max-w-lg`). */
  maxWidthClass?: string;
  /** Optional header accent class for the icon (default `text-secondary`). */
  iconClass?: string;
}

export function Modal({
  title,
  subtitle,
  icon = 'terminal',
  onClose,
  children,
  footer,
  maxWidthClass = 'max-w-lg',
  iconClass = 'text-secondary',
}: ModalProps) {
  return (
    <div
      className="fixed inset-0 z-[80] bg-surface/75 backdrop-blur-[2px] flex items-center justify-center p-gutter-lg"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <section
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={`w-full ${maxWidthClass} max-h-[90vh] rounded-md bg-surface-container border border-secondary overflow-hidden flex flex-col animate-surface-enter`}
      >
        <header className="px-gutter-lg py-gutter-md bg-surface-container-low border-b border-outline flex items-center justify-between gap-gutter-md shrink-0">
          <div className="flex items-center gap-gutter-sm min-w-0">
            <span className="w-2.5 h-2.5 rounded-full bg-primary shrink-0" aria-hidden="true" />
            <Icon name={icon} className={`text-title-md ${iconClass} shrink-0`} />
            <div className="flex flex-col min-w-0">
              <h2 className="font-headline text-title-md text-on-surface truncate">{title}</h2>
              {subtitle ? (
                <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr">
                  {subtitle}
                </span>
              ) : null}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface transition-colors duration-state-change cursor-pointer shrink-0"
          >
            <Icon name="close" className="text-title-md" />
          </button>
        </header>
        <div className="p-gutter-lg min-h-0 overflow-y-auto flex-1 flex flex-col gap-gutter-md [&>*]:shrink-0">{children}</div>
        {footer ? (
          <footer className="px-gutter-lg py-gutter-md bg-surface-container-low border-t border-outline flex flex-wrap items-center justify-end gap-gutter-sm shrink-0">
            {footer}
          </footer>
        ) : null}
      </section>
    </div>
  );
}
