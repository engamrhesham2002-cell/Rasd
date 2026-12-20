// Bookmarks store (Zustand): global + project-scoped bookmarks with native extracted
// app icons / cached favicons resolved lazily through the Rust platform layer.

import { create } from 'zustand';
import { bridge, type BookmarkCreateInput, type BookmarkUpdateInput } from '../lib/bridge';
import { pick } from '../lib/i18n';
import type { Bookmark } from '../lib/types';
import { useAppStore } from './app';

export const GLOBAL_SCOPE = '__GLOBAL__';

export function bookmarkColorClass(color: string): string {
  switch (color) {
    case 'primary':
      return 'text-primary';
    case 'warning':
      return 'text-warning';
    case 'error':
      return 'text-error';
    case 'secondary':
    default:
      return 'text-secondary';
  }
}

export function bookmarkKindIcon(kind: string, fallback: string): string {
  if (fallback && fallback.trim()) return fallback;
  switch (kind) {
    case 'app':
      return 'apps';
    case 'folder':
      return 'folder';
    case 'url':
    default:
      return 'public';
  }
}

export function selectBookmarksForScope(bookmarks: Bookmark[], scope: string): Bookmark[] {
  return bookmarks.filter((b) => b.scope === GLOBAL_SCOPE || b.scope === scope);
}

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function toast(kind: 'success' | 'warning' | 'error' | 'info', ar: string, en: string): void {
  const app = useAppStore.getState();
  app.pushToast(kind, pick(app.lang, ar, en));
}

// Session-only memory of icon lookups that produced no icon (avoid repeated network/disk scans).
const iconAttempted = new Set<string>();
const iconInFlight = new Set<string>();

export interface BookmarksStore {
  bookmarks: Bookmark[];
  loading: boolean;
  loaded: boolean;
  error: string | null;

  load: () => Promise<void>;
  create: (input: BookmarkCreateInput) => Promise<Bookmark | null>;
  update: (id: string, patch: BookmarkUpdateInput) => Promise<Bookmark | null>;
  remove: (id: string) => Promise<boolean>;
  reorder: (orderedIds: string[]) => Promise<void>;
  resolveIcons: () => Promise<void>;
  retryIcon: (id: string) => Promise<void>;
}

export const useBookmarksStore = create<BookmarksStore>((set, get) => ({
  bookmarks: [],
  loading: false,
  loaded: false,
  error: null,

  load: async () => {
    set({ loading: true });
    try {
      const bookmarks = await bridge.bookmarks.listAll();
      set({ bookmarks, loading: false, loaded: true, error: null });
      void get().resolveIcons();
    } catch (e) {
      set({ loading: false, loaded: true, error: errorText(e) });
    }
  },

  create: async (input) => {
    try {
      const created = await bridge.bookmarks.create({
        ...input,
        scope: input.scope ?? GLOBAL_SCOPE,
      });
      set((s) => ({ bookmarks: [...s.bookmarks, created] }));
      iconAttempted.delete(created.id);
      void get().resolveIcons();
      toast('success', `تمت إضافة الإشارة «${created.title}»`, `Bookmark "${created.title}" added`);
      return created;
    } catch (e) {
      toast('error', `تعذّر إضافة الإشارة: ${errorText(e)}`, `Could not add bookmark: ${errorText(e)}`);
      return null;
    }
  },

  update: async (id, patch) => {
    try {
      const updated = await bridge.bookmarks.update(id, patch);
      set((s) => ({ bookmarks: s.bookmarks.map((b) => (b.id === id ? updated : b)) }));
      if (patch.target !== undefined || patch.kind !== undefined) {
        // Target/kind changed → try resolving a fresh native icon/favicon.
        iconAttempted.delete(id);
        void get().resolveIcons();
      }
      return updated;
    } catch (e) {
      toast('error', `تعذّر تحديث الإشارة: ${errorText(e)}`, `Could not update bookmark: ${errorText(e)}`);
      return null;
    }
  },

  remove: async (id) => {
    const target = get().bookmarks.find((b) => b.id === id);
    try {
      const removed = await bridge.bookmarks.remove(id);
      if (removed) {
        set((s) => ({ bookmarks: s.bookmarks.filter((b) => b.id !== id) }));
        iconAttempted.delete(id);
        if (target) {
          toast('success', `تم حذف الإشارة «${target.title}»`, `Bookmark "${target.title}" removed`);
        }
      }
      return removed;
    } catch (e) {
      toast('error', `تعذّر حذف الإشارة: ${errorText(e)}`, `Could not remove bookmark: ${errorText(e)}`);
      return false;
    }
  },

  reorder: async (orderedIds) => {
    try {
      const bookmarks = await bridge.bookmarks.reorder(orderedIds);
      set({ bookmarks });
    } catch (e) {
      toast('error', `تعذّر إعادة ترتيب الإشارات: ${errorText(e)}`, `Could not reorder bookmarks: ${errorText(e)}`);
    }
  },

  resolveIcons: async () => {
    const pending = get().bookmarks.filter(
      (b) =>
        !b.iconRoute &&
        (b.kind === 'url' || b.kind === 'app') &&
        !iconAttempted.has(b.id) &&
        !iconInFlight.has(b.id),
    );
    if (pending.length === 0) return;
    for (const bm of pending) {
      iconInFlight.add(bm.id);
      try {
        const resolved = await bridge.bookmarks.resolveIcon(bm.id);
        if (resolved && resolved.iconRoute) {
          set((s) => ({
            bookmarks: s.bookmarks.map((b) => (b.id === bm.id ? { ...b, ...resolved } : b)),
          }));
        } else {
          iconAttempted.add(bm.id);
        }
      } catch {
        iconAttempted.add(bm.id);
      } finally {
        iconInFlight.delete(bm.id);
      }
    }
  },

  retryIcon: async (id) => {
    iconAttempted.delete(id);
    await get().resolveIcons();
  },
}));
