// Floating / Docked Preview Panel shared by both modes:
// real preview engines via `PreviewContent` (PDFium, images, text, Word, Excel
// Fast View, video streaming, archive browser), 4-column properties grid,
// related-files jump box, conditional DWG CTA, Open External / Copy Path /
// Quick Print / Reveal / Activity History actions.

import { useState } from 'react';
import { Icon } from '../../components/Icon';
import type { ExplorerItem, Lang, PreviewDetails, RelatedFile } from '../../lib/types';
import { PreviewContent } from '../preview/PreviewContent';
import { localizeRelationType } from '../relations/relationsLayout';
import { ItemBadges, TagChips } from './ItemBits';
import {
  formatDateTime,
  formatUnix,
  itemDisplaySize,
  itemExtBadge,
  itemIcon,
  itemIconClass,
  itemTypeLabel,
} from './model';

export interface PreviewActions {
  onClose: () => void;
  onOpenExternal: (item: ExplorerItem) => void;
  onCopyPath: (item: ExplorerItem) => void;
  onQuickPrint: (item: ExplorerItem) => void;
  onReveal: (item: ExplorerItem) => void;
  onDwg: (item: ExplorerItem) => void;
  onOpenHistory: (item: ExplorerItem) => void;
  onJumpRelated: (file: RelatedFile) => void;
  onOpenRelations: (item: ExplorerItem) => void;
  onToggleFavorite?: (item: ExplorerItem) => void;
  onRestore?: (item: ExplorerItem) => void;
}

export type FloatingPreviewState = 'normal' | 'maximized' | 'minimized';

export interface PreviewPanelProps {
  mode: 'floating' | 'docked';
  lang: Lang;
  details: PreviewDetails | null;
  loading: boolean;
  error: string | null;
  item: ExplorerItem | null;
  actions: PreviewActions;
  printing?: boolean;
  /** Opens the Archive Browser for archive items (provided by the host). */
  onArchiveOpen?: (item: ExplorerItem) => void;
  /** Optional controlled window state for floating mode. */
  windowState?: FloatingPreviewState;
  onWindowStateChange?: (next: FloatingPreviewState) => void;
}

interface PreviewBodyProps extends PreviewPanelProps {
  floatingState: FloatingPreviewState;
  onSetFloatingState: (next: FloatingPreviewState) => void;
}

function PreviewBody({
  mode,
  lang,
  details,
  loading,
  error,
  item,
  actions,
  printing,
  onArchiveOpen,
  floatingState,
  onSetFloatingState,
}: PreviewBodyProps) {
  const isMaximized = floatingState === 'maximized';

  const minimizeBtn =
    mode === 'floating' ? (
      <button
        type="button"
        title={lang === 'ar' ? 'تصغير المعاينة' : 'Minimize preview'}
        aria-label={lang === 'ar' ? 'تصغير المعاينة' : 'Minimize preview'}
        className="inline-flex items-center justify-center w-7 h-7 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-secondary hover:border-secondary transition-colors cursor-pointer"
        onMouseDown={(e) => e.stopPropagation()}
        onClick={(e) => {
          e.stopPropagation();
          onSetFloatingState('minimized');
        }}
      >
        <Icon name="remove" className="text-title-md" />
      </button>
    ) : null;

  const maximizeBtn =
    mode === 'floating' ? (
      <button
        type="button"
        title={
          isMaximized
            ? lang === 'ar'
              ? 'استعادة الحجم'
              : 'Restore size'
            : lang === 'ar'
              ? 'تكبير المعاينة'
              : 'Maximize preview'
        }
        aria-label={
          isMaximized
            ? lang === 'ar'
              ? 'استعادة الحجم'
              : 'Restore size'
            : lang === 'ar'
              ? 'تكبير المعاينة'
              : 'Maximize preview'
        }
        className="inline-flex items-center justify-center w-7 h-7 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-secondary hover:border-secondary transition-colors cursor-pointer"
        onMouseDown={(e) => e.stopPropagation()}
        onClick={(e) => {
          e.stopPropagation();
          onSetFloatingState(isMaximized ? 'normal' : 'maximized');
        }}
      >
        <Icon name={isMaximized ? 'close_fullscreen' : 'open_in_full'} className="text-label-lg" />
      </button>
    ) : null;

  const closeBtn = (
    <button
      type="button"
      title={lang === 'ar' ? 'إغلاق المعاينة' : 'Close preview'}
      aria-label={lang === 'ar' ? 'إغلاق المعاينة' : 'Close preview'}
      className="inline-flex items-center justify-center w-7 h-7 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-error hover:border-error transition-colors cursor-pointer"
      onMouseDown={(e) => e.stopPropagation()}
      onClick={(e) => {
        e.stopPropagation();
        actions.onClose();
      }}
    >
      <Icon name="close" className="text-title-md" />
    </button>
  );

  const titlebar = (
    <div className="px-gutter-lg py-gutter-xs bg-surface-container-low border-b border-outline flex items-center justify-between gap-gutter-sm shrink-0">
      <div className="flex items-center gap-gutter-xs min-w-0">
        <span className="w-2.5 h-2.5 rounded-full bg-secondary shrink-0" aria-hidden="true" />
        <span className="font-mono text-mono-sm text-secondary truncate" dir="ltr">
          preview --{mode}
        </span>
      </div>
      <div className="flex items-center gap-gutter-xs shrink-0">
        {details ? (
          <span
            className="font-mono text-mono-sm px-gutter-sm py-0.5 rounded-sm bg-secondary-container text-on-secondary-container max-w-[10rem] truncate me-1"
            dir="ltr"
            title={itemTypeLabel(details.item, lang)}
          >
            {itemExtBadge(details.item)}
          </span>
        ) : null}
        {minimizeBtn}
        {maximizeBtn}
        {closeBtn}
      </div>
    </div>
  );

  let body: React.ReactNode;
  if (loading && !details) {
    body = (
      <div className="flex-1 min-h-[180px] flex items-center justify-center gap-gutter-sm font-body text-body-md text-on-surface-variant">
        <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
        {lang === 'ar' ? 'جارٍ تحميل المعاينة…' : 'Loading preview…'}
      </div>
    );
  } else if (error) {
    body = (
      <div className="flex-1 min-h-[160px] flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg text-center">
        <Icon name="error" className="text-4xl text-error" />
        <span className="font-body text-body-md text-on-surface">{error}</span>
        <span className="font-mono text-mono-sm text-on-surface-variant break-all" dir="auto">
          {item?.name ?? ''}
        </span>
      </div>
    );
  } else if (!details) {
    body = (
      <div className="flex-1 min-h-[160px] flex items-center justify-center font-body text-body-md text-on-surface-variant">
        {lang === 'ar' ? 'حدّد ملفًا لمعاينته.' : 'Select a file to preview.'}
      </div>
    );
  } else {
    const it = details.item;
    const isFolder = it.isDir || it.kind === 'folder';
    const inRecycle = it.kind === 'recycle_item' || !details.insideProject;
    const treeNames = details.linkedTrees.map((t) => t.treeName).filter(Boolean).join(' · ');
    const total = details.relatedCounts.total;
    const relCount = details.relatedCounts;

    body = (
      <div
        className={`flex-1 min-h-0 overflow-y-auto flex flex-col ${
          mode === 'floating' ? 'p-gutter-lg gap-gutter-lg' : 'p-gutter-md gap-gutter-md'
        }`}
      >
        {/* Header */}
        <div className="flex items-start justify-between gap-gutter-sm">
          <div className="flex flex-col gap-gutter-xs min-w-0">
            <span className="font-label text-label-sm text-secondary">
              {lang === 'ar' ? 'معاينة سريعة (Space / Esc للإغلاق)' : 'Quick preview (Space / Esc to close)'}
            </span>
            <h2 className="font-mono text-mono-md text-on-surface truncate" dir="auto" title={it.path}>
              {it.name}
            </h2>
            <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr" title={it.path}>
              {it.kind === 'recycle_item' ? it.originalPath ?? it.path : it.rel || it.folderPath || '/'}
            </span>
          </div>
        </div>

        {inRecycle ? (
          <div className="rounded bg-warning/10 border border-warning/50 px-gutter-md py-gutter-sm flex flex-wrap items-center justify-between gap-gutter-sm">
            <div className="flex flex-col min-w-0">
              <span className="font-label text-label-md text-warning">
                {lang === 'ar' ? 'هذا العنصر في سلة المحذوفات' : 'This item is in the Recycle Bin'}
              </span>
              {it.originalPath ? (
                <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr" title={it.originalPath}>
                  {it.originalPath}
                </span>
              ) : null}
            </div>
            {actions.onRestore ? (
              <button
                type="button"
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors"
                onClick={() => actions.onRestore?.(it)}
              >
                <Icon name="restore" className="text-label-lg text-secondary" />
                {lang === 'ar' ? 'استعادة' : 'Restore'}
              </button>
            ) : null}
          </div>
        ) : null}

        {!details.exists ? (
          <div className="rounded bg-error/10 border border-error/50 px-gutter-md py-gutter-sm font-body text-body-md text-error">
            {lang === 'ar'
              ? 'العنصر غير موجود على القرص حاليًا (قد يكون تغيّر خارجيًا).'
              : 'The item is missing on disk (it may have changed externally).'}
          </div>
        ) : null}

        {/* Preview frame */}
        <div className="rounded-md overflow-hidden border border-outline bg-surface relative shrink-0">
          {details.exists ? (
            <PreviewContent
              details={details}
              lang={lang}
              compact={mode === 'docked'}
              onArchiveOpen={onArchiveOpen}
            />
          ) : (
            <div className="h-36 flex items-center justify-center bg-surface">
              <Icon name="hide_image" className="text-[52px] text-on-surface-variant/60" />
            </div>
          )}
          <div className="px-gutter-md py-gutter-xs bg-surface-container-low border-t border-outline flex items-center justify-between gap-gutter-sm">
            <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr">
              {isFolder
                ? `${details.folderChildren} items`
                : `${itemExtBadge(it)} · ${itemDisplaySize(it)}`}
              {details.openCount > 0 ? ` · opened ${details.openCount}×` : ''}
            </span>
            <span className="font-mono text-mono-sm text-secondary shrink-0" dir="ltr">
              SPACE TO CLOSE
            </span>
          </div>
        </div>

        {/* Properties grid (4 columns) */}
        <div className="rounded bg-surface-container-low border border-outline p-gutter-md flex flex-col gap-gutter-sm shrink-0">
          <span className="font-label text-label-md text-on-surface">
            {lang === 'ar' ? 'خصائص الملف' : 'File Properties'}
          </span>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-gutter-sm">
            <div className="flex flex-col gap-gutter-xs min-w-0">
              <span className="font-label text-label-sm text-on-surface-variant">
                {lang === 'ar' ? 'الحجم' : 'Size'}
              </span>
              <span className="font-mono text-mono-sm text-on-surface tnum" dir="ltr">
                {itemDisplaySize(it)}
              </span>
            </div>
            <div className="flex flex-col gap-gutter-xs min-w-0">
              <span className="font-label text-label-sm text-on-surface-variant">
                {lang === 'ar' ? 'الصيغة' : 'Type'}
              </span>
              <span className="font-mono text-mono-sm text-on-surface truncate" dir="auto" title={itemTypeLabel(it, lang)}>
                {isFolder ? (lang === 'ar' ? 'مجلد' : 'Folder') : (it.ext || 'file').toUpperCase()}
              </span>
            </div>
            <div className="flex flex-col gap-gutter-xs min-w-0">
              <span className="font-label text-label-sm text-on-surface-variant">
                {lang === 'ar' ? 'آخر تعديل' : 'Modified'}
              </span>
              <span className="font-mono text-mono-sm text-on-surface tnum truncate" dir="ltr">
                {it.kind === 'recycle_item' ? formatDateTime(it.deletedAt) : formatUnix(it.mtime)}
              </span>
            </div>
            <div className="flex flex-col gap-gutter-xs min-w-0">
              <span className="font-label text-label-sm text-on-surface-variant">
                {lang === 'ar' ? 'آخر فتح' : 'Last Opened'}
              </span>
              <span className="font-mono text-mono-sm text-secondary tnum truncate" dir="ltr">
                {details.lastOpened ? formatDateTime(details.lastOpened) : '—'}
              </span>
            </div>
          </div>
          {it.tags.length > 0 || it.specialties.length > 0 ? (
            <TagChips tags={it.tags} specialties={it.specialties} className="pt-1" />
          ) : null}
          {it.favorite || it.isLinked ? (
            <div className="flex items-center gap-gutter-sm">
              <ItemBadges item={it} maxDots={0} />
              {it.favorite ? (
                <span className="font-label text-label-sm text-warning">{lang === 'ar' ? 'مفضّل' : 'Favorite'}</span>
              ) : null}
              {it.isLinked ? (
                <span className="font-label text-label-sm text-secondary">
                  {lang === 'ar' ? 'مرتبط بشجرة ملفات' : 'Linked in a relation tree'}
                </span>
              ) : null}
            </div>
          ) : null}
        </div>

        {/* Related Files Jump Box */}
        {total > 0 || details.relatedFiles.length > 0 || details.linkedTrees.length > 0 ? (
          <div className="rounded border border-secondary bg-surface-container-low p-gutter-md flex flex-col gap-gutter-sm shrink-0">
            <div className="flex flex-wrap items-start justify-between gap-gutter-sm">
              <div className="flex flex-col gap-0.5 min-w-0">
                <span className="font-label text-label-md text-on-surface">
                  {total > 0
                    ? lang === 'ar'
                      ? `مرتبط بـ ${total} ملفات${treeNames ? ` في ${treeNames}` : ''}`
                      : `Linked to ${total} file(s)${treeNames ? ` in ${treeNames}` : ''}`
                    : lang === 'ar'
                      ? `شجرة الملفات المرتبطة${treeNames ? `: ${treeNames}` : ''}`
                      : `Related files tree${treeNames ? `: ${treeNames}` : ''}`}
                </span>
                <span className="font-mono text-mono-sm text-secondary" dir="ltr">
                  {relCount.incoming} Incoming · {relCount.outgoing} Outgoing
                </span>
              </div>
              {details.linkedTrees.length > 0 ? (
                <div className="flex flex-wrap items-center gap-1">
                  {details.linkedTrees.map((t) => (
                    <span
                      key={t.treeId}
                      className="inline-flex items-center gap-1 rounded-full border border-secondary/60 bg-secondary-container/40 px-2 py-0.5 font-label text-label-sm text-secondary"
                      title={t.treeId}
                    >
                      <Icon name="account_tree" className="text-[14px]" />
                      <span className="max-w-[9rem] truncate">{t.treeName || t.treeId}</span>
                    </span>
                  ))}
                </div>
              ) : null}
            </div>

            {details.relatedFiles.length > 0 ? (
              <div className="flex flex-col gap-1 max-h-40 overflow-y-auto">
                {details.relatedFiles.map((rf) => (
                  <button
                    key={`${rf.treeId}:${rf.direction}:${rf.path}`}
                    type="button"
                    className="w-full flex items-center justify-between gap-gutter-sm px-gutter-sm py-1 rounded-sm bg-surface border border-outline hover:border-secondary hover:bg-surface-container-high text-start transition-colors"
                    title={rf.path}
                    onClick={() => actions.onJumpRelated(rf)}
                  >
                    <span className="flex items-center gap-gutter-xs min-w-0">
                      <Icon
                        name={rf.direction === 'incoming' ? 'south_west' : 'north_east'}
                        className={`text-label-lg shrink-0 ${
                          rf.direction === 'incoming' ? 'text-primary' : 'text-secondary'
                        }`}
                      />
                      <span className="font-mono text-mono-sm text-on-surface truncate" dir="auto">
                        {rf.name}
                      </span>
                    </span>
                    <span className="flex items-center gap-gutter-xs shrink-0">
                      <span className="font-mono text-mono-sm text-on-surface-variant hidden sm:inline" dir="auto">
                        {localizeRelationType(rf.relationType, lang)}
                      </span>
                      <Icon name="subdirectory_arrow_left" className="text-label-lg text-secondary rtl:rotate-180" />
                    </span>
                  </button>
                ))}
              </div>
            ) : null}

            <button
              type="button"
              className="self-start inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded bg-surface-container border border-secondary text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors"
              onClick={() => actions.onOpenRelations(it)}
            >
              <Icon name="account_tree" className="text-label-lg text-secondary" />
              {lang === 'ar' ? 'فتح شجرة الملفات المرتبطة' : 'Open Related Files Tree'}
            </button>
          </div>
        ) : null}

        {/* Primary & secondary actions */}
        <div className="flex flex-wrap items-center gap-gutter-sm shrink-0">
          {details.isCad ? (
            <button
              type="button"
              className="flex-1 min-w-[180px] inline-flex items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-sm rounded bg-secondary text-on-secondary hover:bg-secondary-container hover:text-on-secondary-container font-label text-label-lg transition-colors duration-state-change"
              onClick={() => actions.onDwg(it)}
            >
              <Icon name="architecture" className="text-title-md" />
              <span>{lang === 'ar' ? 'فتح في عارض CAD التفاعلي' : 'Open in Interactive CAD Viewer'}</span>
            </button>
          ) : null}

          {details.exists ? (
            <button
              type="button"
              className="flex-1 min-w-[150px] inline-flex items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-lg transition-colors duration-state-change"
              onClick={() => actions.onOpenExternal(it)}
            >
              <Icon name="open_in_new" className="text-title-md" />
              <span>
                {isFolder
                  ? lang === 'ar'
                    ? 'فتح المجلد'
                    : 'Open Folder'
                  : lang === 'ar'
                    ? 'فتح في التطبيق الافتراضي'
                    : 'Open in Default App'}
              </span>
            </button>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-gutter-xs shrink-0">
          <button
            type="button"
            className="inline-flex items-center justify-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change"
            onClick={() => actions.onCopyPath(it)}
          >
            <Icon name="content_copy" className="text-label-lg text-secondary" />
            <span>{lang === 'ar' ? 'نسخ المسار' : 'Copy Path'}</span>
          </button>

          {details.printable && it.kind !== 'recycle_item' && !isFolder ? (
            <button
              type="button"
              disabled={printing}
              className="inline-flex items-center justify-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change disabled:opacity-50"
              onClick={() => actions.onQuickPrint(it)}
            >
              <Icon name="print" className="text-label-lg text-on-surface-variant" />
              <span>{lang === 'ar' ? 'طباعة سريعة' : 'Quick Print'}</span>
            </button>
          ) : null}

          {it.kind !== 'recycle_item' ? (
            <button
              type="button"
              className="inline-flex items-center justify-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change"
              onClick={() => actions.onReveal(it)}
            >
              <Icon name="folder_open" className="text-label-lg text-on-surface-variant" />
              <span>{lang === 'ar' ? 'إظهار في المستكشف' : 'Reveal in File Manager'}</span>
            </button>
          ) : null}

          {actions.onToggleFavorite ? (
            <button
              type="button"
              className="inline-flex items-center justify-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change"
              onClick={() => actions.onToggleFavorite?.(it)}
            >
              <Icon
                name="star"
                filled={it.favorite}
                className={`text-label-lg ${it.favorite ? 'text-warning' : 'text-on-surface-variant'}`}
              />
              <span>
                {it.favorite
                  ? lang === 'ar'
                    ? 'إزالة من المفضلة'
                    : 'Unfavorite'
                  : lang === 'ar'
                    ? 'إضافة للمفضلة'
                    : 'Favorite'}
              </span>
            </button>
          ) : null}

          <button
            type="button"
            className="inline-flex items-center justify-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change"
            onClick={() => actions.onOpenHistory(it)}
          >
            <Icon name="history" className="text-label-lg text-on-surface-variant" />
            <span>{lang === 'ar' ? 'سجل التعديلات' : 'Activity History'}</span>
          </button>
        </div>

        {/* Inline recent activity */}
        {details.activityHistory.length > 0 ? (
          <div className="rounded bg-surface-container-low border border-outline p-gutter-md flex flex-col gap-gutter-xs shrink-0">
            <div className="flex items-center justify-between gap-gutter-sm">
              <span className="font-label text-label-md text-on-surface">
                {lang === 'ar' ? 'آخر النشاطات' : 'Recent Activity'}
              </span>
              <button
                type="button"
                className="font-label text-label-sm text-secondary hover:underline"
                onClick={() => actions.onOpenHistory(it)}
              >
                {lang === 'ar' ? 'عرض الكل' : 'View all'}
              </button>
            </div>
            {details.activityHistory.slice(0, 3).map((a) => (
              <div key={a.id} className="flex items-start justify-between gap-gutter-sm">
                <span className="font-label text-label-sm text-on-surface truncate min-w-0" dir="auto">
                  {a.action}
                  {a.details ? ` — ${a.details}` : ''}
                </span>
                <span className="font-mono text-mono-sm text-on-surface-variant shrink-0" dir="ltr">
                  {formatDateTime(a.occurredAt)}
                </span>
              </div>
            ))}
          </div>
        ) : null}
      </div>
    );
  }

  return (
    <>
      {titlebar}
      {body}
    </>
  );
}

export function PreviewPanel(props: PreviewPanelProps) {
  const { mode, lang, details, item, actions, windowState, onWindowStateChange } = props;
  const [internalState, setInternalState] = useState<FloatingPreviewState>('normal');
  const floatingState = windowState ?? internalState;
  const setFloatingState = (next: FloatingPreviewState) => {
    if (onWindowStateChange) onWindowStateChange(next);
    else setInternalState(next);
  };

  if (mode === 'floating') {
    const isMinimized = floatingState === 'minimized';
    const isMaximized = floatingState === 'maximized';
    const activeItem = details?.item ?? item;

    return (
      <>
        {/* Keep dialog & PreviewContent mounted when minimized so video playback / PDF page stays alive.
            Starts below the main app Titlebar (`top-[58px]`) so Minimize/Maximize/Close buttons remain clickable. */}
        <div
          role="dialog"
          aria-modal={!isMinimized}
          aria-hidden={isMinimized}
          className={
            isMinimized
              ? 'hidden pointer-events-none'
              : `fixed inset-x-0 bottom-0 top-[58px] z-[60] bg-surface/75 backdrop-blur-sm flex items-center justify-center ${
                  isMaximized ? 'p-3' : 'p-gutter-lg'
                }`
          }
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) actions.onClose();
          }}
        >
          <div
            className={
              isMaximized
                ? 'w-full h-full max-w-none max-h-none rounded-md bg-surface-container border border-secondary shadow-2xl overflow-hidden flex flex-col animate-surface-enter'
                : 'w-full max-w-2xl max-h-[88vh] rounded-md bg-surface-container border border-secondary shadow-2xl overflow-hidden flex flex-col animate-surface-enter'
            }
          >
            <PreviewBody
              {...props}
              floatingState={floatingState}
              onSetFloatingState={setFloatingState}
            />
          </div>
        </div>

        {/* Floating minimized dock pill at the bottom corner */}
        {isMinimized ? (
          <div
            data-preview-minimized="true"
            className="fixed bottom-4 end-4 z-[65] max-w-sm rounded-full bg-surface-container border border-secondary shadow-2xl ps-3 pe-1.5 py-1.5 flex items-center gap-gutter-xs animate-surface-enter"
          >
            <button
              type="button"
              className="flex items-center gap-gutter-xs min-w-0 text-start hover:text-secondary transition-colors"
              title={lang === 'ar' ? 'استعادة المعاينة' : 'Restore preview'}
              onClick={() => setFloatingState('normal')}
            >
              <span className="w-2 h-2 rounded-full bg-secondary shrink-0" aria-hidden="true" />
              {activeItem ? (
                <Icon
                  name={itemIcon(activeItem)}
                  className={`text-label-lg shrink-0 ${itemIconClass(activeItem)}`}
                />
              ) : null}
              <span className="font-mono text-mono-sm text-on-surface truncate max-w-[13rem]" dir="auto">
                {activeItem?.name ?? (lang === 'ar' ? 'معاينة' : 'Preview')}
              </span>
            </button>
            <button
              type="button"
              title={lang === 'ar' ? 'استعادة المعاينة' : 'Restore preview'}
              aria-label={lang === 'ar' ? 'استعادة المعاينة' : 'Restore preview'}
              className="inline-flex items-center justify-center w-6 h-6 rounded-full bg-surface-container-low border border-outline text-on-surface-variant hover:text-secondary hover:border-secondary transition-colors shrink-0 cursor-pointer"
              onMouseDown={(e) => e.stopPropagation()}
              onClick={(e) => {
                e.stopPropagation();
                setFloatingState('normal');
              }}
            >
              <Icon name="open_in_new" className="text-[14px]" />
            </button>
            <button
              type="button"
              title={lang === 'ar' ? 'تكبير المعاينة' : 'Maximize preview'}
              aria-label={lang === 'ar' ? 'تكبير المعاينة' : 'Maximize preview'}
              className="inline-flex items-center justify-center w-6 h-6 rounded-full bg-surface-container-low border border-outline text-on-surface-variant hover:text-secondary hover:border-secondary transition-colors shrink-0 cursor-pointer"
              onMouseDown={(e) => e.stopPropagation()}
              onClick={(e) => {
                e.stopPropagation();
                setFloatingState('maximized');
              }}
            >
              <Icon name="open_in_full" className="text-[14px]" />
            </button>
            <button
              type="button"
              title={lang === 'ar' ? 'إغلاق المعاينة' : 'Close preview'}
              aria-label={lang === 'ar' ? 'إغلاق المعاينة' : 'Close preview'}
              className="inline-flex items-center justify-center w-6 h-6 rounded-full bg-surface-container-low border border-outline text-on-surface-variant hover:text-error hover:border-error transition-colors shrink-0 cursor-pointer"
              onMouseDown={(e) => e.stopPropagation()}
              onClick={(e) => {
                e.stopPropagation();
                actions.onClose();
              }}
            >
              <Icon name="close" className="text-[14px]" />
            </button>
          </div>
        ) : null}
      </>
    );
  }
  return (
    <aside className="w-[340px] xl:w-[400px] shrink-0 min-h-0 border-s border-outline bg-surface-container flex flex-col overflow-hidden">
      <PreviewBody
        {...props}
        floatingState="normal"
        onSetFloatingState={() => undefined}
      />
    </aside>
  );
}
