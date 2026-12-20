// Shared right-click context menu: fixed-position list with icons, danger styling,
// dividers, viewport clamping and outside-click / Escape / resize dismissal.

import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Icon } from './Icon';

export interface ContextMenuItem {
  label: string;
  icon: string;
  onClick: () => void;
  danger?: boolean;
  disabled?: boolean;
  dividerBefore?: boolean;
}

export interface ContextMenuProps {
  x: number;
  y: number;
  items: ContextMenuItem[];
  onClose: () => void;
}

export function ContextMenu({ x, y, items, onClose }: ContextMenuProps) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [pos, setPos] = useState({ left: x, top: y });

  useLayoutEffect(() => {
    const el = ref.current;
    const width = el?.offsetWidth ?? 224;
    const height = el?.offsetHeight ?? items.length * 34 + 12;
    const left = Math.max(8, Math.min(x, window.innerWidth - width - 8));
    const top = Math.max(8, Math.min(y, window.innerHeight - height - 8));
    setPos({ left, top });
  }, [x, y, items.length]);

  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    const onResize = () => onClose();
    window.addEventListener('mousedown', onDown, true);
    window.addEventListener('keydown', onKey, true);
    window.addEventListener('resize', onResize);
    window.addEventListener('blur', onResize);
    return () => {
      window.removeEventListener('mousedown', onDown, true);
      window.removeEventListener('keydown', onKey, true);
      window.removeEventListener('resize', onResize);
      window.removeEventListener('blur', onResize);
    };
  }, [onClose]);

  return (
    <div
      ref={ref}
      role="menu"
      className="fixed z-[95] min-w-[200px] max-w-[280px] p-gutter-xs rounded-md bg-surface-container border border-outline-variant shadow-2xl flex flex-col gap-[2px] animate-surface-enter"
      style={{ left: pos.left, top: pos.top }}
      onContextMenu={(e) => e.preventDefault()}
    >
      {items.map((item, idx) => (
        <div key={`${item.label}-${idx}`} className="flex flex-col">
          {item.dividerBefore ? <div className="h-px my-[2px] bg-outline" aria-hidden="true" /> : null}
          <button
            type="button"
            role="menuitem"
            disabled={item.disabled}
            onClick={() => {
              if (item.disabled) return;
              onClose();
              item.onClick();
            }}
            className={`w-full px-gutter-sm py-gutter-xs rounded-sm flex items-center gap-gutter-sm text-start font-label text-label-md transition-colors duration-state-change ${
              item.disabled
                ? 'text-on-surface-variant/40 cursor-not-allowed'
                : item.danger
                  ? 'text-error hover:bg-error-container hover:text-on-error-container cursor-pointer'
                  : 'text-on-surface hover:bg-surface-container-high cursor-pointer'
            }`}
          >
            <Icon name={item.icon} className="text-label-lg shrink-0" />
            <span className="truncate">{item.label}</span>
          </button>
        </div>
      ))}
    </div>
  );
}
