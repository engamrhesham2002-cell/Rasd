// Omarchy framing window controls (─ / □ / ×) shared by the Welcome screen and the
// main Titlebar. Each button calls the real Tauri window command through `bridge`.

import { useEffect, useState } from 'react';
import { bridge } from '../lib/bridge';
import { t } from '../lib/i18n';
import { useAppStore } from '../stores/app';
import { useCloseStore } from '../stores/closeStore';

export function WindowControls() {
  const lang = useAppStore((s) => s.lang);
  const [maximized, setMaximized] = useState(false);

  useEffect(() => {
    let alive = true;
    bridge.window
      .isMaximized()
      .then((value) => {
        if (alive) setMaximized(value);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  const toggleMaximize = () => {
    bridge.window
      .toggleMaximize()
      .then((value) => setMaximized(value))
      .catch(() => undefined);
  };

  const requestClose = () => {
    void bridge.window
      .close()
      .then(() => {
        // Safety fallback: if the backend event did not arrive promptly on the
        // main window, open the close dialog directly so clicking X never silently fails.
        window.setTimeout(() => {
          if (!useCloseStore.getState().closeRequested) {
            useCloseStore.getState().handleCloseRequested({ busyTasks: [] });
          }
        }, 250);
      })
      .catch(() => {
        useCloseStore.getState().handleCloseRequested({ busyTasks: [] });
      });
  };

  return (
    <div className="flex items-center gap-gutter-xs no-drag" dir="ltr">
      <button
        type="button"
        aria-label={t(lang, 'minimizeWindow')}
        onClick={() => void bridge.window.minimize().catch(() => undefined)}
        className="w-7 h-7 rounded-sm bg-surface-container-high border border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant flex items-center justify-center transition-colors duration-state-change cursor-pointer"
      >
        <span className="font-mono text-mono-sm leading-none">─</span>
      </button>
      <button
        type="button"
        aria-label={t(lang, 'maximizeWindow')}
        onClick={toggleMaximize}
        className="w-7 h-7 rounded-sm bg-surface-container-high border border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant flex items-center justify-center transition-colors duration-state-change cursor-pointer"
      >
        <span className="font-mono text-mono-sm leading-none">{maximized ? '❐' : '□'}</span>
      </button>
      <button
        type="button"
        aria-label={t(lang, 'closeWindow')}
        onClick={requestClose}
        className="w-7 h-7 rounded-sm bg-surface-container-high border border-outline text-error hover:bg-error hover:text-on-error flex items-center justify-center transition-colors duration-state-change cursor-pointer"
      >
        <span className="font-mono text-mono-sm leading-none">×</span>
      </button>
    </div>
  );
}
