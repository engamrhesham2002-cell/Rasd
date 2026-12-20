// Tray & full-exit close flow (Phase 7): listens for main-window close requests
// (`rasd://close-requested` / browser fallback), tracks in-flight tasks for the
// busy warning, and performs either hide-to-tray or full application exit.

import { create } from 'zustand';
import { bridge } from '../lib/bridge';
import { pick } from '../lib/i18n';
import type { CloseRequestedPayload } from '../lib/types';
import { useAppStore } from './app';

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export interface CloseStore {
  closeRequested: boolean;
  busyTasks: string[];
  hiding: boolean;

  handleCloseRequested: (payload: CloseRequestedPayload) => void;
  cancel: () => void;
  hideToTray: () => Promise<void>;
  exitApp: () => Promise<void>;
}

export const useCloseStore = create<CloseStore>((set, get) => ({
  closeRequested: false,
  busyTasks: [],
  hiding: false,

  handleCloseRequested: (payload) => {
    const busy = Array.isArray(payload.busyTasks)
      ? payload.busyTasks.filter((t): t is string => typeof t === 'string')
      : [];
    set({ closeRequested: true, busyTasks: busy });
  },

  cancel: () => set({ closeRequested: false, busyTasks: [] }),

  hideToTray: async () => {
    if (get().hiding) return;
    set({ hiding: true });
    try {
      await bridge.window.hideToTray();
      set({ closeRequested: false, busyTasks: [], hiding: false });
    } catch (e) {
      const s = useAppStore.getState();
      s.pushToast(
        'error',
        `${pick(s.lang, 'تعذّر التصغير في التراي', 'Could not hide to the system tray')}: ${errorText(e)}`,
      );
      set({ hiding: false });
    }
  },

  exitApp: async () => {
    try {
      await bridge.window.appExit();
      set({ closeRequested: false, busyTasks: [] });
    } catch (e) {
      const s = useAppStore.getState();
      s.pushToast(
        'error',
        `${pick(s.lang, 'تعذّر إغلاق راصد', 'Could not exit Rasd')}: ${errorText(e)}`,
      );
    }
  },
}));
