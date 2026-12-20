// Strata explorer chrome shared by the Miller / Icons / Classic views:
// collapsible `// WORKSPACE` sidebar, unified filter strip (scope toggle, type pills
// with live counts + "Other" dropdown, tag & folder-specialty capsules, clear).

import { useEffect, useRef, useState } from 'react';
import { Icon } from '../../components/Icon';
import { pick } from '../../lib/i18n';
import type { FolderEntry, Lang, TagStat } from '../../lib/types';
import {
  collectionLabel,
  tagDotClass,
  TYPE_PILLS,
  type TypeCounts,
  type TypeFilter,
} from './model';

// ---------------------------------------------------------------------------
// // WORKSPACE sidebar (Classic Explorer + project-wide table)
// ---------------------------------------------------------------------------

export const SIDEBAR_COLLECTIONS = ['files', 'favorites', 'opened', 'added', 'changes', 'recycle_bin'] as const;

export interface WorkspaceSidebarProps {
  lang: Lang;
  collection: string;
  folders: FolderEntry[];
  specialties: TagStat[];
  onSelectCollection: (collection: string) => void;
  onOpenFolder: (rel: string) => void;
  onOpenTagsManager: () => void;
  onOpenMatrix: () => void;
  onOpenRelations: () => void;
  onOpenMap: () => void;
  onOpenActivity: () => void;
  onOpenWorldMap: () => void;
  onOpenSync: () => void;
  onToggleSidebar: () => void;
}

export function WorkspaceSidebar({
  lang,
  collection,
  folders,
  specialties,
  onSelectCollection,
  onOpenFolder,
  onOpenTagsManager,
  onOpenMatrix,
  onOpenRelations,
  onOpenMap,
  onOpenActivity,
  onOpenWorldMap,
  onOpenSync,
  onToggleSidebar,
}: WorkspaceSidebarProps) {
  const collectionIcon = (id: string): string => {
    switch (id) {
      case 'files':
        return 'folder_open';
      case 'favorites':
        return 'star';
      case 'opened':
        return 'history';
      case 'added':
        return 'new_releases';
      case 'changes':
        return 'receipt_long';
      default:
        return 'delete';
    }
  };

  return (
    <>
      <div className="px-gutter-md py-gutter-xs bg-surface-container border-b border-outline flex items-center justify-between gap-gutter-xs shrink-0">
        <span className="font-mono text-mono-sm text-secondary truncate" dir="ltr">
          // WORKSPACE
        </span>
        <button
          type="button"
          title={pick(lang, 'إخفاء الشريط الجانبي (Ctrl+B)', 'Hide sidebar (Ctrl+B)')}
          aria-label={pick(lang, 'إخفاء الشريط الجانبي', 'Hide sidebar')}
          className="inline-flex items-center justify-center w-6 h-6 rounded-sm text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors"
          onClick={onToggleSidebar}
        >
          <Icon name="keyboard_double_arrow_left" className="text-label-lg rtl:rotate-180" />
        </button>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto px-gutter-xs py-gutter-sm flex flex-col gap-gutter-sm">
        <div className="flex flex-col gap-0.5">
          <span className="px-gutter-xs font-label text-label-sm text-on-surface-variant">
            {pick(lang, 'المجموعات', 'Collections')}
          </span>
          {SIDEBAR_COLLECTIONS.map((id) => {
            const active = collection === id;
            return (
              <button
                key={id}
                type="button"
                className={`w-full flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm font-label text-label-md transition-colors text-start ${
                  active
                    ? 'bg-primary-container text-on-primary-container'
                    : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface'
                }`}
                onClick={() => onSelectCollection(id)}
              >
                <Icon
                  name={collectionIcon(id)}
                  className={`text-label-lg shrink-0 ${active ? 'text-primary' : id === 'recycle_bin' ? 'text-error' : 'text-secondary'}`}
                />
                <span className="truncate">{collectionLabel(id, lang)}</span>
              </button>
            );
          })}
        </div>

        {specialties.length > 0 ? (
          <div className="flex flex-col gap-0.5">
            <div className="flex items-center justify-between px-gutter-xs">
              <span className="font-label text-label-sm text-on-surface-variant">
                {pick(lang, 'التخصصات', 'Specialties')}
              </span>
              <button
                type="button"
                title={pick(lang, 'مصفوفة التخصصات', 'Specialties matrix')}
                className="inline-flex items-center justify-center w-5 h-5 rounded-sm text-on-surface-variant hover:text-secondary hover:bg-surface-container-high"
                onClick={onOpenMatrix}
              >
                <Icon name="add" className="text-[15px]" />
              </button>
            </div>
            {specialties.map((s) => {
              const id = `specialty:${s.tag}`;
              const active = collection === id;
              return (
                <button
                  key={s.tag}
                  type="button"
                  className={`w-full flex items-center justify-between gap-gutter-xs px-gutter-sm py-1 rounded-sm font-label text-label-md transition-colors text-start ${
                    active
                      ? 'bg-primary-container text-on-primary-container'
                      : 'text-on-surface-variant hover:bg-surface-container hover:text-on-surface'
                  }`}
                  title={s.tag}
                  onClick={() => onSelectCollection(id)}
                >
                  <span className="flex items-center gap-gutter-xs min-w-0">
                    <Icon name="workspace_premium" className="text-label-lg text-secondary shrink-0" />
                    <span className="truncate" dir="auto">
                      {s.tag}
                    </span>
                  </span>
                  <span className="font-mono text-mono-sm text-on-surface-variant tnum shrink-0" dir="ltr">
                    {s.count}
                  </span>
                </button>
              );
            })}
          </div>
        ) : null}

        <div className="flex flex-col gap-0.5">
          <span className="px-gutter-xs font-label text-label-sm text-on-surface-variant">
            {pick(lang, 'المجلدات', 'Folders')}
          </span>
          {folders.length === 0 ? (
            <span className="px-gutter-sm font-body text-body-sm text-on-surface-variant">
              {pick(lang, 'لا توجد مجلدات مفهرسة بعد.', 'No indexed folders yet.')}
            </span>
          ) : (
            folders.slice(0, 120).map((f) => (
              <button
                key={f.rel || '__root__'}
                type="button"
                className="w-full flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm font-mono text-mono-sm text-on-surface-variant hover:bg-surface-container hover:text-on-surface transition-colors text-start"
                title={f.rel}
                onClick={() => onOpenFolder(f.rel)}
              >
                <Icon name="folder" className="text-label-lg text-warning shrink-0" />
                <span className="truncate" dir="auto">
                  {f.rel}
                </span>
              </button>
            ))
          )}
        </div>

        <div className="flex flex-col gap-0.5 pt-gutter-xs border-t border-outline">
          <span className="px-gutter-xs font-label text-label-sm text-on-surface-variant">
            {pick(lang, 'الأدوات', 'Tools')}
          </span>
          <SidebarTool icon="map" label={pick(lang, 'الخريطة اللوغاريتمية المكانية', 'Spatial Log Map')} onClick={onOpenMap} />
          <SidebarTool icon="account_tree" label={pick(lang, 'شجرة الملفات المرتبطة', 'Related Files Tree')} onClick={onOpenRelations} />
          <SidebarTool icon="public" label={pick(lang, 'خريطة عوالم المشاريع', 'Projects World Map')} onClick={onOpenWorldMap} />
          <SidebarTool icon="swap_vert" label={pick(lang, 'نسخ احتياطي واستيراد ذكي', 'Selective Backup & Smart Import')} onClick={onOpenSync} />
          <SidebarTool icon="sell" label={pick(lang, 'إدارة الوسوم', 'Tags Manager')} onClick={onOpenTagsManager} />
          <SidebarTool icon="workspace_premium" label={pick(lang, 'مصفوفة التخصصات', 'Specialties Matrix')} onClick={onOpenMatrix} />
          <SidebarTool icon="history" label={pick(lang, 'سجل النشاط الكامل', 'Full Activity History')} onClick={onOpenActivity} />
        </div>
      </div>
    </>
  );
}

function SidebarTool({ icon, label, onClick }: { icon: string; label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      className="w-full flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm font-label text-label-md text-on-surface-variant hover:bg-surface-container hover:text-on-surface transition-colors text-start"
      onClick={onClick}
    >
      <Icon name={icon} className="text-label-lg text-secondary shrink-0" />
      <span className="truncate">{label}</span>
    </button>
  );
}

// ---------------------------------------------------------------------------
// Unified filter strip
// ---------------------------------------------------------------------------

export interface FilterTagCapsule {
  tag: string;
  count: number;
  specialty?: boolean;
}

export interface ExplorerFilterStripProps {
  lang: Lang;
  showScope: boolean;
  scope: 'folder' | 'project';
  onScopeChange: (scope: 'folder' | 'project') => void;
  counts: TypeCounts;
  typeFilter: TypeFilter;
  otherExt: string | null;
  onTypeFilter: (type: TypeFilter, ext: string | null) => void;
  tagCapsules: FilterTagCapsule[];
  activeTags: string[];
  onToggleTag: (tag: string) => void;
  onClear: () => void;
  filtersActive: boolean;
  collectionText: string | null;
}

export function ExplorerFilterStrip({
  lang,
  showScope,
  scope,
  onScopeChange,
  counts,
  typeFilter,
  otherExt,
  onTypeFilter,
  tagCapsules,
  activeTags,
  onToggleTag,
  onClear,
  filtersActive,
  collectionText,
}: ExplorerFilterStripProps) {
  const [otherOpen, setOtherOpen] = useState(false);
  const otherRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!otherOpen) return;
    const onDown = (e: MouseEvent) => {
      if (otherRef.current && !otherRef.current.contains(e.target as Node)) setOtherOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOtherOpen(false);
    };
    window.addEventListener('mousedown', onDown, true);
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('mousedown', onDown, true);
      window.removeEventListener('keydown', onKey, true);
    };
  }, [otherOpen]);

  const pill = (active: boolean): string =>
    `inline-flex items-center gap-1 px-gutter-sm py-0.5 rounded-full border font-label text-label-sm transition-colors whitespace-nowrap ${
      active
        ? 'bg-primary-container text-on-primary-container border-primary'
        : 'bg-surface-container border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
    }`;

  const activeTag = (tag: string): boolean =>
    activeTags.some((t) => t.trim().replace(/^#+/, '').toLowerCase() === tag.trim().replace(/^#+/, '').toLowerCase());

  return (
    <section
      aria-label={pick(lang, 'شريط الفلاتر الموحد', 'Unified filter strip')}
      className="px-gutter-lg py-gutter-xs bg-surface-container-low border-b border-outline flex flex-col gap-gutter-xs shrink-0"
    >
      <div className="flex flex-wrap items-center gap-gutter-sm">
        {showScope ? (
          <div
            role="group"
            aria-label={pick(lang, 'نطاق البحث', 'Filter scope')}
            className="inline-flex items-center p-0.5 rounded bg-surface border border-outline shrink-0"
          >
            <button
              type="button"
              aria-pressed={scope === 'folder'}
              className={`px-gutter-sm py-0.5 rounded-sm font-label text-label-sm transition-colors ${
                scope === 'folder'
                  ? 'bg-surface-container-high text-secondary'
                  : 'text-on-surface-variant hover:text-on-surface'
              }`}
              onClick={() => onScopeChange('folder')}
            >
              {pick(lang, 'المجلد الحالي', 'Current folder')}
            </button>
            <button
              type="button"
              aria-pressed={scope === 'project'}
              className={`px-gutter-sm py-0.5 rounded-sm font-label text-label-sm transition-colors ${
                scope === 'project'
                  ? 'bg-surface-container-high text-secondary'
                  : 'text-on-surface-variant hover:text-on-surface'
              }`}
              onClick={() => onScopeChange('project')}
            >
              {pick(lang, 'المشروع بالكامل', 'Whole project')}
            </button>
          </div>
        ) : collectionText ? (
          <span className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-full bg-secondary-container text-on-secondary-container font-label text-label-sm shrink-0">
            <Icon name="collections_bookmark" className="text-label-lg" />
            <span className="truncate max-w-[14rem]">{collectionText}</span>
          </span>
        ) : null}

        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={pick(lang, 'تصفية النوع', 'Type filter')}>
          {TYPE_PILLS.map((p) => {
            const active = typeFilter === p.id;
            const count = counts[p.id];
            return (
              <button
                key={p.id}
                type="button"
                aria-pressed={active}
                className={pill(active)}
                onClick={() => onTypeFilter(p.id, null)}
              >
                <Icon
                  name={p.icon}
                  className={`text-[15px] shrink-0 ${active ? 'text-on-primary-container' : p.iconClass}`}
                />
                <span>{pick(lang, p.ar, p.en)}</span>
                <span className="font-mono text-[11px] tnum opacity-80" dir="ltr">
                  {count}
                </span>
              </button>
            );
          })}

          <div ref={otherRef} className="relative">
            <button
              type="button"
              aria-pressed={typeFilter === 'other'}
              aria-expanded={otherOpen}
              className={pill(typeFilter === 'other')}
              onClick={() => setOtherOpen((v) => !v)}
            >
              <Icon
                name="draft"
                className={`text-[15px] shrink-0 ${typeFilter === 'other' ? 'text-on-primary-container' : 'text-on-surface-variant'}`}
              />
              <span>{pick(lang, 'أخرى', 'Other')}</span>
              <span className="font-mono text-[11px] tnum opacity-80" dir="ltr">
                {counts.other}
              </span>
              {typeFilter === 'other' && otherExt ? (
                <span className="font-mono text-[10px] px-1 rounded-sm bg-surface/60" dir="ltr">
                  .{otherExt}
                </span>
              ) : null}
              <Icon name="expand_more" className="text-[15px]" />
            </button>
            {otherOpen ? (
              <div className="absolute top-full mt-1 end-0 z-40 w-52 max-h-64 overflow-y-auto rounded-md bg-surface-container border border-outline-variant shadow-2xl p-1 flex flex-col gap-[2px] animate-surface-enter">
                <button
                  type="button"
                  className={`w-full flex items-center justify-between gap-gutter-xs px-gutter-sm py-1 rounded-sm font-label text-label-md text-start transition-colors ${
                    typeFilter === 'other' && !otherExt
                      ? 'bg-primary-container text-on-primary-container'
                      : 'text-on-surface hover:bg-surface-container-high'
                  }`}
                  onClick={() => {
                    onTypeFilter('other', null);
                    setOtherOpen(false);
                  }}
                >
                  <span>{pick(lang, 'كل الأنواع الأخرى', 'All other types')}</span>
                  <span className="font-mono text-mono-sm tnum opacity-80" dir="ltr">
                    {counts.other}
                  </span>
                </button>
                {counts.otherExts.length === 0 ? (
                  <span className="px-gutter-sm py-1 font-body text-body-sm text-on-surface-variant">
                    {pick(lang, 'لا توجد امتدادات أخرى.', 'No other extensions.')}
                  </span>
                ) : (
                  counts.otherExts.map((o) => (
                    <button
                      key={o.ext}
                      type="button"
                      className={`w-full flex items-center justify-between gap-gutter-xs px-gutter-sm py-1 rounded-sm font-mono text-mono-sm text-start transition-colors ${
                        typeFilter === 'other' && (otherExt ?? '').toLowerCase() === o.ext
                          ? 'bg-primary-container text-on-primary-container'
                          : 'text-on-surface hover:bg-surface-container-high'
                      }`}
                      dir="ltr"
                      onClick={() => {
                        onTypeFilter('other', o.ext);
                        setOtherOpen(false);
                      }}
                    >
                      <span>.{o.ext}</span>
                      <span className="tnum opacity-80">{o.count}</span>
                    </button>
                  ))
                )}
              </div>
            ) : null}
          </div>

          {filtersActive ? (
            <button
              type="button"
              className="inline-flex items-center gap-1 px-gutter-sm py-0.5 rounded-full border border-error/60 text-error font-label text-label-sm hover:bg-error/10 transition-colors whitespace-nowrap"
              onClick={onClear}
            >
              <Icon name="close" className="text-[14px]" />
              <span>{pick(lang, 'مسح الفلاتر', 'Clear filters')}</span>
            </button>
          ) : null}
        </div>
      </div>

      {tagCapsules.length > 0 ? (
        <div className="flex items-center gap-1.5 overflow-x-auto pb-0.5" role="group" aria-label={pick(lang, 'وسوم وتخصصات', 'Tags & specialties')}>
          <span className="font-label text-label-sm text-on-surface-variant shrink-0 me-1">
            {pick(lang, 'الوسوم:', 'Tags:')}
          </span>
          {tagCapsules.map((c) => {
            const active = activeTag(c.tag);
            return (
              <button
                key={c.tag}
                type="button"
                aria-pressed={active}
                title={
                  c.specialty
                    ? pick(lang, `تخصص مجلد: ${c.tag}`, `Folder specialty: ${c.tag}`)
                    : pick(lang, `وسم: ${c.tag}`, `Tag: ${c.tag}`)
                }
                className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border font-label text-label-sm transition-colors whitespace-nowrap shrink-0 ${
                  active
                    ? 'border-secondary bg-secondary-container/60 text-on-surface'
                    : 'border-outline bg-surface-container text-on-surface-variant hover:text-on-surface hover:border-secondary/60'
                }`}
                onClick={() => onToggleTag(c.tag)}
              >
                {c.specialty ? (
                  <Icon name="workspace_premium" className="text-[14px] text-secondary" />
                ) : (
                  <span className={`w-1.5 h-1.5 rounded-full ${tagDotClass(c.tag)}`} />
                )}
                <span dir="auto">{c.tag}</span>
                <span className="font-mono text-[11px] tnum opacity-75" dir="ltr">
                  {c.count}
                </span>
                {active ? <Icon name="check" className="text-[13px]" /> : null}
              </button>
            );
          })}
        </div>
      ) : null}
    </section>
  );
}
