// Mode 1 — Strata sliding Miller columns.
// Renders the visible window of navigated columns (last N, focused column always
// visible) with virtualized rows via @tanstack/react-virtual. Layout math comes
// from `model.ts` (mirrors crates/rasd-core/src/miller_layout.rs) so the active
// column never jitters when selection moves vertically.

import { useEffect, useRef } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { Icon } from '../../components/Icon';
import type { ExplorerItem, Lang } from '../../lib/types';
import { ItemBadges } from './ItemBits';
import { itemDisplaySize, itemIcon, itemIconClass, itemKey } from './model';

const ROW_HEIGHT = 38;

export interface MillerColumnSpec {
  key: string;
  rel: string;
  title: string;
  items: ExplorerItem[];
  loading: boolean;
  isLast: boolean;
  activeChildRel: string | null;
  emptyLabel: string;
}

export interface MillerColumnsProps {
  lang: Lang;
  columns: MillerColumnSpec[];
  colWidth: number;
  selectedKey: string | null;
  checkedKeys: ReadonlySet<string>;
  onItemClick: (colIndex: number, item: ExplorerItem, event: React.MouseEvent) => void;
  onItemDoubleClick: (colIndex: number, item: ExplorerItem) => void;
  onItemContextMenu: (event: React.MouseEvent, item: ExplorerItem) => void;
  onColumnContextMenu: (event: React.MouseEvent, col: MillerColumnSpec) => void;
  onColumnEmptyClick?: (colIndex: number, col: MillerColumnSpec) => void;
}

interface ColumnProps {
  colIndex: number;
  spec: MillerColumnSpec;
  width: number;
  lang: Lang;
  selectedKey: string | null;
  checkedKeys: ReadonlySet<string>;
  onItemClick: MillerColumnsProps['onItemClick'];
  onItemDoubleClick: MillerColumnsProps['onItemDoubleClick'];
  onItemContextMenu: MillerColumnsProps['onItemContextMenu'];
  onColumnContextMenu: MillerColumnsProps['onColumnContextMenu'];
  onColumnEmptyClick?: MillerColumnsProps['onColumnEmptyClick'];
  columnRef?: React.RefObject<HTMLDivElement | null>;
}

function MillerColumn({
  colIndex,
  spec,
  width,
  lang,
  selectedKey,
  checkedKeys,
  onItemClick,
  onItemDoubleClick,
  onItemContextMenu,
  onColumnContextMenu,
  onColumnEmptyClick,
  columnRef,
}: ColumnProps) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const virtualizer = useVirtualizer({
    count: spec.items.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 10,
  });

  const selectedIndex = selectedKey
    ? spec.items.findIndex((it) => itemKey(it) === selectedKey)
    : -1;

  useEffect(() => {
    if (selectedIndex < 0) return;
    virtualizer.scrollToIndex(selectedIndex, { align: 'auto' });
  }, [selectedIndex, spec.items, virtualizer]);

  const virtualRows = virtualizer.getVirtualItems();

  const handleEmptyAreaClick = (e: React.MouseEvent) => {
    if ((e.target as HTMLElement | null)?.closest('[data-explorer-row]')) return;
    onColumnEmptyClick?.(colIndex, spec);
  };

  const handleEmptyAreaContextMenu = (e: React.MouseEvent) => {
    if ((e.target as HTMLElement | null)?.closest('[data-explorer-row]')) return;
    onColumnContextMenu(e, spec);
  };

  return (
    <div
      ref={columnRef}
      className="flex flex-col min-h-0 min-w-0 border-e border-outline last:border-e-0 bg-surface"
      style={{ width, flex: '0 0 auto' }}
      data-miller-col={colIndex}
    >
      <div
        className="px-gutter-md py-gutter-sm border-b border-outline bg-surface-container-low flex items-center justify-between gap-gutter-xs shrink-0"
        onContextMenu={(e) => onColumnContextMenu(e, spec)}
      >
        <span
          className={`font-mono text-mono-sm truncate ${
            spec.isLast ? 'text-secondary' : 'text-on-surface-variant'
          }`}
          dir="auto"
          title={spec.title}
        >
          {spec.title}/
        </span>
        <span className="flex items-center gap-gutter-xs shrink-0">
          {spec.loading ? (
            <span className="w-3 h-3 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
          ) : null}
          <span className="font-mono text-mono-sm text-on-surface-variant tnum" dir="ltr">
            {spec.items.length}
          </span>
        </span>
      </div>

      <div
        ref={scrollRef}
        className="flex-1 min-h-0 overflow-y-auto overflow-x-hidden flex flex-col"
        onClick={handleEmptyAreaClick}
        onContextMenu={handleEmptyAreaContextMenu}
      >
        {spec.items.length === 0 ? (
          <div className="flex-1 min-h-[140px] flex flex-col">
            <div className="p-gutter-md font-body text-body-md text-on-surface-variant text-center">
              {spec.loading ? (
                <span className="inline-flex items-center gap-gutter-sm">
                  <span className="w-3 h-3 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
                  {lang === 'ar' ? 'جارٍ التحميل…' : 'Loading…'}
                </span>
              ) : (
                spec.emptyLabel
              )}
            </div>
            <div className="flex-1 min-h-[120px] w-full" data-miller-empty-space={colIndex} />
          </div>
        ) : (
          <>
            <div className="shrink-0" style={{ height: virtualizer.getTotalSize(), position: 'relative', width: '100%' }}>
              {virtualRows.map((vr) => {
                const item = spec.items[vr.index];
                const key = itemKey(item);
                const isFolder = item.isDir || item.kind === 'folder';
                const isActiveFolder = isFolder && spec.activeChildRel !== null && item.rel === spec.activeChildRel;
                const isSelected = key === selectedKey;
                const isChecked = checkedKeys.has(key);

                const stateClass = isActiveFolder
                  ? 'bg-primary-container text-on-primary-container border border-outline-variant'
                  : isSelected
                    ? 'bg-surface-container-high text-on-surface border border-transparent'
                    : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface border border-transparent';

                return (
                  <div
                    key={key}
                    style={{
                      position: 'absolute',
                      top: 0,
                      left: 0,
                      width: '100%',
                      height: ROW_HEIGHT,
                      transform: `translateY(${vr.start}px)`,
                    }}
                    className="px-gutter-sm py-[3px]"
                  >
                    <button
                      type="button"
                      data-explorer-row={key}
                      data-selected={isSelected ? 'true' : 'false'}
                      data-active-folder={isActiveFolder ? 'true' : 'false'}
                      aria-selected={isSelected || isActiveFolder}
                      title={item.rel || item.name}
                      className={`w-full h-full flex items-center justify-between gap-gutter-xs px-gutter-sm rounded-sm text-start transition-colors duration-state-change focus:outline-none focus-visible:ring-1 focus-visible:ring-secondary ${stateClass} ${
                        isChecked ? 'ring-1 ring-primary/70' : ''
                      }`}
                      onClick={(e) => onItemClick(colIndex, item, e)}
                      onDoubleClick={() => onItemDoubleClick(colIndex, item)}
                      onContextMenu={(e) => onItemContextMenu(e, item)}
                    >
                      <span className="flex items-center gap-gutter-xs min-w-0">
                        <Icon
                          name={itemIcon(item)}
                          filled={isActiveFolder}
                          className={`text-title-md shrink-0 ${
                            isActiveFolder ? 'text-primary' : itemIconClass(item)
                          }`}
                        />
                        <span className="flex flex-col min-w-0">
                          <span
                            className="font-mono text-mono-sm truncate"
                            dir="auto"
                          >
                            {item.name}
                          </span>
                          {!isFolder && (item.tags.length > 0 || item.specialties.length > 0 || item.isLinked || item.favorite) ? (
                            <span className="flex sm:hidden items-center gap-1 min-w-0">
                              <ItemBadges item={item} maxDots={3} />
                            </span>
                          ) : null}
                        </span>
                      </span>
                      <span className="flex items-center gap-gutter-xs shrink-0">
                        {isFolder ? (
                          <>
                            {item.specialties.length > 0 || item.tags.length > 0 ? (
                              <ItemBadges item={item} showLinked={false} maxDots={3} />
                            ) : null}
                            <Icon
                              name="chevron_right"
                              className="text-label-lg rtl:rotate-180 text-on-surface-variant"
                            />
                          </>
                        ) : (
                          <>
                            <ItemBadges item={item} maxDots={2} className="hidden sm:inline-flex" />
                            <span
                              className={`font-mono text-mono-sm tnum ${
                                isSelected ? 'text-on-surface' : 'text-on-surface-variant'
                              }`}
                              dir="ltr"
                            >
                              {itemDisplaySize(item)}
                            </span>
                          </>
                        )}
                      </span>
                    </button>
                  </div>
                );
              })}
            </div>
            {/* Always-available empty bottom zone for right-click (e.g. New Folder) or clicking to navigate back */}
            <div
              className="flex-1 min-h-[140px] w-full shrink-0"
              data-miller-empty-space={colIndex}
            />
          </>
        )}
      </div>
    </div>
  );
}

export function MillerColumns({
  lang,
  columns,
  colWidth,
  selectedKey,
  checkedKeys,
  onItemClick,
  onItemDoubleClick,
  onItemContextMenu,
  onColumnContextMenu,
  onColumnEmptyClick,
}: MillerColumnsProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const lastColRef = useRef<HTMLDivElement | null>(null);
  const prevColsRef = useRef<{ len: number; lastKey: string }>({ len: 0, lastKey: '' });
  const lastKey = columns[columns.length - 1]?.key ?? '';

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const prev = prevColsRef.current;
    if (columns.length === prev.len && lastKey === prev.lastKey) {
      return;
    }
    const isInitial = prev.len === 0;
    prevColsRef.current = { len: columns.length, lastKey };
    const maxScroll = el.scrollWidth - el.clientWidth;
    if (maxScroll <= 0) return;
    const isRtl = typeof window !== 'undefined' && window.getComputedStyle(el).direction === 'rtl';
    el.scrollTo({
      left: isRtl ? -maxScroll : maxScroll,
      behavior: isInitial ? 'auto' : 'smooth',
    });
  }, [columns.length, lastKey]);

  return (
    <div
      ref={containerRef}
      className="flex-1 min-h-0 min-w-0 flex items-stretch overflow-x-auto overflow-y-hidden bg-surface"
      data-miller-columns
    >
      {columns.map((spec, idx) => (
        <MillerColumn
          key={spec.key}
          colIndex={idx}
          spec={spec}
          width={colWidth}
          lang={lang}
          selectedKey={selectedKey}
          checkedKeys={checkedKeys}
          onItemClick={onItemClick}
          onItemDoubleClick={onItemDoubleClick}
          onItemContextMenu={onItemContextMenu}
          onColumnContextMenu={onColumnContextMenu}
          onColumnEmptyClick={onColumnEmptyClick}
          columnRef={idx === columns.length - 1 ? lastColRef : undefined}
        />
      ))}
    </div>
  );
}
