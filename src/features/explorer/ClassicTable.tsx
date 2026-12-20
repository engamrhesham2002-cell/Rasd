// Mode 3 — Classic Explorer: collapsible `// WORKSPACE` sidebar, sortable
// virtualized table, checkbox multi-select and the bulk action bar hook.

import { useEffect, useRef, type ReactNode } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { Icon } from '../../components/Icon';
import type { ExplorerItem, Lang } from '../../lib/types';
import { ItemBadges } from './ItemBits';
import {
  formatDateTime,
  formatUnix,
  itemDisplaySize,
  itemIcon,
  itemIconClass,
  itemKey,
  itemTagList,
  itemTypeLabel,
} from './model';

const ROW_HEIGHT = 42;
const GRID_TEMPLATE =
  '34px minmax(220px, 2.2fr) 150px 92px 142px 142px minmax(130px, 1.1fr) minmax(160px, 1.5fr)';

export interface ClassicTableProps {
  lang: Lang;
  items: ExplorerItem[];
  loading: boolean;
  selectedKey: string | null;
  checked: Record<string, ExplorerItem>;
  sortCol: string;
  sortDesc: boolean;
  onSort: (col: string) => void;
  onSelect: (item: ExplorerItem) => void;
  onActivate: (item: ExplorerItem) => void;
  onToggleCheck: (item: ExplorerItem) => void;
  onToggleCheckAll: () => void;
  onContextMenu: (event: React.MouseEvent, item: ExplorerItem) => void;
  onEmptyContextMenu: (event: React.MouseEvent) => void;
  sidebarOpen: boolean;
  onToggleSidebar: () => void;
  sidebar: ReactNode;
  emptyLabel: string;
}

const COLUMNS: ReadonlyArray<{ id: string; ar: string; en: string; sortable: boolean }> = [
  { id: 'name', ar: 'الاسم', en: 'Name', sortable: true },
  { id: 'type', ar: 'النوع', en: 'Type', sortable: true },
  { id: 'size', ar: 'الحجم', en: 'Size', sortable: true },
  { id: 'mtime', ar: 'آخر تعديل', en: 'Modified', sortable: true },
  { id: 'lastOpen', ar: 'آخر فتح', en: 'Last Opened', sortable: true },
  { id: 'tags', ar: 'الوسوم', en: 'Tags', sortable: true },
  { id: 'rel', ar: 'المسار النسبي', en: 'Relative Path', sortable: true },
];

export function ClassicTable({
  lang,
  items,
  loading,
  selectedKey,
  checked,
  sortCol,
  sortDesc,
  onSort,
  onSelect,
  onActivate,
  onToggleCheck,
  onToggleCheckAll,
  onContextMenu,
  onEmptyContextMenu,
  sidebarOpen,
  onToggleSidebar,
  sidebar,
  emptyLabel,
}: ClassicTableProps) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const virtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 12,
  });

  const selectedIndex = selectedKey ? items.findIndex((it) => itemKey(it) === selectedKey) : -1;
  useEffect(() => {
    if (selectedIndex < 0) return;
    virtualizer.scrollToIndex(selectedIndex, { align: 'auto' });
  }, [selectedIndex, items, virtualizer]);

  const allChecked = items.length > 0 && items.every((it) => Boolean(checked[itemKey(it)]));
  const someChecked = !allChecked && items.some((it) => Boolean(checked[itemKey(it)]));
  const virtualRows = virtualizer.getVirtualItems();

  return (
    <div className="flex-1 min-h-0 min-w-0 flex items-stretch bg-surface">
      {/* Collapsible // WORKSPACE sidebar */}
      {sidebarOpen ? (
        <aside className="w-56 shrink-0 min-h-0 border-e border-outline bg-surface-container-low flex flex-col overflow-hidden">
          {sidebar}
        </aside>
      ) : null}

      <div className="flex-1 min-w-0 min-h-0 flex flex-col overflow-x-auto">
        <div className="min-w-[980px] flex-1 min-h-0 flex flex-col">
          {!sidebarOpen ? (
            <div className="flex items-center px-gutter-sm py-1 bg-surface-container border-b border-outline shrink-0">
              <button
                type="button"
                className="inline-flex items-center gap-gutter-xs px-gutter-xs py-0.5 rounded-sm font-mono text-mono-sm text-secondary hover:bg-surface-container-high transition-colors"
                title={lang === 'ar' ? 'إظهار الشريط الجانبي (Ctrl+B)' : 'Show workspace sidebar (Ctrl+B)'}
                onClick={onToggleSidebar}
              >
                <Icon name="view_sidebar" className="text-label-lg" />
                <span dir="ltr">// WORKSPACE</span>
              </button>
            </div>
          ) : null}
          {/* Column headers (sticky above the virtualized body) */}
          <div
            className="grid items-center gap-0 px-gutter-sm py-gutter-xs bg-surface-container-low border-b border-outline shrink-0"
            style={{ gridTemplateColumns: GRID_TEMPLATE }}
            role="row"
          >
            <div className="flex items-center justify-center">
              <button
                type="button"
                aria-label={pickAll(lang, allChecked)}
                aria-pressed={allChecked}
                className={`inline-flex items-center justify-center w-4 h-4 rounded-sm border transition-colors ${
                  allChecked || someChecked
                    ? 'bg-primary border-primary text-on-primary'
                    : 'bg-surface border-outline text-transparent hover:text-on-surface-variant'
                }`}
                onClick={onToggleCheckAll}
                disabled={items.length === 0}
              >
                <Icon name={allChecked ? 'check' : someChecked ? 'remove' : 'check'} className="text-[13px]" />
              </button>
            </div>

            {COLUMNS.map((col) => {
              const active = sortCol === col.id;
              return (
                <button
                  key={col.id}
                  type="button"
                  role="columnheader"
                  aria-sort={active ? (sortDesc ? 'descending' : 'ascending') : 'none'}
                  className={`flex items-center gap-1 min-w-0 px-gutter-xs py-1 rounded-sm font-label text-label-sm text-start transition-colors hover:bg-surface-container ${
                    active ? 'text-secondary' : 'text-on-surface-variant hover:text-on-surface'
                  }`}
                  onClick={() => onSort(col.id)}
                  title={lang === 'ar' ? `ترتيب حسب ${col.ar}` : `Sort by ${col.en}`}
                >
                  <span className="truncate">{lang === 'ar' ? col.ar : col.en}</span>
                  <Icon
                    name={active ? (sortDesc ? 'arrow_downward' : 'arrow_upward') : 'unfold_more'}
                    className={`text-[14px] shrink-0 ${active ? 'text-secondary' : 'opacity-50'}`}
                  />
                </button>
              );
            })}
          </div>

          {/* Virtualized body */}
          <div
            ref={scrollRef}
            className="flex-1 min-h-0 overflow-y-auto overflow-x-hidden"
            onContextMenu={(e) => {
              if (e.target === e.currentTarget) onEmptyContextMenu(e);
            }}
          >
            {items.length === 0 ? (
              <div className="h-full min-h-[200px] flex flex-col items-center justify-center gap-gutter-sm text-on-surface-variant">
                {loading ? (
                  <>
                    <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
                    <span className="font-body text-body-md">
                      {lang === 'ar' ? 'جارٍ تحميل العناصر…' : 'Loading items…'}
                    </span>
                  </>
                ) : (
                  <>
                    <Icon name="folder_off" className="text-4xl opacity-60" />
                    <span className="font-body text-body-md">{emptyLabel}</span>
                  </>
                )}
              </div>
            ) : (
              <div style={{ height: virtualizer.getTotalSize(), position: 'relative', width: '100%' }}>
                {virtualRows.map((vr) => {
                  const item = items[vr.index];
                  const key = itemKey(item);
                  const isSelected = key === selectedKey;
                  const isChecked = Boolean(checked[key]);
                  const isFolder = item.isDir || item.kind === 'folder';
                  const tags = itemTagList(item);
                  const modified =
                    item.kind === 'activity'
                      ? formatDateTime(item.occurredAt)
                      : item.kind === 'recycle_item'
                        ? formatDateTime(item.deletedAt)
                        : formatUnix(item.mtime);
                  const opened =
                    item.kind === 'activity'
                      ? '—'
                      : item.kind === 'recycle_item'
                        ? '—'
                        : item.lastOpen
                          ? formatDateTime(item.lastOpen)
                          : item.addedAt
                            ? formatDateTime(item.addedAt)
                            : '—';
                  const relText =
                    item.kind === 'activity'
                      ? item.details || item.path || '—'
                      : item.kind === 'recycle_item'
                        ? item.originalPath || item.folderPath || '—'
                        : item.rel || item.folderPath || '/';

                  return (
                    <div
                      key={key}
                      role="row"
                      data-explorer-row={key}
                      data-selected={isSelected ? 'true' : 'false'}
                      aria-selected={isSelected}
                      style={{
                        position: 'absolute',
                        top: 0,
                        left: 0,
                        width: '100%',
                        height: ROW_HEIGHT,
                        transform: `translateY(${vr.start}px)`,
                        gridTemplateColumns: GRID_TEMPLATE,
                      }}
                      className={`grid items-center gap-0 px-gutter-sm border-b border-outline/40 cursor-pointer transition-colors duration-state-change ${
                        isSelected
                          ? 'bg-surface-container-high text-on-surface'
                          : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface'
                      } ${isChecked ? 'bg-primary-container/25' : ''}`}
                      onClick={(e) => {
                        if (e.ctrlKey || e.metaKey) onToggleCheck(item);
                        else onSelect(item);
                      }}
                      onDoubleClick={() => onActivate(item)}
                      onContextMenu={(e) => onContextMenu(e, item)}
                    >
                      <div className="flex items-center justify-center">
                        <button
                          type="button"
                          aria-label={isChecked ? 'Uncheck item' : 'Check item'}
                          aria-pressed={isChecked}
                          className={`inline-flex items-center justify-center w-4 h-4 rounded-sm border transition-colors ${
                            isChecked
                              ? 'bg-primary border-primary text-on-primary'
                              : 'bg-surface border-outline text-transparent hover:text-on-surface-variant'
                          }`}
                          onClick={(e) => {
                            e.stopPropagation();
                            onToggleCheck(item);
                          }}
                          onDoubleClick={(e) => e.stopPropagation()}
                        >
                          <Icon name="check" className="text-[13px]" />
                        </button>
                      </div>

                      <div className="flex items-center gap-gutter-xs min-w-0 pe-gutter-sm">
                        <Icon
                          name={itemIcon(item)}
                          filled={isFolder}
                          className={`text-title-md shrink-0 ${itemIconClass(item)}`}
                        />
                        <span className="font-label text-label-md truncate min-w-0" dir="auto" title={item.name}>
                          {item.name}
                        </span>
                        <ItemBadges item={item} maxDots={2} />
                      </div>

                      <span className="font-body text-body-md truncate pe-gutter-sm" title={itemTypeLabel(item, lang)}>
                        {itemTypeLabel(item, lang)}
                      </span>

                      <span className="font-mono text-mono-sm tnum truncate pe-gutter-sm" dir="ltr">
                        {itemDisplaySize(item)}
                      </span>

                      <span className="font-mono text-mono-sm tnum truncate pe-gutter-sm" dir="ltr">
                        {modified}
                      </span>

                      <span className="font-mono text-mono-sm tnum truncate pe-gutter-sm" dir="ltr">
                        {opened}
                      </span>

                      <span className="flex items-center gap-1 min-w-0 pe-gutter-sm">
                        {tags.length > 0 ? (
                          <>
                            <ItemBadges item={{ ...item, favorite: false, isLinked: false }} maxDots={3} />
                            <span className="font-label text-label-sm truncate" dir="auto" title={tags.join(' · ')}>
                              {tags.join(' · ')}
                            </span>
                          </>
                        ) : (
                          <span className="text-on-surface-variant/50">—</span>
                        )}
                      </span>

                      <span
                        className="font-mono text-mono-sm text-on-surface-variant truncate pe-gutter-xs"
                        dir={item.kind === 'activity' ? 'auto' : 'ltr'}
                        title={relText}
                      >
                        {relText}
                      </span>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function pickAll(lang: Lang, allChecked: boolean): string {
  if (lang === 'ar') return allChecked ? 'إلغاء تحديد الكل' : 'تحديد الكل';
  return allChecked ? 'Uncheck all' : 'Check all';
}
