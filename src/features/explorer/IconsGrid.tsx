// Mode 2 — Tiled grid cards with real image thumbnails (`rasd-thumb://`) and
// file-type icons for everything else.

import { useState } from 'react';
import { Icon } from '../../components/Icon';
import { projectFileUrl } from '../../lib/thumb';
import type { ExplorerItem, Lang } from '../../lib/types';
import { ItemBadges } from './ItemBits';
import {
  formatDateTime,
  isImageExt,
  itemDisplaySize,
  itemIcon,
  itemIconClass,
  itemKey,
  itemTypeLabel,
} from './model';

export interface IconsGridProps {
  lang: Lang;
  items: ExplorerItem[];
  loading: boolean;
  selectedKey: string | null;
  checked: Record<string, ExplorerItem>;
  onSelect: (item: ExplorerItem) => void;
  onActivate: (item: ExplorerItem) => void;
  onContextMenu: (event: React.MouseEvent, item: ExplorerItem) => void;
  onToggleCheck: (item: ExplorerItem) => void;
  onEmptyContextMenu: (event: React.MouseEvent) => void;
  emptyLabel: string;
}

function GridCard({
  item,
  lang,
  selected,
  isChecked,
  onSelect,
  onActivate,
  onContextMenu,
  onToggleCheck,
}: {
  item: ExplorerItem;
  lang: Lang;
  selected: boolean;
  isChecked: boolean;
  onSelect: (item: ExplorerItem) => void;
  onActivate: (item: ExplorerItem) => void;
  onContextMenu: (event: React.MouseEvent, item: ExplorerItem) => void;
  onToggleCheck: (item: ExplorerItem) => void;
}) {
  const [thumbFailed, setThumbFailed] = useState(false);
  const isFolder = item.isDir || item.kind === 'folder';
  const canThumb = !isFolder && item.kind !== 'activity' && item.kind !== 'recycle_item' && isImageExt(item.ext);
  const thumbUrl = canThumb ? projectFileUrl(item.path) : null;
  const meta = isFolder
    ? lang === 'ar'
      ? `${item.childrenCount} عنصر`
      : `${item.childrenCount} items`
    : item.kind === 'activity'
      ? formatDateTime(item.occurredAt ?? item.lastOpen)
      : itemDisplaySize(item);

  return (
    <div
      role="button"
      tabIndex={-1}
      data-explorer-row={itemKey(item)}
      data-selected={selected ? 'true' : 'false'}
      aria-selected={selected}
      title={`${item.name}\n${itemTypeLabel(item, lang)}`}
      className={`group rounded-md border p-2 flex flex-col gap-1.5 cursor-pointer transition-colors duration-state-change focus:outline-none ${
        selected
          ? 'bg-surface-container-high border-secondary'
          : 'bg-surface-container-low border-outline hover:bg-surface-container hover:border-outline-variant'
      } ${isChecked ? 'ring-1 ring-primary/80' : ''}`}
      onClick={() => onSelect(item)}
      onDoubleClick={() => onActivate(item)}
      onContextMenu={(e) => onContextMenu(e, item)}
    >
      <div className="relative h-24 rounded-sm bg-surface border border-outline overflow-hidden flex items-center justify-center">
        {thumbUrl && !thumbFailed ? (
          <img
            src={thumbUrl}
            alt={item.name}
            loading="lazy"
            className="w-full h-full object-cover"
            onError={() => setThumbFailed(true)}
          />
        ) : (
          <Icon
            name={itemIcon(item)}
            className={`text-[44px] ${itemIconClass(item)}`}
            filled={isFolder}
          />
        )}
        {item.favorite ? (
          <span className="absolute top-1 start-1 inline-flex items-center justify-center w-5 h-5 rounded-sm bg-surface/80">
            <Icon name="star" filled className="text-label-lg text-warning" />
          </span>
        ) : null}
        {item.isLinked ? (
          <span className="absolute bottom-1 start-1 inline-flex items-center justify-center h-5 px-1 rounded-sm bg-secondary-container text-on-secondary-container">
            <Icon name="link" className="text-[13px]" />
          </span>
        ) : null}
        <button
          type="button"
          aria-label={isChecked ? 'Uncheck' : 'Check'}
          aria-pressed={isChecked}
          className={`absolute top-1 end-1 inline-flex items-center justify-center w-5 h-5 rounded-sm border transition-colors ${
            isChecked
              ? 'bg-primary border-primary text-on-primary'
              : 'bg-surface/85 border-outline text-transparent opacity-0 group-hover:opacity-100 hover:text-on-surface-variant'
          }`}
          onClick={(e) => {
            e.stopPropagation();
            onToggleCheck(item);
          }}
          onDoubleClick={(e) => e.stopPropagation()}
        >
          <Icon name="check" className="text-[14px]" />
        </button>
        {!isFolder && item.ext ? (
          <span
            className="absolute bottom-1 end-1 font-mono text-[10px] leading-4 px-1 rounded-sm bg-surface/85 text-on-surface-variant border border-outline"
            dir="ltr"
          >
            {item.ext.replace(/^\./, '').toUpperCase().slice(0, 5)}
          </span>
        ) : null}
      </div>

      <div className="flex flex-col gap-0.5 min-w-0">
        <span className="font-label text-label-md text-on-surface truncate" dir="auto" title={item.name}>
          {item.name}
        </span>
        <span className="flex items-center justify-between gap-1">
          <span className="font-mono text-mono-sm text-on-surface-variant tnum truncate" dir="ltr">
            {meta}
          </span>
          <ItemBadges item={item} showFavorite={false} showLinked={false} maxDots={3} />
        </span>
      </div>
    </div>
  );
}

export function IconsGrid({
  lang,
  items,
  loading,
  selectedKey,
  checked,
  onSelect,
  onActivate,
  onContextMenu,
  onToggleCheck,
  onEmptyContextMenu,
  emptyLabel,
}: IconsGridProps) {
  return (
    <div
      className="flex-1 min-h-0 overflow-y-auto bg-surface p-gutter-md"
      onContextMenu={(e) => {
        if (e.target === e.currentTarget) onEmptyContextMenu(e);
      }}
    >
      {loading && items.length === 0 ? (
        <div className="h-full flex items-center justify-center gap-gutter-sm font-body text-body-md text-on-surface-variant">
          <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
          {lang === 'ar' ? 'جارٍ تحميل العناصر…' : 'Loading items…'}
        </div>
      ) : items.length === 0 ? (
        <div className="h-full flex flex-col items-center justify-center gap-gutter-sm text-on-surface-variant">
          <Icon name="folder_off" className="text-4xl opacity-60" />
          <span className="font-body text-body-md">{emptyLabel}</span>
        </div>
      ) : (
        <div
          className="grid gap-gutter-sm"
          style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(156px, 1fr))' }}
        >
          {items.map((item) => {
            const key = itemKey(item);
            return (
              <GridCard
                key={key}
                item={item}
                lang={lang}
                selected={key === selectedKey}
                isChecked={Boolean(checked[key])}
                onSelect={onSelect}
                onActivate={onActivate}
                onContextMenu={onContextMenu}
                onToggleCheck={onToggleCheck}
              />
            );
          })}
        </div>
      )}
    </div>
  );
}
