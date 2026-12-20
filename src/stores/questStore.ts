// Daily Quest HUD store (Phase 7): profile/onboarding, today's tasks, XP,
// calendar events, sync-mode status and the Quest drawer open state.
// All IPC goes through `bridge`; state updates arrive from command responses
// and the `rasd://quest-updated` broadcast.

import { create } from 'zustand';
import { bridge } from '../lib/bridge';
import { pick } from '../lib/i18n';
import type { ProfileDto, QuestStateDto } from '../lib/types';
import { useAppStore } from './app';

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function toastError(ar: string, en: string, e: unknown): void {
  const s = useAppStore.getState();
  s.pushToast('error', `${pick(s.lang, ar, en)}: ${errorText(e)}`);
}

export interface QuestStore {
  state: QuestStateDto | null;
  profile: ProfileDto | null;
  hydrated: boolean;
  error: string | null;
  drawerOpen: boolean;
  nameEditorOpen: boolean;
  /** Tasks currently being mutated (ids) keep their row busy. */
  pendingIds: string[];
  adding: boolean;

  hydrate: () => Promise<void>;
  refresh: () => Promise<void>;
  applyState: (state: QuestStateDto) => void;
  applyProfile: (profile: ProfileDto) => void;
  submitName: (name: string) => Promise<ProfileDto>;
  addTask: (title: string, project: string, urgent: boolean) => Promise<boolean>;
  toggleTask: (id: string) => Promise<void>;
  deleteTask: (id: string) => Promise<void>;
  clearCompleted: () => Promise<void>;
  refreshCalendar: () => Promise<QuestStateDto | null>;

  openDrawer: () => void;
  closeDrawer: () => void;
  toggleDrawer: () => void;
  openNameEditor: () => void;
  closeNameEditor: () => void;
}

export const useQuestStore = create<QuestStore>((set, get) => ({
  state: null,
  profile: null,
  hydrated: false,
  error: null,
  drawerOpen: false,
  nameEditorOpen: false,
  pendingIds: [],
  adding: false,

  hydrate: async () => {
    const [profileRes, stateRes] = await Promise.allSettled([
      bridge.profile.get(),
      bridge.quest.getState(),
    ]);
    const patch: Partial<QuestStore> = { hydrated: true };
    if (profileRes.status === 'fulfilled') patch.profile = profileRes.value;
    if (stateRes.status === 'fulfilled') patch.state = stateRes.value;
    set(patch);
  },

  refresh: async () => {
    try {
      const state = await bridge.quest.getState();
      set({ state, error: null });
    } catch (e) {
      set({ error: errorText(e) });
      toastError('تعذّر تحميل مهام اليوم', 'Could not load daily quests', e);
    }
  },

  applyState: (state) => set({ state }),

  applyProfile: (profile) => set({ profile }),

  submitName: async (name) => {
    const trimmed = name.trim();
    if (!trimmed) throw new Error(pick(useAppStore.getState().lang, 'اكتب اسمك أولاً.', 'Please enter your name.'));
    if ([...trimmed].length > 60) {
      throw new Error(
        pick(useAppStore.getState().lang, 'الاسم طويل جداً (60 حرفاً كحد أقصى).', 'Name is too long (max 60 characters).'),
      );
    }
    const wasOnboarded = get().profile?.onboarded === true;
    const profile = await bridge.profile.set(trimmed);
    set({ profile, nameEditorOpen: false });
    const s = useAppStore.getState();
    s.pushToast(
      'success',
      wasOnboarded
        ? pick(s.lang, 'تم تحديث اسمك.', 'Your name was updated.')
        : pick(s.lang, `أهلاً بك يا ${profile.name ?? trimmed}!`, `Welcome, ${profile.name ?? trimmed}!`),
    );
    return profile;
  },

  addTask: async (title, project, urgent) => {
    const trimmed = title.trim();
    if (!trimmed) {
      const s = useAppStore.getState();
      s.pushToast('warning', pick(s.lang, 'اكتب عنوان المهمة أولاً.', 'Enter a task title first.'));
      return false;
    }
    set({ adding: true });
    try {
      const state = await bridge.quest.addTask(trimmed, project, urgent);
      set({ state, error: null });
      return true;
    } catch (e) {
      toastError('تعذّر إضافة المهمة', 'Could not add the task', e);
      return false;
    } finally {
      set({ adding: false });
    }
  },

  toggleTask: async (id) => {
    if (get().pendingIds.includes(id)) return;
    set({ pendingIds: [...get().pendingIds, id] });
    try {
      const state = await bridge.quest.toggleTask(id);
      set({ state, error: null });
    } catch (e) {
      toastError('تعذّر تحديث المهمة', 'Could not update the task', e);
    } finally {
      set({ pendingIds: get().pendingIds.filter((p) => p !== id) });
    }
  },

  deleteTask: async (id) => {
    if (get().pendingIds.includes(id)) return;
    set({ pendingIds: [...get().pendingIds, id] });
    try {
      const state = await bridge.quest.deleteTask(id);
      set({ state, error: null });
    } catch (e) {
      toastError('تعذّر حذف المهمة', 'Could not delete the task', e);
    } finally {
      set({ pendingIds: get().pendingIds.filter((p) => p !== id) });
    }
  },

  clearCompleted: async () => {
    try {
      const state = await bridge.quest.clearCompleted();
      set({ state, error: null });
    } catch (e) {
      toastError('تعذّر مسح المهام المكتملة', 'Could not clear completed tasks', e);
    }
  },

  refreshCalendar: async () => {
    try {
      const state = await bridge.quest.refreshCalendar();
      set({ state, error: null });
      return state;
    } catch (e) {
      const message = errorText(e);
      set({ error: message });
      toastError('تعذّر تحديث التقويم', 'Could not refresh the calendar', e);
      // Sync the state snapshot so the calendar error surfaced by the backend is shown.
      try {
        const state = await bridge.quest.getState();
        set({ state });
      } catch {
        // ignore secondary failure
      }
      return null;
    }
  },

  openDrawer: () => set({ drawerOpen: true }),
  closeDrawer: () => set({ drawerOpen: false }),
  toggleDrawer: () => set({ drawerOpen: !get().drawerOpen }),
  openNameEditor: () => set({ nameEditorOpen: true }),
  closeNameEditor: () => set({ nameEditorOpen: false }),
}));
