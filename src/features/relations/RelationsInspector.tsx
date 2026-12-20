// Right-hand `inspect --relations` panel: selected node summary, outgoing and
// incoming link lists (jump to node + edit relation) and "Open in Explorer".

import { pick } from '../../lib/i18n';
import type {
  Lang,
  RelationEdgeDto,
  RelationNodeDto,
  RelationTreeDto,
  RelationTypeMeta,
} from '../../lib/types';
import { Icon } from '../../components/Icon';
import { kindColor, relationMetaForEdge } from './relationsLayout';

export interface RelationsInspectorProps {
  lang: Lang;
  tree: RelationTreeDto | null;
  selectedNode: RelationNodeDto | null;
  relationTypes: RelationTypeMeta[];
  readOnly: boolean;
  onSelectNode: (nodeId: string) => void;
  onEditEdge: (edgeId: string) => void;
  onJumpToExplorer: (node: RelationNodeDto) => void;
}

interface LinkRowProps {
  lang: Lang;
  edge: RelationEdgeDto;
  other: RelationNodeDto;
  relationTypes: RelationTypeMeta[];
  readOnly: boolean;
  onSelectNode: (nodeId: string) => void;
  onEditEdge: (edgeId: string) => void;
}

function LinkRow({ lang, edge, other, relationTypes, readOnly, onSelectNode, onEditEdge }: LinkRowProps) {
  const meta = relationMetaForEdge(edge, relationTypes);
  return (
    <li className="p-gutter-sm rounded bg-surface-container-low border border-outline flex items-center justify-between gap-gutter-xs">
      <button
        type="button"
        onClick={() => onSelectNode(other.nodeId)}
        className="flex flex-col items-start min-w-0 text-start flex-1"
      >
        <span className="font-mono text-mono-sm text-on-surface hover:text-primary truncate w-full" dir="ltr">
          {other.label || other.name}
        </span>
        <span className="inline-flex items-center gap-gutter-xs font-label text-label-sm" style={{ color: meta.color }}>
          <span className="w-1.5 h-1.5 rounded-full" style={{ backgroundColor: meta.color }} aria-hidden="true" />
          {pick(lang, meta.label, meta.en)}
        </span>
        {edge.note ? (
          <span className="font-body text-body-sm text-on-surface-variant truncate w-full">{edge.note}</span>
        ) : null}
      </button>
      {!readOnly ? (
        <button
          type="button"
          onClick={() => onEditEdge(edge.edgeId)}
          className="px-gutter-xs py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-sm shrink-0"
        >
          {pick(lang, 'تعديل', 'Edit')}
        </button>
      ) : null}
    </li>
  );
}

export function RelationsInspector({
  lang,
  tree,
  selectedNode,
  relationTypes,
  readOnly,
  onSelectNode,
  onEditEdge,
  onJumpToExplorer,
}: RelationsInspectorProps) {
  const outEdges = tree && selectedNode ? tree.edges.filter((e) => e.sourceId === selectedNode.nodeId) : [];
  const inEdges = tree && selectedNode ? tree.edges.filter((e) => e.targetId === selectedNode.nodeId) : [];
  const nodeById = new Map<string, RelationNodeDto>();
  if (tree) for (const n of tree.nodes) nodeById.set(n.nodeId, n);
  const color = selectedNode ? kindColor(selectedNode.kind) : '#94A3B8';

  return (
    <aside
      aria-label={pick(lang, 'فاحص العقدة والعلاقات', 'Selected node relations inspector')}
      className="lg:col-span-3 min-w-0 min-h-0 rounded-md bg-surface-container border border-outline overflow-hidden flex flex-col justify-between"
    >
      <div className="flex flex-col min-h-0 flex-1">
        {/* Titlebar */}
        <div className="px-gutter-lg py-gutter-xs bg-surface-container-low border-b border-outline flex items-center justify-between gap-gutter-sm">
          <div className="flex items-center gap-gutter-xs">
            <span className="w-2 h-2 rounded-full bg-secondary" aria-hidden="true" />
            <span className="font-mono text-mono-sm text-secondary" dir="ltr">
              inspect --relations
            </span>
          </div>
          <span
            className="font-mono text-mono-sm px-gutter-sm py-0.5 rounded-sm border"
            dir="ltr"
            style={
              selectedNode
                ? { backgroundColor: `${color}1f`, color, borderColor: `${color}55` }
                : { color: 'rgb(var(--color-on-surface-variant))', borderColor: 'rgb(var(--color-outline))' }
            }
          >
            {selectedNode ? selectedNode.kind : '—'}
          </span>
        </div>

        <div className="p-gutter-lg flex flex-col gap-gutter-lg overflow-y-auto flex-1">
          {!selectedNode ? (
            <div className="rounded-md bg-surface-container-low border border-dashed border-outline p-gutter-lg flex flex-col items-center text-center gap-gutter-sm">
              <Icon name="ads_click" className="text-display-md text-on-surface-variant" />
              <span className="font-label text-label-md text-on-surface">
                {pick(lang, 'لا توجد عقدة محددة', 'No node selected')}
              </span>
              <span className="font-body text-body-sm text-on-surface-variant">
                {pick(
                  lang,
                  'اختر عقدة من الشجرة أو من قائمة الانتقال السريع لعرض روابطها.',
                  'Pick a node on the graph or from Quick Node Jump to inspect its links.',
                )}
              </span>
            </div>
          ) : (
            <>
              {/* Selected node summary */}
              <div className="rounded bg-surface-container-low border border-outline p-gutter-md flex flex-col gap-gutter-xs">
                <span className="font-label text-label-sm text-secondary">
                  {pick(lang, 'العقدة المحددة', 'Selected Node')}
                </span>
                <h2 className="font-mono text-mono-md text-on-surface break-all" dir="ltr">
                  {selectedNode.name}
                </h2>
                <span className="font-mono text-mono-sm text-on-surface-variant break-all" dir="ltr">
                  {selectedNode.relPath || selectedNode.filePath || '—'}
                </span>
                {selectedNode.missing ? (
                  <span className="inline-flex items-center gap-gutter-xs font-label text-label-sm text-error">
                    <Icon name="broken_image" className="text-label-lg" />
                    {pick(lang, 'الملف مفقود — حدّث مساره من قائمة العقدة.', 'File missing — relocate it from the node menu.')}
                  </span>
                ) : null}
                {selectedNode.label && selectedNode.label !== selectedNode.name ? (
                  <span className="font-body text-body-sm text-on-surface-variant">
                    {pick(lang, 'التسمية: ', 'Label: ')}
                    {selectedNode.label}
                  </span>
                ) : null}
              </div>

              {/* Outgoing */}
              <div className="flex flex-col gap-gutter-xs">
                <div className="flex items-center justify-between">
                  <span className="font-label text-label-md text-on-surface">
                    {pick(lang, 'روابط صادرة منه', 'Outgoing Links')}
                  </span>
                  <span className="font-mono text-mono-sm text-primary tabular-nums">{outEdges.length}</span>
                </div>
                {outEdges.length === 0 ? (
                  <span className="px-gutter-sm py-gutter-xs rounded bg-surface-container-low border border-dashed border-outline font-body text-body-sm text-on-surface-variant">
                    {pick(lang, 'لا توجد روابط صادرة.', 'No outgoing links.')}
                  </span>
                ) : (
                  <ul className="flex flex-col gap-gutter-xs">
                    {outEdges.map((edge) => {
                      const other = nodeById.get(edge.targetId);
                      if (!other) return null;
                      return (
                        <LinkRow
                          key={edge.edgeId}
                          lang={lang}
                          edge={edge}
                          other={other}
                          relationTypes={relationTypes}
                          readOnly={readOnly}
                          onSelectNode={onSelectNode}
                          onEditEdge={onEditEdge}
                        />
                      );
                    })}
                  </ul>
                )}
              </div>

              {/* Incoming */}
              <div className="flex flex-col gap-gutter-xs">
                <div className="flex items-center justify-between">
                  <span className="font-label text-label-md text-on-surface">
                    {pick(lang, 'روابط واردة إليه', 'Incoming Links')}
                  </span>
                  <span className="font-mono text-mono-sm text-secondary tabular-nums">{inEdges.length}</span>
                </div>
                {inEdges.length === 0 ? (
                  <span className="px-gutter-sm py-gutter-xs rounded bg-surface-container-low border border-dashed border-outline font-body text-body-sm text-on-surface-variant">
                    {pick(lang, 'لا توجد روابط واردة.', 'No incoming links.')}
                  </span>
                ) : (
                  <ul className="flex flex-col gap-gutter-xs">
                    {inEdges.map((edge) => {
                      const other = nodeById.get(edge.sourceId);
                      if (!other) return null;
                      return (
                        <LinkRow
                          key={edge.edgeId}
                          lang={lang}
                          edge={edge}
                          other={other}
                          relationTypes={relationTypes}
                          readOnly={readOnly}
                          onSelectNode={onSelectNode}
                          onEditEdge={onEditEdge}
                        />
                      );
                    })}
                  </ul>
                )}
              </div>
            </>
          )}
        </div>
      </div>

      <div className="p-gutter-md border-t border-outline bg-surface-container-low flex flex-col gap-gutter-xs">
        <button
          type="button"
          disabled={!selectedNode}
          onClick={() => {
            if (selectedNode) onJumpToExplorer(selectedNode);
          }}
          className="w-full inline-flex items-center justify-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors disabled:opacity-50"
        >
          <Icon name="open_in_new" className="text-title-md" />
          <span>{pick(lang, 'فتح الملف في المستكشف', 'Open in Explorer')}</span>
        </button>
      </div>
    </aside>
  );
}
