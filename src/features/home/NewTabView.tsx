// "New Tab" page: a tiled terminal-styled start page with real quick actions — recent
// projects, bookmarks (global + active scope), and shortcuts to create a project or
// open the Walker launcher. Every element triggers a real action.

import { useMemo } from 'react';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import { useAppStore } from '../../stores/app';
import {
  bookmarkColorClass,
  bookmarkKindIcon,
  selectBookmarksForScope,
  useBookmarksStore,
} from '../../stores/bookmarksStore';
import { useProjectsStore } from '../../stores/projectsStore';
import { useTabsStore } from '../../stores/tabsStore';
import { Icon } from '../../components/Icon';

export function NewTabView() {
  const lang = useAppStore((s) => s.lang);
  const setModal = useAppStore((s) => s.setModal);
  const setLauncherOpen = useAppStore((s) => s.setLauncherOpen);
  const pushToast = useAppStore((s) => s.pushToast);

  const projects = useProjectsStore((s) => s.projects);
  const bookmarks = useBookmarksStore((s) => s.bookmarks);
  const openProject = useTabsStore((s) => s.openProject);
  const openBookmarkTab = useTabsStore((s) => s.openBookmarkTab);

  const recentProjects = useMemo(
    () =>
      [...projects]
        .sort((a, b) => {
          const av = a.lastVisit ? Date.parse(a.lastVisit.replace(' ', 'T')) || 0 : 0;
          const bv = b.lastVisit ? Date.parse(b.lastVisit.replace(' ', 'T')) || 0 : 0;
          return bv - av || (b.latestMtime ?? 0) - (a.latestMtime ?? 0);
        })
        .slice(0, 6),
    [projects],
  );
  const globalBookmarks = useMemo(() => selectBookmarksForScope(bookmarks, '__GLOBAL__').slice(0, 8), [bookmarks]);

  const openExternal = (bm: (typeof bookmarks)[number]) => {
    void bridge.platform.openExternal(bm.target).catch((e) => {
      pushToast('error', `${pick(lang, 'تعذّر الفتح', 'Could not open')}: ${e instanceof Error ? e.message : String(e)}`);
    });
  };

  return (
    <section
      aria-label={pick(lang, 'تبويب جديد', 'New Tab')}
      className="w-full h-full rounded-md bg-surface-container border border-secondary overflow-hidden flex flex-col"
    >
      <div className="px-gutter-lg py-gutter-xs bg-surface-container-low border-b border-outline flex items-center justify-between gap-gutter-sm shrink-0">
        <div className="flex items-center gap-gutter-sm" dir="ltr">
          <span className="w-2.5 h-2.5 rounded-full bg-primary shrink-0" aria-hidden="true" />
          <span className="font-mono text-mono-sm text-secondary whitespace-nowrap">root@rasd:~$</span>
          <span className="font-mono text-mono-sm text-on-surface whitespace-nowrap">new-tab --quick-start</span>
        </div>
        <span className="font-mono text-mono-sm text-on-surface-variant hidden sm:inline" dir="ltr">
          TAB // READY
        </span>
      </div>

      <div className="flex-1 overflow-y-auto">
        <div className="w-full max-w-5xl mx-auto px-page-margin py-gutter-xl flex flex-col gap-gutter-xl">
          <header className="flex flex-col items-start gap-gutter-sm">
            <div className="flex items-center gap-gutter-sm">
              <Icon name="tab" className="text-display-md text-secondary" />
              <h1 className="font-headline text-headline-lg text-on-surface">
                {pick(lang, 'تبويب جديد', 'New Tab')}
              </h1>
            </div>
            <p className="font-body text-body-md text-on-surface-variant max-w-2xl">
              {pick(
                lang,
                'اختر مشروعًا لفتحه في مساحة العمل، أو أطلق مشغّل الأوامر Walker (Ctrl+Space) للوصول إلى كل الأوامر والإشارات والثيمات.',
                'Pick a project to open in this workspace, or summon the Walker launcher (Ctrl+Space) to reach every command, bookmark and theme.',
              )}
            </p>
          </header>

          <div className="flex flex-wrap items-center gap-gutter-sm">
            <button
              type="button"
              onClick={() => setModal('newProject')}
              className="inline-flex items-center gap-gutter-sm px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer"
            >
              <Icon name="add" className="text-title-md" />
              <span>{pick(lang, 'مشروع جديد', 'New project')}</span>
            </button>
            <button
              type="button"
              onClick={() => setLauncherOpen(true)}
              className="inline-flex items-center gap-gutter-sm px-gutter-lg py-gutter-sm rounded bg-surface-container border border-secondary text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors duration-state-change cursor-pointer"
            >
              <Icon name="search" className="text-title-md text-secondary" />
              <span>{pick(lang, 'فتح مشغّل الأوامر', 'Open command launcher')}</span>
            </button>
          </div>

          {/* Recent projects */}
          <section className="flex flex-col gap-gutter-sm">
            <h2 className="font-headline text-title-md text-on-surface">
              {pick(lang, 'المشاريع الأخيرة', 'Recent projects')}
            </h2>
            {recentProjects.length === 0 ? (
              <div className="p-gutter-lg rounded-md bg-surface-container-low border border-dashed border-outline-variant font-label text-label-md text-on-surface-variant text-center">
                {pick(lang, 'لا توجد مشاريع بعد — أنشئ مشروعك الأول للبدء.', 'No projects yet — create your first project to get started.')}
              </div>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-gutter-md">
                {recentProjects.map((p) => (
                  <button
                    key={p.project}
                    type="button"
                    onClick={() => openProject(p.project, { newTab: true })}
                    className="p-gutter-md rounded-md bg-surface-container-low border border-outline hover:border-secondary hover:bg-surface-container-high flex items-center justify-between gap-gutter-sm text-start transition-colors duration-state-change cursor-pointer"
                  >
                    <span className="flex items-center gap-gutter-sm min-w-0">
                      <Icon name="architecture" className="text-title-md text-primary shrink-0" />
                      <span className="flex flex-col min-w-0">
                        <span className="font-label text-label-md text-on-surface truncate">{p.project}</span>
                        <span className="font-mono text-mono-sm text-on-surface-variant tnum" dir="ltr">
                          {p.fileCount} files
                        </span>
                      </span>
                    </span>
                    <Icon name={lang === 'ar' ? 'chevron_left' : 'chevron_right'} className="text-title-md text-on-surface-variant shrink-0" />
                  </button>
                ))}
              </div>
            )}
          </section>

          {/* Bookmarks */}
          <section className="flex flex-col gap-gutter-sm">
            <h2 className="font-headline text-title-md text-on-surface">
              {pick(lang, 'الإشارات العامة', 'Global bookmarks')}
            </h2>
            {globalBookmarks.length === 0 ? (
              <div className="p-gutter-lg rounded-md bg-surface-container-low border border-dashed border-outline-variant font-label text-label-md text-on-surface-variant text-center">
                {pick(lang, 'لا توجد إشارات عامة بعد.', 'No global bookmarks yet.')}
              </div>
            ) : (
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-gutter-md">
                {globalBookmarks.map((bm) => (
                  <div
                    key={bm.id}
                    className="p-gutter-md rounded-md bg-surface-container-low border border-outline hover:border-outline-variant flex flex-col gap-gutter-sm"
                  >
                    <button
                      type="button"
                      onClick={() => void openExternal(bm)}
                      className="flex items-center gap-gutter-sm text-start cursor-pointer group"
                      title={bm.target}
                    >
                      <Icon name={bookmarkKindIcon(bm.kind, bm.icon)} className={`text-title-md ${bookmarkColorClass(bm.color)} shrink-0`} />
                      <span className="font-label text-label-md text-on-surface group-hover:text-primary truncate" dir="ltr">
                        {bm.title}
                      </span>
                    </button>
                    <button
                      type="button"
                      onClick={() => openBookmarkTab(bm, { newTab: true })}
                      className="self-start inline-flex items-center gap-gutter-xs font-label text-label-sm text-secondary hover:text-on-surface cursor-pointer"
                    >
                      <Icon name="tab" className="text-label-md" />
                      <span>{pick(lang, 'فتح في تبويب', 'Open in tab')}</span>
                    </button>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>
    </section>
  );
}
