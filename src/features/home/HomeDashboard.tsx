// Projects Home Dashboard — matches stitch_refs/rasd_projects_home_dashboard/code.html:
// tiled terminal window shell, real action bar (new project, world map, LOG folder,
// save path, backup, update, security) + real LOG path badge, 3 KPI cards, instant
// search + 5 filters, responsive 2/3-col project card grid, bulk selection bar and
// empty / loading / error states. Every control performs a real action.

import { useMemo, useState } from 'react';
import { bridge } from '../../lib/bridge';
import { displayPath, formatInt } from '../../lib/format';
import { pick } from '../../lib/i18n';
import type { HomeFilter, ProjectSummary } from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { usePhase6Store } from '../../stores/phase6Store';
import { usePrefsStore } from '../../stores/prefsStore';
import { useProjectsStore } from '../../stores/projectsStore';
import { useTabsStore } from '../../stores/tabsStore';
import { useUpdaterStore } from '../../stores/updaterStore';
import { ContextMenu, type ContextMenuItem } from '../../components/ContextMenu';
import { Icon } from '../../components/Icon';
import { CoverPickerModal } from './CoverPickerModal';
import { DeleteProjectModal } from './DeleteProjectModal';
import { ProjectCard } from './ProjectCard';

const FILTERS: ReadonlyArray<{ id: HomeFilter; ar: string; en: string; icon: string }> = [
  { id: 'all', ar: 'الكل', en: 'All', icon: 'apps' },
  { id: 'favorites', ar: 'المفضلة', en: 'Favorites', icon: 'star' },
  { id: 'recent', ar: 'آخر زيارة', en: 'Recently visited', icon: 'history' },
  { id: 'new', ar: 'أضيف حديثاً', en: 'Recently added', icon: 'new_releases' },
  { id: 'alpha', ar: 'الترتيب الأبجدي', en: 'Alphabetical', icon: 'sort_by_alpha' },
];

interface MenuState {
  x: number;
  y: number;
  project: ProjectSummary;
}

function visitTime(p: ProjectSummary): number {
  if (!p.lastVisit) return 0;
  const t = Date.parse(p.lastVisit.replace(' ', 'T'));
  return Number.isFinite(t) ? t : 0;
}

function addedTime(p: ProjectSummary): number {
  if (typeof p.createdAt === 'number' && p.createdAt > 0) return p.createdAt;
  return typeof p.latestMtime === 'number' ? p.latestMtime : 0;
}

export function HomeDashboard() {
  const lang = useAppStore((s) => s.lang);
  const appInfo = useAppStore((s) => s.appInfo);
  const setModal = useAppStore((s) => s.setModal);
  const pushToast = useAppStore((s) => s.pushToast);
  const openProjectInNewTab = usePrefsStore((s) => s.uiPrefs.openProjectInNewTab);

  const projects = useProjectsStore((s) => s.projects);
  const totalFiles = useProjectsStore((s) => s.totalFiles);
  const favoriteCount = useProjectsStore((s) => s.favoriteCount);
  const logRoot = useProjectsStore((s) => s.logRoot);
  const loading = useProjectsStore((s) => s.loading);
  const loaded = useProjectsStore((s) => s.loaded);
  const error = useProjectsStore((s) => s.error);
  const load = useProjectsStore((s) => s.load);
  const toggleFavorite = useProjectsStore((s) => s.toggleFavorite);
  const clearCover = useProjectsStore((s) => s.clearCover);

  const openProject = useTabsStore((s) => s.openProject);

  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<HomeFilter>('all');
  const [selected, setSelected] = useState<Set<string>>(() => new Set());
  const [menu, setMenu] = useState<MenuState | null>(null);
  const [coverProject, setCoverProject] = useState<string | null>(null);
  const [deleteTargets, setDeleteTargets] = useState<string[] | null>(null);
  const [bulkBusy, setBulkBusy] = useState(false);

  const logBadge = displayPath(logRoot || appInfo?.logRoot) || '—';

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    const tokens = q.split(/\s+/).filter(Boolean);
    let list = projects.filter((p) => {
      if (filter === 'favorites' && !p.favorite) return false;
      if (tokens.length === 0) return true;
      const haystack = `${p.project} ${p.path} ${p.topTags.join(' ')}`.toLowerCase();
      return tokens.every((tk) => haystack.includes(tk));
    });
    list = [...list];
    if (filter === 'recent') {
      list.sort((a, b) => visitTime(b) - visitTime(a) || addedTime(b) - addedTime(a));
    } else if (filter === 'new') {
      list.sort((a, b) => addedTime(b) - addedTime(a) || a.project.localeCompare(b.project));
    } else if (filter === 'alpha') {
      list.sort((a, b) => a.project.localeCompare(b.project, lang === 'ar' ? 'ar' : 'en', { sensitivity: 'base' }));
    } else {
      list.sort(
        (a, b) =>
          Number(b.favorite) - Number(a.favorite) ||
          (b.latestMtime ?? 0) - (a.latestMtime ?? 0) ||
          a.project.localeCompare(b.project),
      );
    }
    return list;
  }, [filter, lang, projects, query]);

  // Drop selection entries for projects that no longer exist (e.g. after delete/refresh).
  const validSelected = useMemo(() => {
    const names = new Set(projects.map((p) => p.project));
    const out = new Set<string>();
    for (const id of selected) if (names.has(id)) out.add(id);
    return out;
  }, [projects, selected]);

  const someSelected = validSelected.size > 0;
  const allVisibleSelected = visible.length > 0 && visible.every((p) => validSelected.has(p.project));

  const toggleSelect = (name: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  };

  const toggleSelectAllVisible = () => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (allVisibleSelected) {
        for (const p of visible) next.delete(p.project);
      } else {
        for (const p of visible) next.add(p.project);
      }
      return next;
    });
  };

  const clearSelection = () => setSelected(new Set());

  const openProj = (p: ProjectSummary, newTab: boolean) => {
    openProject(p.project, { newTab: newTab || openProjectInNewTab });
  };

  const openLogFolder = () => {
    const target = logRoot || appInfo?.logRoot || '';
    if (!target) {
      pushToast('warning', pick(lang, 'مسار LOG غير معروف بعد', 'LOG path is not known yet'));
      return;
    }
    void bridge.platform.openExternal(target).catch((e) => {
      pushToast('error', `${pick(lang, 'تعذّر فتح مجلد LOG', 'Could not open LOG folder')}: ${e instanceof Error ? e.message : String(e)}`);
    });
  };

  const openUpdates = () => {
    void useUpdaterStore.getState().check(true);
  };

  const exportProject = (project: string) => {
    void bridge.projects
      .exportBackup(project)
      .then((path) => {
        pushToast('success', pick(lang, `تم تصدير النسخة الاحتياطية: ${path}`, `Backup exported: ${path}`));
      })
      .catch((e) => {
        pushToast('error', `${pick(lang, 'تعذّر تصدير المشروع', 'Could not export project')}: ${e instanceof Error ? e.message : String(e)}`);
      });
  };

  const bulkFavorite = async () => {
    if (bulkBusy || validSelected.size === 0) return;
    setBulkBusy(true);
    for (const name of validSelected) {
      await toggleFavorite(name, true);
    }
    setBulkBusy(false);
    clearSelection();
    pushToast('success', pick(lang, 'تمت إضافة المشاريع المحددة إلى المفضلة', 'Selected projects added to favorites'));
  };

  const menuItems = (p: ProjectSummary): ContextMenuItem[] => {
    const items: ContextMenuItem[] = [
      {
        label: pick(lang, 'فتح المشروع', 'Open project'),
        icon: 'folder_open',
        onClick: () => openProj(p, false),
      },
      {
        label: pick(lang, 'فتح في تبويب جديد', 'Open in new tab'),
        icon: 'open_in_new',
        onClick: () => openProj(p, true),
      },
      {
        label: p.favorite
          ? pick(lang, 'إزالة من المفضلة', 'Remove from favorites')
          : pick(lang, 'إضافة إلى المفضلة', 'Add to favorites'),
        icon: p.favorite ? 'star_outline' : 'star',
        dividerBefore: true,
        onClick: () => void toggleFavorite(p.project),
      },
      {
        label: pick(lang, 'تعيين غلاف...', 'Set cover...'),
        icon: 'image',
        onClick: () => setCoverProject(p.project),
      },
    ];
    if (p.coverKind === 'custom') {
      items.push({
        label: pick(lang, 'إزالة الغلاف المخصص', 'Remove custom cover'),
        icon: 'hide_image',
        onClick: () => void clearCover(p.project),
      });
    }
    items.push(
      {
        label: pick(lang, 'تصدير نسخة احتياطية', 'Export backup'),
        icon: 'backup',
        dividerBefore: true,
        onClick: () => exportProject(p.project),
      },
      {
        label: pick(lang, 'حذف المشروع...', 'Delete project...'),
        icon: 'delete',
        danger: true,
        dividerBefore: true,
        onClick: () => setDeleteTargets([p.project]),
      },
    );
    return items;
  };

  const renderEmptyState = () => {
    if (!loaded && loading) {
      return (
        <div className="p-gutter-xl rounded-md bg-surface-container-low border border-outline flex items-center justify-center gap-gutter-md text-on-surface-variant">
          <Icon name="progress_activity" className="text-headline-md text-secondary animate-spin" />
          <span className="font-mono text-mono-md">{pick(lang, 'جارٍ فحص مجلد LOG وفهرسة المشاريع...', 'Scanning LOG folder and indexing projects...')}</span>
        </div>
      );
    }
    if (error) {
      return (
        <div className="p-gutter-xl rounded-md bg-error-container/30 border border-error flex flex-col items-center gap-gutter-md text-center">
          <Icon name="error" className="text-display-md text-error" />
          <h2 className="font-headline text-headline-md text-on-surface">
            {pick(lang, 'تعذّر قراءة قائمة المشاريع', 'Could not load the projects list')}
          </h2>
          <p className="font-mono text-mono-md text-on-surface-variant max-w-2xl break-words" dir="auto">
            {error}
          </p>
          <button
            type="button"
            onClick={() => void load()}
            className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer"
          >
            <Icon name="refresh" className="text-title-md" />
            <span>{pick(lang, 'إعادة المحاولة', 'Retry')}</span>
          </button>
        </div>
      );
    }
    if (projects.length === 0) {
      return (
        <div className="p-gutter-xl rounded-md bg-surface-container-low border border-dashed border-outline-variant flex flex-col items-center gap-gutter-md text-center">
          <div className="w-14 h-14 rounded-md bg-primary-container text-on-primary-container flex items-center justify-center">
            <Icon name="folder_managed" className="text-display-md" />
          </div>
          <h2 className="font-headline text-headline-lg text-on-surface">
            {pick(lang, 'لا توجد مشاريع مفهرسة بعد', 'No indexed projects yet')}
          </h2>
          <p className="font-body text-body-md text-on-surface-variant max-w-xl">
            {pick(
              lang,
              'ابدأ بإنشاء مشروع جديد داخل مجلد LOG ليظهر هنا ببطاقته وغلافه وتفاصيله. يمكنك أيضًا تغيير مسار الحفظ من الشريط العلوي.',
              'Create a new project inside the LOG folder and it will appear here with its card, cover and details. You can also change the save path from the action bar.',
            )}
          </p>
          <div className="flex flex-wrap items-center justify-center gap-gutter-sm pt-gutter-xs">
            <button
              type="button"
              onClick={() => setModal('newProject')}
              className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer"
            >
              <Icon name="add" className="text-title-md" />
              <span>{pick(lang, 'مشروع جديد', 'New project')}</span>
            </button>
            <button
              type="button"
              onClick={openLogFolder}
              className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors duration-state-change cursor-pointer"
            >
              <Icon name="terminal" className="text-title-md text-secondary" />
              <span>{pick(lang, 'فتح مجلد Log', 'Open LOG folder')}</span>
            </button>
            <button
              type="button"
              onClick={() => void load()}
              className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors duration-state-change cursor-pointer"
            >
              <Icon name="refresh" className="text-title-md text-secondary" />
              <span>{pick(lang, 'تحديث', 'Refresh')}</span>
            </button>
          </div>
        </div>
      );
    }
    return (
      <div className="p-gutter-xl rounded-md bg-surface-container-low border border-outline flex flex-col items-center gap-gutter-sm text-center">
        <Icon name="search_off" className="text-display-md text-on-surface-variant" />
        <h2 className="font-headline text-headline-md text-on-surface">
          {pick(lang, 'لا توجد مشاريع مطابقة', 'No matching projects')}
        </h2>
        <span className="font-label text-label-md text-on-surface-variant">
          {query.trim()
            ? pick(lang, 'جرّب كلمة بحث أخرى أو غيّر الفلتر.', 'Try another keyword or switch the filter.')
            : pick(lang, 'لا توجد مشاريع في هذه الفئة.', 'No projects in this filter.')}
        </span>
        <button
          type="button"
          onClick={() => {
            setQuery('');
            setFilter('all');
          }}
          className="mt-gutter-xs inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary font-label text-label-md transition-colors duration-state-change cursor-pointer"
        >
          <Icon name="restart_alt" className="text-label-lg text-secondary" />
          <span>{pick(lang, 'مسح البحث والفلاتر', 'Clear search & filters')}</span>
        </button>
      </div>
    );
  };

  return (
    <section
      aria-label={pick(lang, 'لوحة المشاريع الرئيسية', 'Projects Home Dashboard')}
      className="w-full h-full rounded-md bg-surface-container border border-secondary overflow-hidden flex flex-col"
    >
      {/* Tiled window title strip */}
      <div className="px-gutter-lg py-gutter-xs bg-surface-container-low border-b border-outline flex flex-wrap items-center justify-between gap-gutter-sm shrink-0">
        <div className="flex items-center gap-gutter-sm min-w-0" dir="ltr">
          <span className="w-2.5 h-2.5 rounded-full bg-primary shrink-0" aria-hidden="true" />
          <span className="font-mono text-mono-sm text-secondary whitespace-nowrap">root@rasd:~/projects$</span>
        </div>
      </div>

      {/* Scrollable body */}
      <div className="flex-1 overflow-y-auto">
        <div className="w-full max-w-7xl mx-auto px-page-margin py-gutter-xl flex flex-col gap-gutter-xl">
          {/* Action & utility header */}
          <section aria-label={pick(lang, 'إجراءات المشاريع', 'Project actions')} className="flex flex-wrap items-center justify-between gap-gutter-lg">
            <div className="flex flex-wrap items-center gap-gutter-md">
              <button
                type="button"
                onClick={() => setModal('newProject')}
                title={`${pick(lang, 'مشروع جديد', 'New project')} (Ctrl+N)`}
                className="inline-flex items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-lg hover:bg-primary-container hover:text-on-primary-container transition-colors duration-state-change cursor-pointer"
              >
                <Icon name="add" className="text-title-md" />
                <span>{pick(lang, '+ مشروع جديد', '+ New project')}</span>
              </button>

              <button
                type="button"
                onClick={() => setModal('worldMap')}
                className="inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-surface-container border border-secondary text-on-surface font-label text-label-md hover:bg-surface-container-high transition-colors duration-state-change cursor-pointer"
              >
                <Icon name="public" className="text-title-md text-secondary" />
                <span>{pick(lang, 'خريطة عالم المشاريع', 'Projects World Map')}</span>
              </button>

              <button
                type="button"
                onClick={() => usePhase6Store.getState().openLogMap()}
                title={`${pick(lang, 'الخريطة اللوغاريتمية المكانية', 'Spatial Log Map')} (Ctrl+M / F9)`}
                className="inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change cursor-pointer"
              >
                <Icon name="map" className="text-title-md text-primary" />
                <span>{pick(lang, 'الخريطة اللوغاريتمية', 'Spatial Log Map')}</span>
              </button>

              <button
                type="button"
                onClick={() => usePhase6Store.getState().openQuickPrint({ project: null, paths: [], currentPage: 1 })}
                title={`${pick(lang, 'الطباعة السريعة', 'Quick Print')} (Ctrl+P)`}
                className="inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change cursor-pointer"
              >
                <Icon name="print" className="text-title-md text-secondary" />
                <span>{pick(lang, 'الطباعة السريعة', 'Quick Print')}</span>
              </button>

              <button
                type="button"
                onClick={() => usePhase6Store.getState().openSync('export', null)}
                className="inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change cursor-pointer"
              >
                <Icon name="swap_vert" className="text-title-md text-primary" />
                <span>{pick(lang, 'نسخ احتياطي واستيراد', 'Backup & Import')}</span>
              </button>

              <div className="flex flex-wrap items-center gap-gutter-sm">
                <button
                  type="button"
                  onClick={openLogFolder}
                  title={logBadge}
                  className="inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change cursor-pointer"
                >
                  <Icon name="terminal" className="text-title-md text-secondary" />
                  <span>{pick(lang, 'مجلد Log', 'LOG Folder')}</span>
                </button>

                <button
                  type="button"
                  onClick={() => setModal('logPath')}
                  className="inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change cursor-pointer"
                >
                  <Icon name="folder_open" className="text-title-md text-on-surface-variant" />
                  <span>{pick(lang, 'مسار الحفظ', 'Save Path')}</span>
                </button>

                <button
                  type="button"
                  onClick={() => setModal('backup')}
                  className="inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change cursor-pointer"
                >
                  <Icon name="sync_alt" className="text-title-md text-on-surface-variant" />
                  <span>{pick(lang, 'استيراد / تصدير', 'Import / Export')}</span>
                </button>

                <button
                  type="button"
                  onClick={openUpdates}
                  className="inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change cursor-pointer"
                >
                  <Icon name="system_update_alt" className="text-title-md text-on-surface-variant" />
                  <span>{pick(lang, 'تحديث البرنامج', 'Check Updates')}</span>
                </button>

                <button
                  type="button"
                  onClick={() => setModal('security')}
                  className="inline-flex items-center justify-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change cursor-pointer"
                >
                  <Icon name="lock" className="text-title-md text-primary" />
                  <span>{pick(lang, 'حماية البرنامج', 'App Security')}</span>
                </button>
              </div>
            </div>

            {/* Real LOG path badge */}
            <div
              className="hidden xl:flex items-center gap-gutter-sm px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline max-w-[360px]"
              title={logBadge}
            >
              <Icon name="hard_drive" className="text-label-lg text-on-surface-variant shrink-0" />
              <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr">
                {logBadge}
              </span>
            </div>
          </section>

          {/* Stats & filter strip */}
          <section aria-label={pick(lang, 'إحصائيات المشاريع', 'Project statistics')} className="flex flex-col gap-gutter-lg">
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-gutter-lg items-stretch">
              <article className="bg-surface-container border border-outline rounded-md p-gutter-lg flex items-center justify-between gap-gutter-lg h-full">
                <div className="flex flex-col gap-gutter-xs">
                  <span className="font-label text-label-md text-on-surface-variant">
                    {pick(lang, 'المشاريع النشطة', 'Active Projects')}
                  </span>
                  <span className="font-mono text-display-md text-on-surface tnum" dir="ltr">
                    {formatInt(projects.length)}
                  </span>
                </div>
                <div className="w-10 h-10 rounded bg-primary-container text-on-primary-container flex items-center justify-center shrink-0">
                  <Icon name="folder_managed" className="text-headline-md" />
                </div>
              </article>

              <article className="bg-surface-container border border-outline rounded-md p-gutter-lg flex items-center justify-between gap-gutter-lg h-full">
                <div className="flex flex-col gap-gutter-xs">
                  <span className="font-label text-label-md text-on-surface-variant">
                    {pick(lang, 'الملفات المفهرسة', 'Indexed Files')}
                  </span>
                  <span className="font-mono text-display-md text-secondary tnum" dir="ltr">
                    {formatInt(totalFiles)}
                  </span>
                </div>
                <div className="w-10 h-10 rounded bg-secondary-container text-on-secondary-container flex items-center justify-center shrink-0">
                  <Icon name="inventory_2" className="text-headline-md" />
                </div>
              </article>

              <article className="bg-surface-container border border-outline rounded-md p-gutter-lg flex items-center justify-between gap-gutter-lg h-full">
                <div className="flex flex-col gap-gutter-xs">
                  <span className="font-label text-label-md text-on-surface-variant">
                    {pick(lang, 'المفضلة', 'Favorites')}
                  </span>
                  <span className="font-mono text-display-md text-warning tnum" dir="ltr">
                    {formatInt(favoriteCount)}
                  </span>
                </div>
                <div className="w-10 h-10 rounded bg-surface-container-high border border-outline-variant text-warning flex items-center justify-center shrink-0">
                  <Icon name="star" filled className="text-headline-md" />
                </div>
              </article>
            </div>

            {/* Search + filter tabs */}
            <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-gutter-md">
              <label className="relative flex items-center w-full lg:w-96 rounded bg-surface-container-low border border-outline px-gutter-md py-gutter-sm gap-gutter-sm focus-within:border-secondary focus-within:ring-1 focus-within:ring-secondary transition-colors duration-state-change">
                <Icon name="search" className="text-title-md text-secondary shrink-0" />
                <input
                  id="project-search"
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder={pick(lang, 'ابحث في المشاريع...', 'Search projects...')}
                  className="w-full bg-transparent border-0 p-0 font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:ring-0 focus:outline-none"
                  autoComplete="off"
                  spellCheck={false}
                />
                {query ? (
                  <button
                    type="button"
                    aria-label={pick(lang, 'مسح البحث', 'Clear search')}
                    onClick={() => setQuery('')}
                    className="text-on-surface-variant hover:text-on-surface cursor-pointer shrink-0"
                  >
                    <Icon name="close" className="text-label-lg" />
                  </button>
                ) : (
                  <span
                    className="font-mono text-mono-sm text-on-surface-variant bg-surface-container px-gutter-xs py-0.5 rounded-sm border border-outline shrink-0"
                    dir="ltr"
                  >
                    Ctrl+K
                  </span>
                )}
              </label>

              <div className="overflow-x-auto">
                <div
                  role="tablist"
                  aria-label={pick(lang, 'فلاتر المشاريع', 'Project filters')}
                  className="inline-flex items-center gap-gutter-xs p-gutter-xs rounded bg-surface-container border border-outline"
                >
                  {FILTERS.map((f) => {
                    const active = filter === f.id;
                    return (
                      <button
                        key={f.id}
                        type="button"
                        role="tab"
                        aria-selected={active}
                        onClick={() => setFilter(f.id)}
                        className={`inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm font-label text-label-md transition-colors duration-state-change whitespace-nowrap cursor-pointer ${
                          active
                            ? 'bg-primary text-on-primary'
                            : 'bg-transparent text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high'
                        }`}
                      >
                        <Icon name={f.icon} className="text-label-md" filled={active && f.id === 'favorites'} />
                        <span>{pick(lang, f.ar, f.en)}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>
          </section>

          {/* Bulk selection bar */}
          {someSelected ? (
            <div className="px-gutter-lg py-gutter-sm rounded-md bg-surface-container-high border border-primary flex flex-wrap items-center justify-between gap-gutter-md">
              <div className="flex items-center gap-gutter-sm">
                <Icon name="check_box" className="text-title-md text-primary" />
                <span className="font-label text-label-md text-on-surface">
                  {pick(lang, `تم تحديد ${validSelected.size} مشروع`, `${validSelected.size} project(s) selected`)}
                </span>
                <button
                  type="button"
                  onClick={toggleSelectAllVisible}
                  className="font-label text-label-sm text-secondary hover:text-on-surface underline cursor-pointer"
                >
                  {allVisibleSelected
                    ? pick(lang, 'إلغاء تحديد الظاهر', 'Unselect visible')
                    : pick(lang, 'تحديد كل الظاهر', 'Select all visible')}
                </button>
              </div>
              <div className="flex flex-wrap items-center gap-gutter-sm">
                <button
                  type="button"
                  disabled={bulkBusy}
                  onClick={() => void bulkFavorite()}
                  className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-warning text-warning hover:bg-warning hover:text-on-warning font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
                >
                  <Icon name={bulkBusy ? 'hourglass_top' : 'star'} className="text-label-lg" />
                  <span>{pick(lang, 'إضافة للمفضلة', 'Bulk Favorite')}</span>
                </button>
                <button
                  type="button"
                  disabled={bulkBusy}
                  onClick={() => setDeleteTargets(Array.from(validSelected))}
                  className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-error text-error hover:bg-error hover:text-on-error font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
                >
                  <Icon name="delete" className="text-label-lg" />
                  <span>{pick(lang, 'حذف المحدد', 'Bulk Delete')}</span>
                </button>
                <button
                  type="button"
                  onClick={clearSelection}
                  className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-md transition-colors duration-state-change cursor-pointer"
                >
                  <Icon name="close" className="text-label-lg" />
                  <span>{pick(lang, 'إلغاء التحديد', 'Clear')}</span>
                </button>
              </div>
            </div>
          ) : null}

          {/* Projects grid */}
          <section aria-label={pick(lang, 'بطاقات المشاريع', 'Project cards')} className="flex flex-col gap-gutter-md">
            <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
              <h1 className="font-headline text-headline-md text-on-surface">
                {pick(lang, 'المشاريع المفهرسة', 'Indexed Projects')}
              </h1>
              <div className="flex items-center gap-gutter-md">
                {visible.length > 0 ? (
                  <button
                    type="button"
                    onClick={toggleSelectAllVisible}
                    className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container-low border border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant font-label text-label-sm transition-colors duration-state-change cursor-pointer"
                  >
                    <Icon name={allVisibleSelected ? 'check_box' : 'check_box_outline_blank'} className="text-label-lg" />
                    <span>{pick(lang, 'تحديد الكل', 'Select all')}</span>
                  </button>
                ) : null}
                <span className="font-mono text-mono-sm text-on-surface-variant tnum" dir="ltr">
                  {visible.length} / {projects.length} {pick(lang, 'مشروع', 'projects')}
                </span>
              </div>
            </div>

            {visible.length === 0 ? (
              renderEmptyState()
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-gutter-xl items-stretch">
                {visible.map((p) => (
                  <ProjectCard
                    key={p.project}
                    project={p}
                    lang={lang}
                    selected={validSelected.has(p.project)}
                    onToggleSelect={() => toggleSelect(p.project)}
                    onOpen={() => openProj(p, false)}
                    onOpenNewTab={() => openProj(p, true)}
                    onToggleFavorite={() => void toggleFavorite(p.project)}
                    onContextMenu={(e) => setMenu({ x: e.clientX, y: e.clientY, project: p })}
                  />
                ))}
              </div>
            )}

            {/* Refresh status row */}
            {projects.length > 0 ? (
              <div className="flex flex-wrap items-center justify-between gap-gutter-sm pt-gutter-xs">
                <span className="font-mono text-mono-sm text-on-surface-variant">
                  {loading
                    ? pick(lang, 'جارٍ التحديث...', 'Refreshing...')
                    : pick(lang, 'الفهرس محدّث', 'Index up to date')}
                </span>
                <button
                  type="button"
                  onClick={() => void load()}
                  disabled={loading}
                  className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container-low border border-outline text-on-surface-variant hover:text-on-surface font-mono text-mono-sm transition-colors duration-state-change cursor-pointer disabled:opacity-50"
                >
                  <Icon name="refresh" className={`text-label-md ${loading ? 'animate-spin' : ''}`} />
                  <span>{pick(lang, 'تحديث القائمة', 'Refresh list')}</span>
                </button>
              </div>
            ) : null}
          </section>
        </div>
      </div>

      {/* Right-click context menu */}
      {menu ? <ContextMenu x={menu.x} y={menu.y} items={menuItems(menu.project)} onClose={() => setMenu(null)} /> : null}

      {/* Local modals */}
      {coverProject ? <CoverPickerModal project={coverProject} onClose={() => setCoverProject(null)} /> : null}
      {deleteTargets && deleteTargets.length > 0 ? (
        <DeleteProjectModal
          projects={deleteTargets}
          onClose={() => setDeleteTargets(null)}
          onDeleted={(removed) => {
            setSelected((prev) => {
              const next = new Set(prev);
              for (const name of removed) next.delete(name);
              return next;
            });
            setDeleteTargets(null);
          }}
        />
      ) : null}
    </section>
  );
}
