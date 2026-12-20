// Full Bookmarks Manager modal: search, scope filters (global / per project),
// reorder, edit (opens BookmarkEditorModal on top), delete with inline confirm,
// retry native icon / favicon extraction, open externally or in an internal tab.

import { useMemo, useState } from 'react';
import { bridge } from '../../lib/bridge';
import { formatStampDate } from '../../lib/format';
import { pick } from '../../lib/i18n';
import { bookmarkIconUrl } from '../../lib/thumb';
import type { Bookmark } from '../../lib/types';
import { useAppStore } from '../../stores/app';
import {
  bookmarkColorClass,
  bookmarkKindIcon,
  GLOBAL_SCOPE,
  useBookmarksStore,
} from '../../stores/bookmarksStore';
import { useTabsStore } from '../../stores/tabsStore';
import { Icon } from '../../components/Icon';
import { Modal } from '../../components/Modal';

function scopeLabel(scope: string, lang: 'ar' | 'en'): string {
  if (scope === GLOBAL_SCOPE) return pick(lang, 'عام', 'Global');
  return pick(lang, `مشروع: ${scope}`, `Project: ${scope}`);
}

export function BookmarksManagerModal() {
  const lang = useAppStore((s) => s.lang);
  const setBookmarksManagerOpen = useAppStore((s) => s.setBookmarksManagerOpen);
  const openBookmarkEditor = useAppStore((s) => s.openBookmarkEditor);
  const pushToast = useAppStore((s) => s.pushToast);

  const bookmarks = useBookmarksStore((s) => s.bookmarks);
  const removeBookmark = useBookmarksStore((s) => s.remove);
  const reorderBookmarks = useBookmarksStore((s) => s.reorder);
  const retryIcon = useBookmarksStore((s) => s.retryIcon);
  const openBookmarkTab = useTabsStore((s) => s.openBookmarkTab);

  const [query, setQuery] = useState('');
  const [scopeFilter, setScopeFilter] = useState<string>('all');
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const close = () => setBookmarksManagerOpen(false);

  const scopeCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const b of bookmarks) counts.set(b.scope, (counts.get(b.scope) ?? 0) + 1);
    return counts;
  }, [bookmarks]);

  const scopes = useMemo(() => {
    const out: string[] = [GLOBAL_SCOPE];
    for (const b of bookmarks) {
      if (!out.includes(b.scope)) out.push(b.scope);
    }
    return out;
  }, [bookmarks]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return bookmarks.filter((b) => {
      if (scopeFilter !== 'all' && b.scope !== scopeFilter) return false;
      if (!q) return true;
      return `${b.title} ${b.target} ${b.scope} ${b.kind}`.toLowerCase().includes(q);
    });
  }, [bookmarks, query, scopeFilter]);

  const openExternally = async (bm: Bookmark) => {
    try {
      await bridge.platform.openExternal(bm.target);
    } catch (e) {
      pushToast(
        'error',
        `${pick(lang, 'تعذّر فتح الإشارة', 'Could not open bookmark')}: ${e instanceof Error ? e.message : String(e)}`,
      );
    }
  };

  const move = async (bm: Bookmark, dir: -1 | 1) => {
    const visibleIds = filtered.map((b) => b.id);
    const visIdx = visibleIds.indexOf(bm.id);
    const swapId = visibleIds[visIdx + dir];
    if (!swapId) return;
    const allIds = bookmarks.map((b) => b.id);
    const from = allIds.indexOf(bm.id);
    const to = allIds.indexOf(swapId);
    if (from < 0 || to < 0) return;
    const next = [...allIds];
    next.splice(from, 1);
    next.splice(to, 0, bm.id);
    setBusyId(bm.id);
    await reorderBookmarks(next);
    setBusyId(null);
  };

  const handleRetry = async (bm: Bookmark) => {
    if (busyId) return;
    setBusyId(bm.id);
    await retryIcon(bm.id);
    setBusyId(null);
    pushToast(
      'info',
      pick(lang, `تمت إعادة محاولة جلب أيقونة «${bm.title}»`, `Retried icon lookup for "${bm.title}"`),
    );
  };

  const handleDelete = async (bm: Bookmark) => {
    if (busyId) return;
    setBusyId(bm.id);
    const ok = await removeBookmark(bm.id);
    setBusyId(null);
    setConfirmId(null);
    if (!ok) {
      pushToast('error', pick(lang, 'تعذّر حذف الإشارة', 'Could not delete bookmark'));
    }
  };

  const firstVisibleIdx = (id: string) => filtered.findIndex((b) => b.id === id);

  return (
    <Modal
      title={pick(lang, 'مدير الإشارات', 'Bookmarks Manager')}
      subtitle="bookmark --manage --all-scopes"
      icon="bookmarks"
      iconClass="text-warning"
      onClose={close}
      maxWidthClass="max-w-4xl"
      footer={
        <>
          <span className="me-auto font-mono text-mono-sm text-on-surface-variant tnum" dir="ltr">
            {filtered.length} / {bookmarks.length} bookmarks
          </span>
          <button
            type="button"
            onClick={() => openBookmarkEditor(null)}
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer"
          >
            <Icon name="add" className="text-label-lg" />
            <span>{pick(lang, '+ إضافة إشارة', '+ Add Bookmark')}</span>
          </button>
          <button
            type="button"
            onClick={close}
            className="px-gutter-md py-gutter-xs rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-outline-variant font-label text-label-md transition-colors duration-state-change cursor-pointer"
          >
            {pick(lang, 'إغلاق', 'Close')}
          </button>
        </>
      }
    >
      {/* Search + scope filter */}
      <div className="flex flex-col gap-gutter-sm">
        <label className="flex items-center gap-gutter-sm w-full rounded bg-surface border border-outline px-gutter-md py-gutter-xs focus-within:border-secondary">
          <Icon name="search" className="text-title-md text-secondary shrink-0" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={pick(lang, 'ابحث بالعنوان أو الرابط أو النطاق...', 'Search by title, target or scope...')}
            className="w-full bg-transparent border-0 p-0 font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:outline-none focus:ring-0"
            autoComplete="off"
            spellCheck={false}
            dir="auto"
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
          ) : null}
        </label>

        <div className="flex flex-wrap items-center gap-gutter-xs">
          <button
            type="button"
            onClick={() => setScopeFilter('all')}
            aria-pressed={scopeFilter === 'all'}
            className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm border font-label text-label-sm transition-colors duration-state-change cursor-pointer ${
              scopeFilter === 'all'
                ? 'bg-primary text-on-primary border-primary'
                : 'bg-surface-container-low border-outline text-on-surface-variant hover:text-on-surface'
            }`}
          >
            <Icon name="select_all" className="text-label-md" />
            <span>{pick(lang, 'الكل', 'All')}</span>
            <span className="font-mono text-mono-sm tnum" dir="ltr">
              {bookmarks.length}
            </span>
          </button>
          {scopes.map((sc) => {
            const active = scopeFilter === sc;
            return (
              <button
                key={sc}
                type="button"
                onClick={() => setScopeFilter(sc)}
                aria-pressed={active}
                className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm border font-label text-label-sm transition-colors duration-state-change cursor-pointer ${
                  active
                    ? 'bg-secondary text-on-secondary border-secondary'
                    : 'bg-surface-container-low border-outline text-on-surface-variant hover:text-on-surface'
                }`}
              >
                <Icon name={sc === GLOBAL_SCOPE ? 'public' : 'workspaces'} className="text-label-md" />
                <span className="max-w-[180px] truncate">{scopeLabel(sc, lang)}</span>
                <span className="font-mono text-mono-sm tnum" dir="ltr">
                  {scopeCounts.get(sc) ?? 0}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Bookmarks list */}
      {filtered.length === 0 ? (
        <div className="p-gutter-xl rounded-md bg-surface-container-low border border-dashed border-outline-variant flex flex-col items-center gap-gutter-sm text-center">
          <Icon name="bookmark_border" className="text-display-md text-on-surface-variant" />
          <span className="font-label text-label-md text-on-surface-variant">
            {bookmarks.length === 0
              ? pick(lang, 'لا توجد إشارات بعد — أضف أول إشارة الآن.', 'No bookmarks yet — add your first bookmark.')
              : pick(lang, 'لا توجد إشارات مطابقة للبحث أو النطاق.', 'No bookmarks match the search or scope.')}
          </span>
        </div>
      ) : (
        <div className="flex flex-col gap-gutter-xs">
          {filtered.map((bm) => {
            const imgUrl = bookmarkIconUrl(bm);
            const idx = firstVisibleIdx(bm.id);
            const confirming = confirmId === bm.id;
            const busy = busyId === bm.id;
            const canRetry = (bm.kind === 'app' || bm.kind === 'url') && !bm.iconRoute;
            return (
              <div
                key={bm.id}
                className="px-gutter-md py-gutter-sm rounded-md bg-surface-container-low border border-outline hover:border-outline-variant flex flex-col sm:flex-row sm:items-center gap-gutter-sm"
              >
                <div className="flex items-center gap-gutter-sm min-w-0 flex-1">
                  <span className="font-mono text-mono-sm text-on-surface-variant tnum w-6 shrink-0 text-center" dir="ltr">
                    {idx + 1}
                  </span>
                  <span className="w-9 h-9 rounded-sm bg-surface-container border border-outline flex items-center justify-center shrink-0">
                    {imgUrl ? (
                      <img
                        src={imgUrl}
                        alt=""
                        className="w-5 h-5 object-contain rounded-sm"
                        onError={(e) => {
                          (e.currentTarget as HTMLImageElement).style.display = 'none';
                        }}
                      />
                    ) : (
                      <Icon
                        name={bookmarkKindIcon(bm.kind, bm.icon)}
                        className={`text-title-md ${bookmarkColorClass(bm.color)}`}
                      />
                    )}
                  </span>
                  <span className="flex flex-col min-w-0">
                    <span className="font-label text-label-md text-on-surface truncate" dir="auto">
                      {bm.title}
                    </span>
                    <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr" title={bm.target}>
                      {bm.target}
                    </span>
                    <span className="flex flex-wrap items-center gap-gutter-xs pt-0.5">
                      <span className="px-gutter-xs py-0 rounded-sm bg-surface-container border border-outline font-mono text-[10px] text-on-surface-variant uppercase">
                        {bm.kind}
                      </span>
                      <span
                        className={`px-gutter-xs py-0 rounded-sm border font-label text-[10px] ${
                          bm.scope === GLOBAL_SCOPE
                            ? 'bg-secondary-container text-on-secondary-container border-secondary'
                            : 'bg-primary-container text-on-primary-container border-primary'
                        }`}
                      >
                        {scopeLabel(bm.scope, lang)}
                      </span>
                      <span className="font-mono text-[10px] text-on-surface-variant tnum" dir="ltr">
                        {formatStampDate(bm.createdAt)}
                      </span>
                    </span>
                  </span>
                </div>

                <div className="flex items-center gap-gutter-xs shrink-0 self-end sm:self-auto">
                  {confirming ? (
                    <>
                      <span className="font-label text-label-sm text-error me-gutter-xs">
                        {pick(lang, 'تأكيد الحذف؟', 'Delete?')}
                      </span>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleDelete(bm)}
                        title={pick(lang, 'تأكيد الحذف', 'Confirm delete')}
                        className="inline-flex items-center justify-center w-7 h-7 rounded-sm bg-error text-on-error hover:bg-error/85 cursor-pointer disabled:opacity-50"
                      >
                        <Icon name="check" className="text-label-lg" />
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setConfirmId(null)}
                        title={pick(lang, 'إلغاء', 'Cancel')}
                        className="inline-flex items-center justify-center w-7 h-7 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface cursor-pointer"
                      >
                        <Icon name="close" className="text-label-lg" />
                      </button>
                    </>
                  ) : (
                    <>
                      <button
                        type="button"
                        disabled={idx === 0 || busy}
                        onClick={() => void move(bm, -1)}
                        title={pick(lang, 'نقل لأعلى', 'Move up')}
                        aria-label={pick(lang, 'نقل لأعلى', 'Move up')}
                        className="inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:bg-surface-container-highest hover:text-on-surface cursor-pointer disabled:opacity-30 disabled:cursor-default"
                      >
                        <Icon name="arrow_upward" className="text-label-lg" />
                      </button>
                      <button
                        type="button"
                        disabled={idx === filtered.length - 1 || busy}
                        onClick={() => void move(bm, 1)}
                        title={pick(lang, 'نقل لأسفل', 'Move down')}
                        aria-label={pick(lang, 'نقل لأسفل', 'Move down')}
                        className="inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:bg-surface-container-highest hover:text-on-surface cursor-pointer disabled:opacity-30 disabled:cursor-default"
                      >
                        <Icon name="arrow_downward" className="text-label-lg" />
                      </button>
                      {canRetry ? (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleRetry(bm)}
                          title={pick(lang, 'إعادة محاولة جلب الأيقونة', 'Retry icon lookup')}
                          aria-label={pick(lang, 'إعادة محاولة جلب الأيقونة', 'Retry icon lookup')}
                          className="inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:bg-surface-container-highest hover:text-secondary cursor-pointer disabled:opacity-50"
                        >
                          <Icon name={busy ? 'hourglass_top' : 'image_search'} className="text-label-lg" />
                        </button>
                      ) : null}
                      <button
                        type="button"
                        onClick={() => void openExternally(bm)}
                        title={pick(lang, 'فتح خارجيًا', 'Open externally')}
                        aria-label={pick(lang, 'فتح خارجيًا', 'Open externally')}
                        className="inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:bg-surface-container-highest hover:text-primary cursor-pointer"
                      >
                        <Icon name="open_in_new" className="text-label-lg" />
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          openBookmarkTab(bm, { newTab: true });
                          close();
                        }}
                        title={pick(lang, 'فتح في تبويب جديد', 'Open in new tab')}
                        aria-label={pick(lang, 'فتح في تبويب جديد', 'Open in new tab')}
                        className="inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:bg-surface-container-highest hover:text-secondary cursor-pointer"
                      >
                        <Icon name="tab" className="text-label-lg" />
                      </button>
                      <button
                        type="button"
                        onClick={() => openBookmarkEditor(bm.id)}
                        title={pick(lang, 'تعديل الإشارة', 'Edit bookmark')}
                        aria-label={pick(lang, 'تعديل الإشارة', 'Edit bookmark')}
                        className="inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:bg-surface-container-highest hover:text-secondary cursor-pointer"
                      >
                        <Icon name="edit" className="text-label-lg" />
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmId(bm.id)}
                        title={pick(lang, 'حذف الإشارة', 'Delete bookmark')}
                        aria-label={pick(lang, 'حذف الإشارة', 'Delete bookmark')}
                        className="inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:bg-error-container hover:text-error cursor-pointer"
                      >
                        <Icon name="delete" className="text-label-lg" />
                      </button>
                    </>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </Modal>
  );
}
