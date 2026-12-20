// GitHub release auto-updater store (Phase 7): automatic check 2s after unlock,
// manual checks, snooze, verified installer download progress and immediate /
// next-launch install actions. The backend validates SHA-256 before queuing.

import { create } from 'zustand';
import { bridge } from '../lib/bridge';
import { pick } from '../lib/i18n';
import type { PendingUpdate, ReleaseInfo, UpdateProgressPayload } from '../lib/types';
import { useAppStore } from './app';

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export type UpdaterPhase =
  | 'idle'
  | 'checking'
  | 'available'
  | 'up-to-date'
  | 'downloading'
  | 'downloaded'
  | 'error';

export interface UpdaterStore {
  currentVersion: string;
  release: ReleaseInfo | null;
  available: boolean;
  snoozedUntil: number | null;
  snoozeActive: boolean;
  checkedAt: number | null;
  phase: UpdaterPhase;
  progress: UpdateProgressPayload | null;
  error: string | null;
  modalOpen: boolean;
  downloadMode: 'now' | 'next_launch' | null;
  pending: PendingUpdate | null;

  loadState: () => Promise<void>;
  check: (force: boolean) => Promise<void>;
  openModal: () => void;
  closeModal: () => void;
  download: (mode: 'now' | 'next_launch') => Promise<void>;
  snooze: () => Promise<void>;
  setProgress: (progress: UpdateProgressPayload) => void;
}

function snoozeIsActive(until: number | null): boolean {
  if (until == null) return false;
  return until > Math.floor(Date.now() / 1000);
}

export const useUpdaterStore = create<UpdaterStore>((set, get) => ({
  currentVersion: '',
  release: null,
  available: false,
  snoozedUntil: null,
  snoozeActive: false,
  checkedAt: null,
  phase: 'idle',
  progress: null,
  error: null,
  modalOpen: false,
  downloadMode: null,
  pending: null,

  loadState: async () => {
    try {
      const dto = await bridge.updater.state();
      set({
        currentVersion: dto.currentVersion,
        snoozedUntil: dto.snoozedUntil,
        snoozeActive: dto.snoozeActive || snoozeIsActive(dto.snoozedUntil),
        ...(dto.release && !get().release ? { release: dto.release } : {}),
      });
    } catch {
      // Honest no-op: the browser preview has no local update state.
    }
  },

  check: async (force) => {
    const cur = get();
    if (cur.phase === 'checking' || cur.phase === 'downloading') return;
    set({ phase: 'checking', error: null });
    try {
      const res = await bridge.updater.check(force);
      const snoozedUntil = res.snoozedUntil;
      const active = snoozeIsActive(snoozedUntil);
      set({
        currentVersion: res.currentVersion,
        release: res.release,
        available: res.available,
        snoozedUntil,
        snoozeActive: active,
        checkedAt: res.checkedAt * 1000 > 0 ? res.checkedAt * 1000 : Date.now(),
        phase: res.available ? 'available' : 'up-to-date',
        error: null,
        // Automatic checks honour snooze; manual checks always show the result.
        modalOpen: res.available ? !res.snoozed : false,
      });
      if (!res.available && force) {
        const s = useAppStore.getState();
        s.pushToast(
          'success',
          pick(
            s.lang,
            `أنت على أحدث إصدار (${res.currentVersion}).`,
            `You're on the latest version (${res.currentVersion}).`,
          ),
        );
      }
    } catch (e) {
      const message = errorText(e);
      set({ phase: 'error', error: message });
      // Automatic checks fail silently in environments without the desktop runtime.
      if (force) {
        const s = useAppStore.getState();
        s.pushToast(
          'error',
          `${pick(s.lang, 'تعذّر فحص التحديثات', 'Could not check for updates')}: ${message}`,
        );
      }
    }
  },

  openModal: () => {
    if (get().release) set({ modalOpen: true });
  },

  closeModal: () => {
    if (get().phase === 'downloading') return;
    set({ modalOpen: false });
  },

  download: async (mode) => {
    const cur = get();
    if (cur.phase === 'downloading') return;
    const tag = cur.release?.tag ?? '';
    const total = cur.release?.asset?.size ?? 0;
    set({
      phase: 'downloading',
      error: null,
      downloadMode: mode,
      pending: null,
      progress: { tag, downloaded: 0, total, percent: 0 },
    });
    try {
      const res = await bridge.updater.download(mode);
      set({
        pending: res.pending,
        phase: 'downloaded',
        progress: { tag: res.release.tag, downloaded: res.pending.size, total: res.pending.size, percent: 100 },
      });
      const s = useAppStore.getState();
      if (mode === 'now') {
        s.pushToast(
          'info',
          pick(
            s.lang,
            'تم تنزيل التحديث والتحقق من SHA-256. جارٍ إعادة تشغيل راصد للتثبيت...',
            'Update downloaded and SHA-256 verified. Restarting Rasd to install...',
          ),
        );
        set({ modalOpen: false });
        try {
          await bridge.window.appExit();
        } catch (e) {
          s.pushToast(
            'error',
            `${pick(s.lang, 'تعذّر بدء إعادة التشغيل للتثبيت', 'Could not restart to install')}: ${errorText(e)}`,
          );
        }
      } else {
        s.pushToast(
          'success',
          pick(
            s.lang,
            `تم تنزيل التحديث ${res.release.tag} وسيُثبَّت عند التشغيل القادم.`,
            `Update ${res.release.tag} downloaded and will be installed on next launch.`,
          ),
        );
      }
    } catch (e) {
      const message = errorText(e);
      set({ phase: 'error', error: message });
      const s = useAppStore.getState();
      s.pushToast(
        'error',
        `${pick(s.lang, 'تعذّر تنزيل التحديث', 'Could not download the update')}: ${message}`,
      );
    }
  },

  snooze: async () => {
    try {
      const dto = await bridge.updater.snooze();
      set({
        snoozedUntil: dto.snoozedUntil,
        snoozeActive: true,
        modalOpen: false,
      });
      const s = useAppStore.getState();
      s.pushToast(
        'info',
        pick(s.lang, 'تم تأجيل التحديث لمدة 24 ساعة.', 'Update snoozed for 24 hours.'),
      );
    } catch (e) {
      const s = useAppStore.getState();
      s.pushToast(
        'error',
        `${pick(s.lang, 'تعذّر تأجيل التحديث', 'Could not snooze the update')}: ${errorText(e)}`,
      );
    }
  },

  setProgress: (progress) => {
    set({ progress });
  },
}));
