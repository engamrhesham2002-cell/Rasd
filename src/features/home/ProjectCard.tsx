// Home dashboard project card: terminal path header, favorite star, open-in-new-tab,
// multi-select checkbox, cover (custom / fallback image or gradient + SVG wave), title,
// tag chips, subfolder/file counters and date footer.

import { useState } from 'react';
import { formatInt, formatUnixDate } from '../../lib/format';
import { pick } from '../../lib/i18n';
import { coverGradient, projectCoverUrl } from '../../lib/thumb';
import type { Lang, ProjectSummary } from '../../lib/types';
import { Icon } from '../../components/Icon';

export interface ProjectCardProps {
  project: ProjectSummary;
  lang: Lang;
  selected: boolean;
  onToggleSelect: () => void;
  onOpen: () => void;
  onOpenNewTab: () => void;
  onToggleFavorite: () => void;
  onContextMenu: (e: React.MouseEvent) => void;
}

export function ProjectCard({
  project: p,
  lang,
  selected,
  onToggleSelect,
  onOpen,
  onOpenNewTab,
  onToggleFavorite,
  onContextMenu,
}: ProjectCardProps) {
  const [imgFailed, setImgFailed] = useState(false);
  const coverUrl = projectCoverUrl(p);
  const showImage = Boolean(coverUrl) && !imgFailed;
  const gradient = coverGradient(p.project);
  const dateLabel = formatUnixDate(p.createdAt ?? p.latestMtime);
  const initials = p.project.replace(/[^\p{L}\p{N}]/gu, '').slice(0, 2).toUpperCase() || 'RS';

  const handleOpenClick = (e: React.MouseEvent) => {
    if (e.ctrlKey || e.metaKey) onOpenNewTab();
    else onOpen();
  };

  return (
    <article
      data-project-card={p.project}
      onContextMenu={(e) => {
        e.preventDefault();
        onContextMenu(e);
      }}
      className={`project-card bg-surface-container border rounded-md overflow-hidden flex flex-col hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change h-full ${
        selected ? 'border-primary ring-1 ring-primary' : 'border-outline'
      }`}
    >
      <header className="px-gutter-lg py-gutter-sm border-b border-outline flex items-center justify-between gap-gutter-sm bg-surface-container-low">
        <div className="flex items-center gap-gutter-sm min-w-0">
          <input
            type="checkbox"
            checked={selected}
            onChange={onToggleSelect}
            aria-label={pick(lang, 'تحديد المشروع', 'Select project')}
            title={pick(lang, 'تحديد متعدد', 'Select')}
            className="w-3.5 h-3.5 shrink-0 cursor-pointer accent-[rgb(var(--color-primary))]"
          />
          <span className="font-mono text-mono-sm text-secondary truncate" dir="ltr" title={p.path}>
            root@rasd:~/{p.project}
          </span>
        </div>
        <div className="flex items-center gap-gutter-xs shrink-0">
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onToggleFavorite();
            }}
            aria-label={
              p.favorite ? pick(lang, 'إزالة من المفضلة', 'Remove from favorites') : pick(lang, 'إضافة إلى المفضلة', 'Add to favorites')
            }
            aria-pressed={p.favorite}
            title={pick(lang, 'المفضلة', 'Favorite')}
            className={`p-gutter-xs rounded-sm hover:bg-surface-container-highest transition-colors duration-state-change cursor-pointer ${
              p.favorite ? 'text-warning' : 'text-on-surface-variant hover:text-warning'
            }`}
          >
            <Icon name="star" filled={p.favorite} className="text-title-md" />
          </button>
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onOpenNewTab();
            }}
            aria-label={pick(lang, 'فتح في تبويب جديد', 'Open in new tab')}
            title={pick(lang, 'فتح في تبويب جديد', 'Open in new tab')}
            className="p-gutter-xs rounded-sm text-on-surface-variant hover:bg-surface-container-highest hover:text-primary transition-colors duration-state-change cursor-pointer"
          >
            <Icon name="open_in_new" className="text-title-md" />
          </button>
        </div>
      </header>

      <div
        className="h-44 w-full bg-surface-container-highest overflow-hidden relative cursor-pointer"
        onClick={handleOpenClick}
        role="button"
        tabIndex={-1}
        aria-label={p.project}
      >
        {showImage && coverUrl ? (
          <img
            src={coverUrl}
            alt={p.project}
            loading="lazy"
            className="w-full h-full object-cover"
            onError={() => setImgFailed(true)}
          />
        ) : (
          <div
            className="w-full h-full relative"
            style={{ background: `linear-gradient(135deg, ${gradient.from}, ${gradient.to})` }}
          >
            <svg
              viewBox="0 0 400 176"
              preserveAspectRatio="none"
              className="absolute inset-0 w-full h-full opacity-70"
              aria-hidden="true"
            >
              <path
                d="M0 118 C 70 78, 140 148, 210 108 S 330 58, 400 98 L400 176 L0 176 Z"
                fill="rgba(255,255,255,0.10)"
              />
              <path
                d="M0 142 C 80 112, 160 164, 240 130 S 350 106, 400 132 L400 176 L0 176 Z"
                fill="rgba(255,255,255,0.16)"
              />
            </svg>
            <div className="absolute inset-0 flex items-center justify-center">
              <Icon name="architecture" className="text-[46px] text-white/35" />
            </div>
            <span className="absolute top-2 start-2 px-gutter-xs py-0.5 rounded-sm bg-black/30 text-white/85 font-mono text-mono-sm">
              {initials}
            </span>
          </div>
        )}
        <div className="absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-surface-container to-transparent pointer-events-none" />
        {p.coverKind === 'custom' ? (
          <span className="absolute top-2 end-2 px-gutter-xs py-0.5 rounded-sm bg-surface/80 border border-outline text-on-surface font-mono text-mono-sm">
            {pick(lang, 'غلاف مخصص', 'Cover')}
          </span>
        ) : null}
      </div>

      <div className="p-gutter-lg flex flex-col gap-gutter-xs flex-1 cursor-pointer" onClick={handleOpenClick}>
        <h2 className="font-headline text-headline-md text-on-surface text-balance break-words">{p.project}</h2>
        {p.topTags.length > 0 ? (
          <div className="flex flex-wrap items-center gap-gutter-xs pt-gutter-xs">
            {p.topTags.slice(0, 4).map((tag) => (
              <span
                key={tag}
                className="px-1.5 py-0.5 rounded-sm bg-surface-container-high border border-outline font-mono text-mono-sm text-secondary"
                dir="auto"
              >
                #{tag}
              </span>
            ))}
            {p.topTags.length > 4 ? (
              <span className="font-mono text-mono-sm text-on-surface-variant">+{p.topTags.length - 4}</span>
            ) : null}
          </div>
        ) : (
          <p className="font-body text-body-md text-on-surface-variant">
            {pick(lang, 'مشروع هندسي مفهرس في مجلد LOG', 'Indexed engineering project in the LOG folder')}
          </p>
        )}
      </div>

      <footer className="px-gutter-lg py-gutter-md border-t border-outline flex items-center justify-between gap-gutter-sm text-on-surface-variant">
        <div className="flex items-center gap-gutter-md min-w-0">
          <span className="font-mono text-mono-sm tnum whitespace-nowrap">
            {formatInt(p.subfolderCount)} {pick(lang, 'مجلد', 'subfolders')}
          </span>
          <span className="w-1 h-1 rounded-full bg-outline-variant shrink-0" aria-hidden="true" />
          <span className="font-mono text-mono-sm text-primary tnum whitespace-nowrap">
            {formatInt(p.fileCount)} {pick(lang, 'ملف', 'files')}
          </span>
        </div>
        <span className="font-mono text-mono-sm tnum whitespace-nowrap" dir="ltr">
          {dateLabel}
        </span>
      </footer>
    </article>
  );
}
