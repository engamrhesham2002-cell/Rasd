// Left sidebar of the Related Files Tree view: `trees --list` titlebar, tree
// search, + New Tree / Import JSON actions, merged "All Trees" + saved trees,
// Quick Node Jump Outline and the auto-save / SQLite WAL footer.

import { pick } from '../../lib/i18n';
import type { Lang, RelationTreeDto, RelationsViewDto } from '../../lib/types';
import { Icon } from '../../components/Icon';
import { normalizeSlashes } from './relationsLayout';

export interface RelationsSidebarProps {
  lang: Lang;
  view: RelationsViewDto;
  activeTreeId: string;
  activeTree: RelationTreeDto | null;
  search: string;
  selectedNodeId: string | null;
  busy: boolean;
  onSearch: (value: string) => void;
  onSelectTree: (treeId: string) => void;
  onSelectNode: (nodeId: string) => void;
  onNewTree: () => void;
  onImport: () => void;
  onDeleteTree?: (tree: RelationTreeDto) => void;
}

const ALL_TREES_ID = '__all__';

export function RelationsSidebar({
  lang,
  view,
  activeTreeId,
  activeTree,
  search,
  selectedNodeId,
  busy,
  onSearch,
  onSelectTree,
  onSelectNode,
  onNewTree,
  onImport,
  onDeleteTree,
}: RelationsSidebarProps) {
  const q = search.trim().toLowerCase();
  const matchesNode = (name: string, rel: string) =>
    !q || name.toLowerCase().includes(q) || normalizeSlashes(rel).toLowerCase().includes(q);

  const treeMatches = (t: RelationTreeDto) =>
    !q ||
    t.name.toLowerCase().includes(q) ||
    t.description.toLowerCase().includes(q) ||
    t.nodes.some((n) => matchesNode(n.label || n.name, n.relPath) || n.name.toLowerCase().includes(q));

  const merged = view.merged;
  const showMerged = treeMatches(merged);
  const visibleTrees = view.trees.filter(treeMatches);
  const totalCount = view.trees.length;
  const outlineNodes = activeTree
    ? activeTree.nodes.filter((n) => matchesNode(n.label || n.name, n.relPath) || n.name.toLowerCase().includes(q))
    : [];

  return (
    <aside
      aria-label={pick(lang, 'أشجار العلاقات المحفوظة', 'Saved relation trees')}
      className="lg:col-span-3 min-w-0 min-h-0 rounded-md bg-surface-container border border-outline overflow-hidden flex flex-col justify-between"
    >
      <div className="flex flex-col min-h-0 flex-1">
        {/* Titlebar */}
        <div className="px-gutter-lg py-gutter-xs bg-surface-container-low border-b border-outline flex items-center justify-between gap-gutter-sm">
          <div className="flex items-center gap-gutter-xs">
            <span className="w-2 h-2 rounded-full bg-primary" aria-hidden="true" />
            <span className="font-mono text-mono-sm text-primary" dir="ltr">
              trees --list
            </span>
          </div>
          <span className="font-mono text-mono-sm px-gutter-sm py-0.5 rounded-sm bg-primary-container text-on-primary-container tabular-nums">
            {totalCount} {pick(lang, 'شجرة', 'trees')}
          </span>
        </div>

        {/* Search + new / import */}
        <div className="p-gutter-md border-b border-outline flex flex-col gap-gutter-sm bg-surface-container-low">
          <label className="relative flex items-center w-full rounded bg-surface border border-outline px-gutter-sm py-gutter-xs gap-gutter-xs focus-within:border-secondary">
            <Icon name="search" className="text-label-lg text-secondary shrink-0" />
            <input
              type="search"
              value={search}
              onChange={(e) => onSearch(e.target.value)}
              placeholder={pick(lang, 'ابحث عن شجرة أو ملف…', 'Search trees or files…')}
              className="w-full min-w-0 bg-transparent border-0 p-0 font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:outline-none"
              aria-label={pick(lang, 'بحث في الأشجار والعقد', 'Search trees and nodes')}
            />
          </label>

          <div className="grid grid-cols-2 gap-gutter-xs">
            <button
              type="button"
              disabled={busy}
              onClick={onNewTree}
              className="inline-flex items-center justify-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded bg-primary text-on-primary font-label text-label-sm hover:bg-primary-container hover:text-on-primary-container transition-colors disabled:opacity-50"
            >
              <Icon name="add" className="text-label-lg" />
              <span>{pick(lang, 'شجرة جديدة', 'New Tree')}</span>
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={onImport}
              className="inline-flex items-center justify-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-sm transition-colors disabled:opacity-50"
            >
              <Icon name="upload_file" className="text-label-lg text-secondary" />
              <span>{pick(lang, 'استيراد JSON', 'Import JSON')}</span>
            </button>
          </div>
        </div>

        {/* Saved relation trees + merged All Trees */}
        <div className="p-gutter-md border-b border-outline flex flex-col gap-gutter-xs">
          <span className="font-label text-label-sm text-on-surface-variant px-gutter-xs">
            {pick(lang, 'الأشجار المحفوظة', 'Saved Trees')}
          </span>
          <div className="flex flex-col gap-gutter-xs max-h-56 overflow-y-auto pe-0.5">
            {showMerged ? (
              <button
                type="button"
                onClick={() => onSelectTree(ALL_TREES_ID)}
                className={
                  activeTreeId === ALL_TREES_ID
                    ? 'w-full p-gutter-sm rounded bg-surface-container-high border border-secondary text-start flex flex-col gap-gutter-xs transition-colors'
                    : 'w-full p-gutter-sm rounded bg-surface-container-low border border-outline hover:bg-surface-container-high text-start flex flex-col gap-gutter-xs transition-colors'
                }
              >
                <span className="flex items-center justify-between gap-gutter-xs w-full">
                  <span className="font-label text-label-md text-on-surface truncate">
                    {pick(lang, 'كل الأشجار', 'All Trees')}
                  </span>
                  <span className="font-mono text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm bg-surface border border-outline text-on-surface-variant shrink-0">
                    {pick(lang, 'للقراءة فقط', 'read-only')}
                  </span>
                </span>
                <span className="font-mono text-mono-sm text-secondary tabular-nums" dir="ltr">
                  {merged.nodes.length} nodes · {merged.edges.length} links
                </span>
              </button>
            ) : null}

            {visibleTrees.map((t) => {
              const isActive = t.treeId === activeTreeId;
              return (
                <div
                  key={t.treeId}
                  className={
                    isActive
                      ? 'group w-full rounded bg-surface-container-high border border-secondary flex items-stretch transition-colors'
                      : 'group w-full rounded bg-surface-container-low border border-outline hover:bg-surface-container-high flex items-stretch transition-colors'
                  }
                >
                  <button
                    type="button"
                    onClick={() => onSelectTree(t.treeId)}
                    className="flex-1 min-w-0 p-gutter-sm text-start flex flex-col gap-gutter-xs"
                  >
                    <span className="font-label text-label-md text-on-surface truncate w-full">
                      {t.name || pick(lang, 'شجرة بلا اسم', 'Untitled tree')}
                    </span>
                    <span className="font-mono text-mono-sm text-secondary tabular-nums" dir="ltr">
                      {t.nodes.length} nodes · {t.edges.length} links
                    </span>
                  </button>
                  {onDeleteTree ? (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={(e) => {
                        e.stopPropagation();
                        onDeleteTree(t);
                      }}
                      title={pick(lang, 'حذف الشجرة', 'Delete tree')}
                      aria-label={pick(lang, `حذف شجرة ${t.name || ''}`, `Delete tree ${t.name || ''}`)}
                      className="shrink-0 px-2 text-on-surface-variant opacity-0 group-hover:opacity-100 focus:opacity-100 hover:text-error transition-opacity disabled:opacity-30 flex items-center justify-center"
                    >
                      <Icon name="delete" className="text-label-lg" />
                    </button>
                  ) : null}
                </div>
              );
            })}

            {!showMerged && visibleTrees.length === 0 ? (
              <span className="px-gutter-xs py-gutter-sm font-body text-body-sm text-on-surface-variant">
                {q
                  ? pick(lang, 'لا توجد أشجار مطابقة للبحث.', 'No trees match the search.')
                  : pick(lang, 'لا توجد أشجار بعد — أنشئ شجرة جديدة وابدأ بربط الملفات.', 'No trees yet — create a new tree and start linking files.')}
              </span>
            ) : null}
          </div>
        </div>

        {/* Quick Node Jump Outline */}
        <div className="p-gutter-md flex flex-col gap-gutter-xs flex-1 min-h-0 overflow-y-auto">
          <div className="flex items-center justify-between px-gutter-xs gap-gutter-xs sticky top-0 bg-surface-container z-10 py-0.5">
            <span className="font-label text-label-sm text-secondary">
              {pick(lang, 'الانتقال السريع للعقد', 'Quick Node Jump')}
            </span>
            <span className="font-mono text-mono-sm text-on-surface-variant tabular-nums">
              {outlineNodes.length} nodes
            </span>
          </div>
          {outlineNodes.length === 0 ? (
            <span className="px-gutter-xs py-gutter-sm font-body text-body-sm text-on-surface-variant">
              {activeTree
                ? pick(lang, 'لا توجد عقد مطابقة.', 'No matching nodes.')
                : pick(lang, 'اختر شجرة لعرض عقدها.', 'Select a tree to list its nodes.')}
            </span>
          ) : (
            <ul className="flex flex-col gap-gutter-xs">
              {outlineNodes.map((n) => {
                const isSel = n.nodeId === selectedNodeId;
                return (
                  <li key={n.nodeId}>
                    <button
                      type="button"
                      onClick={() => onSelectNode(n.nodeId)}
                      className={
                        isSel
                          ? 'w-full px-gutter-sm py-gutter-xs rounded-sm bg-primary-container text-on-primary-container flex items-center justify-between gap-gutter-xs text-start'
                          : 'w-full px-gutter-sm py-gutter-xs rounded-sm text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface flex items-center justify-between gap-gutter-xs text-start transition-colors'
                      }
                    >
                      <span className="font-mono text-mono-sm truncate min-w-0" dir="ltr">
                        {n.label || n.name}
                      </span>
                      <span
                        className={`font-mono text-mono-sm shrink-0 ${n.missing ? 'text-error' : isSel ? 'text-on-primary-container' : 'text-secondary'}`}
                        dir="ltr"
                      >
                        {n.missing ? pick(lang, 'مفقود', 'missing') : n.kind}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>

      <div className="px-gutter-md py-gutter-xs bg-surface-container-low border-t border-outline flex items-center justify-between gap-gutter-sm">
        <span className="font-mono text-mono-sm text-primary">
          {pick(lang, '● الحفظ التلقائي مفعّل', '● Auto-save enabled')}
        </span>
      </div>
    </aside>
  );
}
