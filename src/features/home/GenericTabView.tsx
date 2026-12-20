// Generic tab view for `bookmark` and `tool` tabs: shows the real target / path with
// action buttons to open it externally, copy the target, reveal local paths in the file
// manager, or edit the bookmark. Never a dead placeholder.

import { useState } from 'react';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import { bookmarkColorClass, bookmarkKindIcon, GLOBAL_SCOPE, useBookmarksStore } from '../../stores/bookmarksStore';
import { useTabsStore } from '../../stores/tabsStore';
import { useAppStore } from '../../stores/app';
import type { TabItem } from '../../lib/types';
import { Icon } from '../../components/Icon';
import { toolKindIcon } from '../../stores/tabsStore';

export interface GenericTabViewProps {
  tab: TabItem;
}

async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // fall through to legacy path
  }
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}

export function GenericTabView({ tab }: GenericTabViewProps) {
  const lang = useAppStore((s) => s.lang);
  const pushToast = useAppStore((s) => s.pushToast);
  const openBookmarkEditor = useAppStore((s) => s.openBookmarkEditor);
  const bookmarks = useBookmarksStore((s) => s.bookmarks);
  const duplicateActive = useTabsStore((s) => s.duplicateActive);
  const [busy, setBusy] = useState(false);

  const bookmark = tab.kind === 'bookmark' ? bookmarks.find((b) => b.id === tab.bookmarkId) ?? null : null;
  const title = bookmark?.title ?? tab.title;
  const target = bookmark?.target ?? tab.target ?? '';
  const kind = bookmark?.kind ?? tab.toolKind ?? 'file';
  const isBookmark = tab.kind === 'bookmark';

  const openTarget = async () => {
    if (!target.trim()) {
      pushToast('warning', pick(lang, 'لا يوجد هدف محدد لهذا التبويب', 'This tab has no target set'));
      return;
    }
    setBusy(true);
    try {
      await bridge.platform.openExternal(target);
    } catch (e) {
      pushToast('error', `${pick(lang, 'تعذّر الفتح', 'Could not open')}: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const revealTarget = async () => {
    if (!target.trim()) return;
    try {
      await bridge.platform.revealInFileManager(target);
    } catch (e) {
      pushToast('error', `${pick(lang, 'تعذّر الإظهار في المستكشف', 'Could not reveal in File Explorer')}: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const copyTarget = async () => {
    const ok = await copyText(target);
    if (ok) pushToast('success', pick(lang, 'تم نسخ المسار / الرابط', 'Target copied'));
    else pushToast('error', pick(lang, 'تعذّر النسخ إلى الحافظة', 'Could not copy to clipboard'));
  };

  const kindLabel = isBookmark
    ? bookmark?.kind === 'app'
      ? pick(lang, 'تطبيق', 'Application')
      : bookmark?.kind === 'folder'
        ? pick(lang, 'مجلد', 'Folder')
        : 'URL'
    : toolKindIcon(kind) === 'folder'
      ? pick(lang, 'مجلد', 'Folder')
      : kind;

  const isLocalPath = !/^https?:\/\//i.test(target);

  return (
    <section
      aria-label={title}
      className="w-full h-full rounded-md bg-surface-container border border-secondary overflow-hidden flex flex-col"
    >
      <div className="px-gutter-lg py-gutter-xs bg-surface-container-low border-b border-outline flex items-center justify-between gap-gutter-sm shrink-0">
        <div className="flex items-center gap-gutter-sm min-w-0" dir="ltr">
          <span className="w-2.5 h-2.5 rounded-full bg-primary shrink-0" aria-hidden="true" />
          <span className="font-mono text-mono-sm text-secondary whitespace-nowrap">root@rasd:~$</span>
          <span className="font-mono text-mono-sm text-on-surface whitespace-nowrap">
            show --{isBookmark ? 'bookmark' : 'tool'} {title}
          </span>
        </div>
        <span className="font-mono text-mono-sm text-on-surface-variant hidden sm:inline">{kindLabel}</span>
      </div>

      <div className="flex-1 overflow-y-auto">
        <div className="w-full max-w-3xl mx-auto px-page-margin py-gutter-xl flex flex-col gap-gutter-lg">
          <header className="flex items-start gap-gutter-md">
            <div className={`w-11 h-11 rounded-md bg-surface-container-high border border-outline flex items-center justify-center shrink-0 ${bookmark ? bookmarkColorClass(bookmark.color) : 'text-secondary'}`}>
              <Icon
                name={bookmark ? bookmarkKindIcon(bookmark.kind, bookmark.icon) : toolKindIcon(kind)}
                className="text-headline-md"
              />
            </div>
            <div className="flex flex-col gap-gutter-xs min-w-0">
              <h1 className="font-headline text-headline-lg text-on-surface break-words">{title}</h1>
              <span className="font-mono text-mono-sm text-on-surface-variant break-all" dir="ltr">
                {target || '—'}
              </span>
              {bookmark ? (
                <span className="font-mono text-mono-sm text-secondary">
                  {bookmark.scope === GLOBAL_SCOPE
                    ? pick(lang, 'إشارة عامة', 'Global bookmark')
                    : pick(lang, `إشارة مشروع: ${bookmark.scope}`, `Project bookmark: ${bookmark.scope}`)}
                </span>
              ) : tab.project ? (
                <span className="font-mono text-mono-sm text-secondary">
                  {pick(lang, `أداة ضمن مشروع: ${tab.project}`, `Tool in project: ${tab.project}`)}
                </span>
              ) : null}
            </div>
          </header>

          <div className="p-gutter-md rounded-md bg-surface-container-low border border-outline flex flex-col gap-gutter-sm">
            <div className="grid grid-cols-[auto_1fr] gap-x-gutter-md gap-y-gutter-xs font-mono text-mono-sm">
              <span className="text-on-surface-variant">{pick(lang, 'النوع', 'Kind')}</span>
              <span className="text-on-surface" dir="ltr">{kind}</span>
              <span className="text-on-surface-variant">{pick(lang, 'الهدف', 'Target')}</span>
              <span className="text-on-surface break-all" dir="ltr">{target || '—'}</span>
              {bookmark ? (
                <>
                  <span className="text-on-surface-variant">{pick(lang, 'أضيف في', 'Added')}</span>
                  <span className="text-on-surface" dir="ltr">{bookmark.createdAt ? bookmark.createdAt.slice(0, 16).replace('T', ' ') : '—'}</span>
                </>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center gap-gutter-sm pt-gutter-xs border-t border-outline">
              <button
                type="button"
                disabled={busy || !target}
                onClick={() => void openTarget()}
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
              >
                <Icon name={busy ? 'hourglass_top' : 'open_in_new'} className="text-label-lg" />
                <span>{pick(lang, 'فتح', 'Open')}</span>
              </button>
              <button
                type="button"
                disabled={!target}
                onClick={() => void copyTarget()}
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
              >
                <Icon name="content_copy" className="text-label-lg text-secondary" />
                <span>{pick(lang, 'نسخ الهدف', 'Copy target')}</span>
              </button>
              {isLocalPath ? (
                <button
                  type="button"
                  disabled={!target}
                  onClick={() => void revealTarget()}
                  className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
                >
                  <Icon name="folder_open" className="text-label-lg text-secondary" />
                  <span>{pick(lang, 'إظهار في المستكشف', 'Reveal in File Explorer')}</span>
                </button>
              ) : null}
              <button
                type="button"
                onClick={() => duplicateActive()}
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary font-label text-label-md transition-colors duration-state-change cursor-pointer"
              >
                <Icon name="content_copy" className="text-label-lg text-on-surface-variant" />
                <span>{pick(lang, 'تكرار التبويب', 'Duplicate tab')}</span>
              </button>
              {bookmark ? (
                <button
                  type="button"
                  onClick={() => openBookmarkEditor(bookmark.id)}
                  className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-secondary text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors duration-state-change cursor-pointer"
                >
                  <Icon name="edit" className="text-label-lg text-secondary" />
                  <span>{pick(lang, 'تعديل الإشارة', 'Edit bookmark')}</span>
                </button>
              ) : null}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
