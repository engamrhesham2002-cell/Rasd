// Projects store (Zustand): live project list + KPI totals from the Rust core,
// focused on real actions (create / favorite / cover / hibernate / delete / change LOG path).

import { create } from 'zustand';
import { bridge } from '../lib/bridge';
import { pick } from '../lib/i18n';
import type {
  ChangeLogPathResult,
  DeleteResult,
  HibernateResult,
  ProjectCoverResult,
  ProjectSummary,
} from '../lib/types';
import { useAppStore } from './app';

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function toast(kind: 'success' | 'warning' | 'error' | 'info', ar: string, en: string): void {
  const app = useAppStore.getState();
  app.pushToast(kind, pick(app.lang, ar, en));
}

export interface FocusRequest {
  project: string;
  section: string;
  nonce: number;
}

export interface ProjectsStore {
  projects: ProjectSummary[];
  totalFiles: number;
  favoriteCount: number;
  logRoot: string;
  coversDir: string;
  loading: boolean;
  loaded: boolean;
  error: string | null;
  dataVersion: number;
  focusRequest: FocusRequest | null;

  load: () => Promise<void>;
  createProject: (name: string) => Promise<ProjectSummary | null>;
  toggleFavorite: (project: string, favorite?: boolean) => Promise<void>;
  setCover: (project: string, sourcePath: string) => Promise<ProjectCoverResult | null>;
  clearCover: (project: string) => Promise<boolean>;
  hibernate: (project: string) => Promise<HibernateResult | null>;
  deleteProjects: (names: string[]) => Promise<DeleteResult | null>;
  changeLogPath: (newPath: string) => Promise<ChangeLogPathResult | null>;
  requestFocus: (project: string, section?: string) => void;
  clearFocusRequest: () => void;
  findProject: (project: string | undefined | null) => ProjectSummary | undefined;
}

let focusNonce = 0;
let loadSeq = 0;

export const useProjectsStore = create<ProjectsStore>((set, get) => ({
  projects: [],
  totalFiles: 0,
  favoriteCount: 0,
  logRoot: '',
  coversDir: '',
  loading: false,
  loaded: false,
  error: null,
  dataVersion: 0,
  focusRequest: null,

  load: async () => {
    const seq = ++loadSeq;
    set({ loading: true });
    try {
      const result = await bridge.projects.list();
      if (seq !== loadSeq) return;
      set({
        projects: result.projects,
        totalFiles: result.totalFiles,
        favoriteCount: result.favoriteCount,
        logRoot: result.logRoot,
        coversDir: result.coversDir,
        loading: false,
        loaded: true,
        error: null,
      });
    } catch (e) {
      if (seq !== loadSeq) return;
      set({ loading: false, loaded: true, error: errorText(e) });
    }
  },

  createProject: async (name) => {
    const trimmed = name.trim();
    if (!trimmed) return null;
    try {
      const created = await bridge.projects.create(trimmed);
      toast('success', `تم إنشاء المشروع «${created.project}»`, `Project "${created.project}" created`);
      await get().load();
      return created;
    } catch (e) {
      toast('error', `تعذّر إنشاء المشروع: ${errorText(e)}`, `Could not create project: ${errorText(e)}`);
      return null;
    }
  },

  toggleFavorite: async (project, favorite) => {
    try {
      const final = await bridge.projects.toggleFavorite(project, favorite);
      set((s) => ({
        projects: s.projects.map((p) => (p.project === project ? { ...p, favorite: final } : p)),
        favoriteCount: Math.max(0, s.favoriteCount + (final ? 1 : -1)),
      }));
      // Reload quietly to keep sorting/counters authoritative with the DB.
      void get().load();
    } catch (e) {
      toast('error', `تعذّر تحديث المفضلة: ${errorText(e)}`, `Could not update favorite: ${errorText(e)}`);
    }
  },

  setCover: async (project, sourcePath) => {
    try {
      const result = await bridge.projects.setCover(project, sourcePath);
      toast('success', 'تم تحديث غلاف المشروع', 'Project cover updated');
      set((s) => ({ dataVersion: s.dataVersion + 1 }));
      await get().load();
      return result;
    } catch (e) {
      toast('error', `تعذّر تعيين الغلاف: ${errorText(e)}`, `Could not set cover: ${errorText(e)}`);
      return null;
    }
  },

  clearCover: async (project) => {
    try {
      const cleared = await bridge.projects.clearCover(project);
      if (cleared) {
        toast('success', 'تمت إزالة الغلاف المخصص', 'Custom cover removed');
      }
      set((s) => ({ dataVersion: s.dataVersion + 1 }));
      await get().load();
      return cleared;
    } catch (e) {
      toast('error', `تعذّر إزالة الغلاف: ${errorText(e)}`, `Could not remove cover: ${errorText(e)}`);
      return false;
    }
  },

  hibernate: async (project) => {
    try {
      const result = await bridge.projects.hibernate(project);
      toast('success', `تم تجميد المشروع «${project}»`, `Project "${project}" hibernated`);
      await get().load();
      return result;
    } catch (e) {
      toast('error', `تعذّر تجميد المشروع: ${errorText(e)}`, `Could not hibernate project: ${errorText(e)}`);
      return null;
    }
  },

  deleteProjects: async (names) => {
    if (names.length === 0) return null;
    try {
      const result = await bridge.projects.remove(names);
      if (result.deleted.length > 0) {
        toast(
          'success',
          `تم نقل ${result.deleted.length} مشروع إلى سلة المحذوفات`,
          `Moved ${result.deleted.length} project(s) to the OS recycle bin`,
        );
      }
      for (const f of result.failed) {
        toast('error', `فشل حذف «${f.project}»: ${f.error}`, `Failed to delete "${f.project}": ${f.error}`);
      }
      await get().load();
      await useAppStore.getState().refreshAppInfo();
      return result;
    } catch (e) {
      toast('error', `تعذّر حذف المشاريع: ${errorText(e)}`, `Could not delete projects: ${errorText(e)}`);
      return null;
    }
  },

  changeLogPath: async (newPath) => {
    try {
      const result = await bridge.projects.changeLogPath(newPath);
      toast(
        'success',
        result.custom ? 'تم تغيير مسار الحفظ وإعادة ربط الفهرس' : 'تمت استعادة مسار الحفظ الافتراضي',
        result.custom ? 'LOG path updated and index rebased' : 'Default LOG path restored',
      );
      await get().load();
      await useAppStore.getState().refreshAppInfo();
      return result;
    } catch (e) {
      toast('error', `تعذّر تغيير مسار الحفظ: ${errorText(e)}`, `Could not change LOG path: ${errorText(e)}`);
      return null;
    }
  },

  requestFocus: (project, section = 'files') => {
    focusNonce += 1;
    set({ focusRequest: { project, section, nonce: focusNonce } });
  },

  clearFocusRequest: () => set({ focusRequest: null }),

  findProject: (project) => {
    if (!project) return undefined;
    return get().projects.find((p) => p.project === project);
  },
}));
