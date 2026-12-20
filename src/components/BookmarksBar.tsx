// Horizontal Bookmarks Bar: global + active-project scoped bookmarks with native
// extracted app icons / cached favicons. Default click opens externally; Ctrl/middle
// opens an internal bookmark tab. Right-click offers Open / Open in tab / Edit /
// Move scope / Delete. Also exposes the Bookmarks Manager and "+ Bookmark" editor.

import { useMemo, useState } from 'react';
import { bridge, isTauri } from '../lib/bridge';
import { pick } from '../lib/i18n';
import { bookmarkIconUrl } from '../lib/thumb';
import type { Bookmark, GoogleHubKind } from '../lib/types';
import { useAppStore } from '../stores/app';
import {
  bookmarkColorClass,
  bookmarkKindIcon,
  GLOBAL_SCOPE,
  selectBookmarksForScope,
  useBookmarksStore,
} from '../stores/bookmarksStore';
import { useTabsStore } from '../stores/tabsStore';
import { ContextMenu, type ContextMenuItem } from './ContextMenu';
import { Icon } from './Icon';

interface MenuState {
  x: number;
  y: number;
  bookmark: Bookmark;
}

/** Google Calendar / Keep links open inside the desktop Workspace Hub webview. */
function googleHubKindForTarget(target: string): GoogleHubKind | null {
  let url: URL;
  try {
    url = new URL(target);
  } catch {
    return null;
  }
  if (url.protocol !== 'https:' && url.protocol !== 'http:') return null;
  const host = url.hostname.toLowerCase();
  if (host === 'calendar.google.com' || host.endsWith('.calendar.google.com')) return 'calendar';
  if (host === 'keep.google.com') return 'keep';
  return null;
}

export function BookmarksBar() {
  const lang = useAppStore((s) => s.lang);
  const activeWs = useAppStore((s) => s.activeWs);
  const openBookmarkEditor = useAppStore((s) => s.openBookmarkEditor);
  const setBookmarksManagerOpen = useAppStore((s) => s.setBookmarksManagerOpen);
  const pushToast = useAppStore((s) => s.pushToast);
  const bookmarks = useBookmarksStore((s) => s.bookmarks);
  const updateBookmark = useBookmarksStore((s) => s.update);
  const removeBookmark = useBookmarksStore((s) => s.remove);
  const openBookmarkTab = useTabsStore((s) => s.openBookmarkTab);
  const openGoogleHubTab = useTabsStore((s) => s.openGoogleHubTab);

  const activeTab = useTabsStore((s) => {
    const list = s.tabs[activeWs];
    return list.find((t) => t.id === s.activeTabs[activeWs]) ?? null;
  });
  const activeProject = activeTab?.kind === 'project' ? activeTab.project ?? null : null;
  const scope = activeProject ?? GLOBAL_SCOPE;

  const visible = useMemo(() => selectBookmarksForScope(bookmarks, scope), [bookmarks, scope]);
  const [menu, setMenu] = useState<MenuState | null>(null);

  const openExternally = async (bm: Bookmark) => {
    try {
      await bridge.platform.openExternal(bm.target);
    } catch (e) {
      pushToast('error', `${pick(lang, 'تعذّر فتح الإشارة', 'Could not open bookmark')}: ${bm.title} — ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const menuItems = (bm: Bookmark): ContextMenuItem[] => {
    const isGlobal = bm.scope === GLOBAL_SCOPE;
    return [
      {
        label: pick(lang, 'فتح', 'Open'),
        icon: 'open_in_new',
        onClick: () => void openExternally(bm),
      },
      {
        label: pick(lang, 'فتح في تبويب', 'Open in tab'),
        icon: 'tab',
        onClick: () => openBookmarkTab(bm, { newTab: true }),
      },
      {
        label: pick(lang, 'تعديل الإشارة...', 'Edit bookmark...'),
        icon: 'edit',
        dividerBefore: true,
        onClick: () => openBookmarkEditor(bm.id),
      },
      {
        label: isGlobal
          ? activeProject
            ? pick(lang, `نقل إلى مشروع ${activeProject}`, `Move to project ${activeProject}`)
            : pick(lang, 'نقل إلى المشروع (افتح مشروعًا أولًا)', 'Move to project (open a project tab first)')
          : pick(lang, 'تحويل إلى إشارة عامة', 'Make global bookmark'),
        icon: isGlobal ? 'workspaces' : 'public',
        disabled: isGlobal && !activeProject,
        onClick: () => {
          const nextScope = isGlobal && activeProject ? activeProject : GLOBAL_SCOPE;
          void updateBookmark(bm.id, { scope: nextScope });
        },
      },
      {
        label: pick(lang, 'فتح مدير الإشارات', 'Open Bookmarks Manager'),
        icon: 'bookmarks',
        dividerBefore: true,
        onClick: () => setBookmarksManagerOpen(true),
      },
      {
        label: pick(lang, 'حذف الإشارة', 'Delete bookmark'),
        icon: 'delete',
        danger: true,
        onClick: () => void removeBookmark(bm.id),
      },
    ];
  };

  return (
    <div className="flex items-center justify-between gap-gutter-md px-gutter-lg py-gutter-xs bg-surface-container-low border-b border-outline overflow-x-auto">
      <div className="flex items-center gap-gutter-sm">
        {visible.length === 0 ? (
          <span className="font-label text-label-md text-on-surface-variant px-gutter-sm">
            {pick(lang, 'لا توجد إشارات بعد — أضف أول إشارة', 'No bookmarks yet — add your first bookmark')}
          </span>
        ) : (
          visible.map((bm) => {
            const imgUrl = bookmarkIconUrl(bm);
            const label = bm.title;
            return (
              <button
                key={bm.id}
                type="button"
                title={bm.target}
                data-bookmark-id={bm.id}
                data-scope={bm.scope}
                onClick={(e) => {
                  if (e.ctrlKey || e.metaKey) {
                    openBookmarkTab(bm, { newTab: true });
                    return;
                  }
                  const hubKind = isTauri() ? googleHubKindForTarget(bm.target) : null;
                  if (hubKind) openGoogleHubTab(hubKind);
                  else void openExternally(bm);
                }}
                onAuxClick={(e) => {
                  if (e.button === 1) {
                    e.preventDefault();
                    openBookmarkTab(bm, { newTab: true });
                  }
                }}
                onMouseDown={(e) => {
                  if (e.button === 1) e.preventDefault();
                }}
                onContextMenu={(e) => {
                  e.preventDefault();
                  setMenu({ x: e.clientX, y: e.clientY, bookmark: bm });
                }}
                className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-transparent border border-transparent text-on-surface-variant hover:bg-surface-container hover:border-outline hover:text-on-surface font-label text-label-md transition-colors duration-state-change whitespace-nowrap cursor-pointer"
              >
                {imgUrl ? (
                  <img
                    src={imgUrl}
                    alt=""
                    className="w-4 h-4 rounded-sm object-contain shrink-0"
                    onError={(e) => {
                      (e.currentTarget as HTMLImageElement).style.display = 'none';
                    }}
                  />
                ) : (
                  <Icon
                    name={bookmarkKindIcon(bm.kind, bm.icon)}
                    className={`text-label-lg ${bookmarkColorClass(bm.color)}`}
                  />
                )}
                <span dir="ltr">{label}</span>
                {bm.scope !== GLOBAL_SCOPE ? (
                  <span className="w-1.5 h-1.5 rounded-full bg-primary" aria-hidden="true" />
                ) : null}
              </button>
            );
          })
        )}
      </div>

      <div className="flex items-center gap-gutter-xs shrink-0">
        <button
          type="button"
          onClick={() => setBookmarksManagerOpen(true)}
          title={pick(lang, 'مدير الإشارات', 'Bookmarks Manager')}
          aria-label={pick(lang, 'مدير الإشارات', 'Bookmarks Manager')}
          className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant transition-colors duration-state-change cursor-pointer"
        >
          <Icon name="bookmarks" className="text-label-md text-secondary" />
          <span className="font-mono text-mono-sm tnum" dir="ltr">
            {visible.length}
          </span>
        </button>

        <button
          type="button"
          onClick={() => openBookmarkEditor(null)}
          className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant transition-colors duration-state-change whitespace-nowrap cursor-pointer"
        >
          <Icon name="add" className="text-label-md text-secondary" />
          <span className="font-mono text-mono-sm" dir="ltr">
            + Bookmark
          </span>
        </button>
      </div>

      {menu ? (
        <ContextMenu x={menu.x} y={menu.y} items={menuItems(menu.bookmark)} onClose={() => setMenu(null)} />
      ) : null}
    </div>
  );
}
