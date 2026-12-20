// Small shared visual bits for explorer rows/cards: tag dots, badge indicators.

import { Icon } from '../../components/Icon';
import type { ExplorerItem } from '../../lib/types';
import { itemTagList, tagDotClass } from './model';

export function ItemBadges({
  item,
  showFavorite = true,
  showLinked = true,
  maxDots = 4,
  className = '',
}: {
  item: ExplorerItem;
  showFavorite?: boolean;
  showLinked?: boolean;
  maxDots?: number;
  className?: string;
}) {
  const tags = itemTagList(item);
  const dots = tags.slice(0, maxDots);
  return (
    <span className={`inline-flex items-center gap-1 shrink-0 ${className}`}>
      {showFavorite && item.favorite ? (
        <Icon name="star" filled className="text-label-lg text-warning" />
      ) : null}
      {showLinked && item.isLinked ? (
        <span
          className="inline-flex items-center justify-center rounded-sm bg-secondary-container text-on-secondary-container px-1 font-mono text-[10px] leading-4"
          title="Linked to a relation tree"
        >
          <Icon name="link" className="text-[13px]" />
        </span>
      ) : null}
      {dots.length > 0 ? (
        <span className="inline-flex items-center gap-0.5" title={tags.join(' · ')}>
          {dots.map((t) => (
            <span key={t} className={`w-1.5 h-1.5 rounded-full ${tagDotClass(t)}`} />
          ))}
          {tags.length > maxDots ? (
            <span className="font-mono text-[10px] text-on-surface-variant">+{tags.length - maxDots}</span>
          ) : null}
        </span>
      ) : null}
    </span>
  );
}

export function TagChips({
  tags,
  specialties,
  className = '',
}: {
  tags?: string[];
  specialties?: string[];
  className?: string;
}) {
  const all: Array<{ tag: string; kind: 'tag' | 'spec' }> = [];
  for (const t of tags ?? []) all.push({ tag: t, kind: 'tag' });
  for (const t of specialties ?? []) {
    if (!all.some((a) => a.tag.toLowerCase() === t.toLowerCase())) all.push({ tag: t, kind: 'spec' });
  }
  if (!all.length) return null;
  return (
    <span className={`inline-flex flex-wrap items-center gap-1 ${className}`}>
      {all.map(({ tag, kind }) => (
        <span
          key={`${kind}:${tag}`}
          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-label text-label-sm ${
            kind === 'spec'
              ? 'border-secondary/60 bg-secondary-container/40 text-secondary'
              : 'border-outline bg-surface-container text-on-surface-variant'
          }`}
          title={kind === 'spec' ? 'Folder specialty' : 'Tag'}
        >
          <span className={`w-1.5 h-1.5 rounded-full ${tagDotClass(tag)}`} />
          <span className="max-w-[10rem] truncate" dir="auto">
            {tag}
          </span>
        </span>
      ))}
    </span>
  );
}
