// Phase 6 — Related Files Dependency Tree.
// Matches `stitch_refs/rasd_related_files_tree/code.html`: 3-column Omarchy
// workspace with saved trees + Import JSON + quick node jump outline (left),
// dot-grid graph with absolutely positioned 172x80 node cards + SVG bezier
// arrows + relation legend + toolbar (center), and `inspect --relations`
// inspector (right). All reads/writes go through `bridge.relations.*` (SQLite).

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { bridge, isTauri } from '../../lib/bridge';
import { formatInt } from '../../lib/format';
import { dirFor, pick } from '../../lib/i18n';
import {
  WORKSPACE_IDS,
  type Lang,
  type ProjectFileEntry,
  type RelatedFile,
  type RelationEdgeDto,
  type RelationNodeDto,
  type RelationsViewDto,
  type RelationTreeDto,
} from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { Icon } from '../../components/Icon';
import { RasdLogoSvg } from '../../components/RasdLogoSvg';
import { ArchiveBrowserModal, type ExtractedFileInfo } from '../archive/ArchiveBrowserModal';
import {
  ConfirmDialog,
  EdgeDialog,
  FilePickerDialog,
  ImportJsonDialog,
  NewTreeDialog,
  type RelationTypeOption,
} from './RelationsDialogs';
import { RelationsInspector } from './RelationsInspector';
import { RelationsSidebar } from './RelationsSidebar';
import {
  computeEdgeGeometry,
  computeGraphGeometry,
  isArchiveFile,
  isCadFile,
  kindColor,
  nodeMatchesPath,
  relationMetaForEdge,
  treeContainingPath,
  type EdgeGeometry,
  type LayoutDir,
  type ResolvedRelationMeta,
} from './relationsLayout';

const ALL_TREES_ID = '__all__';
const FOCUS_TREE_KEY = 'rasd_focus_tree_node';

export interface RelationsViewProps {
  lang: Lang;
  project: string;
  initialPath?: string | null;
  onClose: () => void;
  onJumpRelated?: (file: RelatedFile) => void;
}

type PickerState =
  | { kind: 'add-node' }
  | { kind: 'linked'; sourceId: string }
  | { kind: 'relocate'; nodeId: string }
  | null;

type EdgeDialogState =
  | { mode: 'add'; sourceId: string; targetId: string }
  | { mode: 'edit'; edgeId: string }
  | null;

interface ConfirmState {
  title: string;
  message: string;
  confirmLabel: string;
  action: () => Promise<void>;
}

interface EdgeContext {
  mode: 'add' | 'edit';
  sourceId: string;
  targetId: string;
  edgeId: string | null;
  sourceName: string;
  targetName: string;
  initialTypeLabel: string;
  initialNote: string;
}

interface EdgePath {
  edge: RelationEdgeDto;
  geo: EdgeGeometry;
  meta: ResolvedRelationMeta;
}

function errText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function readSavedTreeId(): string {
  try {
    return localStorage.getItem(FOCUS_TREE_KEY) ?? '';
  } catch {
    return '';
  }
}

function persistTreeId(treeId: string): void {
  try {
    localStorage.setItem(FOCUS_TREE_KEY, treeId);
  } catch {
    // storage unavailable — the session still works
  }
}

function safeFileName(name: string): string {
  return (name || 'rasd-relations').replace(/[\\/:*?"<>|]+/g, '_').replace(/\s+/g, '_').slice(0, 80);
}

export function RelationsView({
  lang,
  project,
  initialPath,
  onClose,
  onJumpRelated,
}: RelationsViewProps) {
  const pushToast = useAppStore((s) => s.pushToast);
  const activeWs = useAppStore((s) => s.activeWs);
  const setActiveWs = useAppStore((s) => s.setActiveWs);
  const desktopOnly = !isTauri();

  const [view, setView] = useState<RelationsViewDto | null>(null);
  const [loading, setLoading] = useState(!desktopOnly);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [activeTreeId, setActiveTreeId] = useState('');
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [layoutDir, setLayoutDir] = useState<LayoutDir>('vertical');
  const [search, setSearch] = useState('');
  const [connectMode, setConnectMode] = useState(false);
  const [connectSourceId, setConnectSourceId] = useState<string | null>(null);
  const [ctxMenu, setCtxMenu] = useState<{ nodeId: string; x: number; y: number } | null>(null);
  const [picker, setPicker] = useState<PickerState>(null);
  const [edgeDialog, setEdgeDialog] = useState<EdgeDialogState>(null);
  const [newTreeOpen, setNewTreeOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [confirm, setConfirm] = useState<ConfirmState | null>(null);
  const [archive, setArchive] = useState<{ path: string; name: string } | null>(null);
  const [projectFiles, setProjectFiles] = useState<ProjectFileEntry[] | null>(null);
  const [filesLoading, setFilesLoading] = useState(false);
  const [filesError, setFilesError] = useState<string | null>(null);
  const [graphScale, setGraphScale] = useState(1);

  const activeTreeRef = useRef('');
  const selectedRef = useRef<string | null>(null);
  const initialAppliedRef = useRef(false);
  const viewportRef = useRef<HTMLDivElement | null>(null);

  const activeTree: RelationTreeDto | null = view
    ? activeTreeId === ALL_TREES_ID
      ? view.merged
      : view.trees.find((t) => t.treeId === activeTreeId) ?? null
    : null;
  const readOnly = Boolean(activeTree?.isMerged);
  const selectedNode = activeTree?.nodes.find((n) => n.nodeId === selectedNodeId) ?? null;

  // -------------------------------------------------------------------------
  // Loading / refreshing the project's trees
  // -------------------------------------------------------------------------

  const reload = useCallback(
    async (
      prefer?: { treeId?: string; nodeId?: string | null; applyInitial?: boolean },
      silent = false,
    ): Promise<RelationsViewDto | null> => {
      if (desktopOnly || !project) {
        setLoading(false);
        return null;
      }
      const showLoading = !silent;
      if (showLoading) setLoading(true);
      try {
        const fresh = await bridge.relations.list(project);
        const applyInitial = prefer?.applyInitial ?? !initialAppliedRef.current;
        const wanted = prefer?.treeId ?? activeTreeRef.current;

        let treeId = '';
        if (wanted && (wanted === ALL_TREES_ID || fresh.trees.some((t) => t.treeId === wanted))) {
          treeId = wanted;
        } else if (applyInitial) {
          const saved = readSavedTreeId();
          if (saved && (saved === ALL_TREES_ID || fresh.trees.some((t) => t.treeId === saved))) {
            treeId = saved;
          }
          if (!treeId && initialPath) {
            treeId = treeContainingPath(fresh.trees, initialPath) ?? '';
          }
          if (!treeId) treeId = fresh.trees[0]?.treeId ?? ALL_TREES_ID;
        } else {
          treeId = fresh.trees[0]?.treeId ?? ALL_TREES_ID;
        }

        const tree =
          treeId === ALL_TREES_ID
            ? fresh.merged
            : fresh.trees.find((t) => t.treeId === treeId) ?? fresh.merged;

        let nodeId: string | null = null;
        if (prefer && Object.prototype.hasOwnProperty.call(prefer, 'nodeId')) {
          nodeId = prefer.nodeId ?? null;
        } else if (applyInitial) {
          if (initialPath) {
            nodeId = tree.nodes.find((n) => nodeMatchesPath(n, initialPath))?.nodeId ?? null;
          }
          if (!nodeId && tree.rootNodeId) nodeId = tree.rootNodeId;
          if (!nodeId) nodeId = tree.nodes[0]?.nodeId ?? null;
        } else {
          const prev = selectedRef.current;
          nodeId = prev && tree.nodes.some((n) => n.nodeId === prev) ? prev : null;
          if (!nodeId && tree.rootNodeId) nodeId = tree.rootNodeId;
          if (!nodeId) nodeId = tree.nodes[0]?.nodeId ?? null;
        }
        if (nodeId && !tree.nodes.some((n) => n.nodeId === nodeId)) nodeId = null;

        setView(fresh);
        setActiveTreeId(treeId);
        activeTreeRef.current = treeId;
        setSelectedNodeId(nodeId);
        selectedRef.current = nodeId;
        persistTreeId(treeId);
        if (tree && !tree.isMerged) {
          setLayoutDir(tree.layoutMode === 'horizontal' ? 'horizontal' : 'vertical');
        }
        setError(null);
        initialAppliedRef.current = true;
        return fresh;
      } catch (e) {
        const message = errText(e);
        setError(message);
        if (silent) pushToast('error', message);
        return null;
      } finally {
        if (showLoading) setLoading(false);
      }
    },
    [desktopOnly, project, initialPath, pushToast],
  );

  useEffect(() => {
    initialAppliedRef.current = false;
    activeTreeRef.current = '';
    selectedRef.current = null;
    setView(null);
    setActiveTreeId('');
    setSelectedNodeId(null);
    setProjectFiles(null);
    setFilesError(null);
    setPicker(null);
    setEdgeDialog(null);
    setCtxMenu(null);
    setConnectMode(false);
    setConnectSourceId(null);
    setSearch('');
    setGraphScale(1);
    if (desktopOnly || !project) {
      setLoading(false);
      return;
    }
    void reload({ applyInitial: true });
  }, [project, desktopOnly, reload]);

  // Lazy-load the project file list for Add / Relocate / Link pickers.
  useEffect(() => {
    if (!picker || desktopOnly || projectFiles || filesLoading) return;
    setFilesLoading(true);
    setFilesError(null);
    void bridge.relations
      .projectFiles(project)
      .then((files) => setProjectFiles(files))
      .catch((e) => {
        const message = errText(e);
        setFilesError(message);
        pushToast('error', message);
      })
      .finally(() => setFilesLoading(false));
  }, [picker, desktopOnly, projectFiles, filesLoading, project, pushToast]);

  useEffect(() => {
    if (!ctxMenu) return;
    const close = () => setCtxMenu(null);
    window.addEventListener('click', close);
    return () => window.removeEventListener('click', close);
  }, [ctxMenu]);

  useEffect(() => {
    setGraphScale(1);
  }, [activeTreeId, layoutDir]);

  // Escape hierarchy: context menu -> inner dialogs -> connect mode -> close view.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      if (ctxMenu) {
        setCtxMenu(null);
      } else if (confirm) {
        setConfirm(null);
      } else if (importOpen) {
        setImportOpen(false);
      } else if (newTreeOpen) {
        setNewTreeOpen(false);
      } else if (edgeDialog) {
        setEdgeDialog(null);
      } else if (picker) {
        setPicker(null);
      } else if (archive) {
        setArchive(null);
      } else if (connectMode) {
        setConnectMode(false);
        setConnectSourceId(null);
      } else {
        onClose();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [ctxMenu, confirm, importOpen, newTreeOpen, edgeDialog, picker, archive, connectMode, onClose]);

  // -------------------------------------------------------------------------
  // Derived graph data
  // -------------------------------------------------------------------------

  const geometry = useMemo(
    () =>
      activeTree
        ? computeGraphGeometry(activeTree, layoutDir)
        : { positions: {}, width: 720, height: 440 },
    [activeTree, layoutDir],
  );

  const connectedNodeIds = useMemo(() => {
    const set = new Set<string>();
    if (!activeTree || !selectedNodeId) return set;
    set.add(selectedNodeId);
    for (const e of activeTree.edges) {
      if (e.sourceId === selectedNodeId) set.add(e.targetId);
      if (e.targetId === selectedNodeId) set.add(e.sourceId);
    }
    return set;
  }, [activeTree, selectedNodeId]);

  const edgePaths = useMemo(() => {
    const list: EdgePath[] = [];
    if (!activeTree) return list;
    const catalog = view?.relationTypes ?? [];
    for (const edge of activeTree.edges) {
      const geo = computeEdgeGeometry(edge, geometry.positions, layoutDir);
      if (!geo) continue;
      list.push({ edge, geo, meta: relationMetaForEdge(edge, catalog) });
    }
    return list;
  }, [activeTree, geometry, layoutDir, view?.relationTypes]);

  const relationOptions: RelationTypeOption[] = useMemo(() => {
    const catalog = view?.relationTypes ?? [];
    const seen = new Set<string>();
    const list: RelationTypeOption[] = [];
    for (const t of catalog) {
      if (seen.has(t.key)) continue;
      seen.add(t.key);
      const en =
        t.key === 'related'
          ? 'Related to'
          : t.key === 'updates'
            ? 'Updates'
            : t.key === 'based_on'
              ? 'Based on'
              : t.key === 'attached_with'
                ? 'Attached with'
                : t.key === 'depends_on'
                  ? 'Depends on'
                  : t.key === 'review_of'
                    ? 'Review of'
                    : t.key === 'extracted_from'
                      ? 'Extracted from'
                      : t.label;
      list.push({ key: t.key, label: t.label, en, color: t.color });
    }
    if (list.length === 0) {
      list.push(
        { key: 'related', label: 'مرتبط بـ', en: 'Related to', color: '#06B6D4' },
        { key: 'updates', label: 'يحدّث', en: 'Updates', color: '#38BDF8' },
        { key: 'based_on', label: 'مبني على', en: 'Based on', color: '#A78BFA' },
        { key: 'attached_with', label: 'مرفق مع', en: 'Attached with', color: '#94A3B8' },
        { key: 'depends_on', label: 'يعتمد على', en: 'Depends on', color: '#F59E0B' },
        { key: 'review_of', label: 'مراجعة لـ', en: 'Review of', color: '#F472B6' },
        { key: 'extracted_from', label: 'مستخرج من', en: 'Extracted from', color: '#10B981' },
      );
    }
    return list;
  }, [view?.relationTypes]);

  const defaultRelationType = relationOptions[0]?.label ?? 'مرتبط بـ';

  const edgeContext: EdgeContext | null = useMemo(() => {
    if (!activeTree || !edgeDialog) return null;
    if (edgeDialog.mode === 'edit') {
      const edge = activeTree.edges.find((e) => e.edgeId === edgeDialog.edgeId);
      if (!edge) return null;
      const src = activeTree.nodes.find((n) => n.nodeId === edge.sourceId);
      const tgt = activeTree.nodes.find((n) => n.nodeId === edge.targetId);
      return {
        mode: 'edit',
        sourceId: edge.sourceId,
        targetId: edge.targetId,
        edgeId: edge.edgeId,
        sourceName: src?.name ?? edge.sourceId,
        targetName: tgt?.name ?? edge.targetId,
        initialTypeLabel: edge.relationType,
        initialNote: edge.note,
      };
    }
    const src = activeTree.nodes.find((n) => n.nodeId === edgeDialog.sourceId);
    const tgt = activeTree.nodes.find((n) => n.nodeId === edgeDialog.targetId);
    if (!src || !tgt) return null;
    return {
      mode: 'add',
      sourceId: src.nodeId,
      targetId: tgt.nodeId,
      edgeId: null,
      sourceName: src.name,
      targetName: tgt.name,
      initialTypeLabel: defaultRelationType,
      initialNote: '',
    };
  }, [activeTree, edgeDialog, defaultRelationType]);

  const ctxNode =
    ctxMenu && activeTree
      ? activeTree.nodes.find((n) => n.nodeId === ctxMenu.nodeId) ?? null
      : null;

  const pickerNode =
    picker?.kind === 'relocate' && activeTree
      ? activeTree.nodes.find((n) => n.nodeId === picker.nodeId) ?? null
      : null;
  const linkedSource =
    picker?.kind === 'linked' && activeTree
      ? activeTree.nodes.find((n) => n.nodeId === picker.sourceId) ?? null
      : null;

  const existingRels = activeTree ? activeTree.nodes.map((n) => n.relPath) : [];

  // -------------------------------------------------------------------------
  // Selection / navigation
  // -------------------------------------------------------------------------

  const focusNode = (nodeId: string) => {
    setSelectedNodeId(nodeId);
    selectedRef.current = nodeId;
    setCtxMenu(null);
    window.requestAnimationFrame(() => {
      const el = viewportRef.current?.querySelector(`[data-node-id="${nodeId}"]`);
      if (el && typeof el.scrollIntoView === 'function') {
        el.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'center' });
      }
    });
  };

  const selectTree = (treeId: string) => {
    if (!view) return;
    const tree = treeId === ALL_TREES_ID ? view.merged : view.trees.find((t) => t.treeId === treeId);
    if (!tree) return;
    setActiveTreeId(treeId);
    activeTreeRef.current = treeId;
    persistTreeId(treeId);
    const first =
      tree.rootNodeId && tree.nodes.some((n) => n.nodeId === tree.rootNodeId)
        ? tree.rootNodeId
        : tree.nodes[0]?.nodeId ?? null;
    setSelectedNodeId(first);
    selectedRef.current = first;
    setLayoutDir(tree.isMerged ? 'vertical' : tree.layoutMode === 'horizontal' ? 'horizontal' : 'vertical');
    setConnectMode(false);
    setConnectSourceId(null);
    setCtxMenu(null);
    setGraphScale(1);
  };

  const toggleConnectMode = () => {
    if (readOnly) {
      pushToast('info', pick(lang, 'العرض المدمج للقراءة فقط.', 'The merged view is read-only.'));
      return;
    }
    if (connectMode) {
      setConnectMode(false);
      setConnectSourceId(null);
      return;
    }
    setConnectMode(true);
    setConnectSourceId(selectedNode?.nodeId ?? null);
    if (!selectedNode) {
      pushToast(
        'info',
        pick(lang, 'اختر العقدة المصدر أولًا على الخريطة ثم العقدة الهدف.', 'Pick the source node on the graph, then the target.'),
      );
    }
  };

  const onNodeClick = (nodeId: string) => {
    if (connectMode && !readOnly) {
      if (!connectSourceId) {
        setConnectSourceId(nodeId);
        focusNode(nodeId);
        pushToast('info', pick(lang, 'تم اختيار المصدر — اختر العقدة الهدف.', 'Source selected — pick the target node.'));
        return;
      }
      if (connectSourceId === nodeId) {
        focusNode(nodeId);
        pushToast('warning', pick(lang, 'اختر عقدة مختلفة عن المصدر.', 'Pick a node different from the source.'));
        return;
      }
      focusNode(nodeId);
      setEdgeDialog({ mode: 'add', sourceId: connectSourceId, targetId: nodeId });
      return;
    }
    focusNode(nodeId);
  };

  const openNodeMenu = (nodeId: string, clientX: number, clientY: number) => {
    if (readOnly) {
      pushToast('info', pick(lang, 'العرض المدمج للقراءة فقط.', 'The merged view is read-only.'));
      return;
    }
    setCtxMenu({
      nodeId,
      x: Math.max(8, Math.min(window.innerWidth - 260, clientX)),
      y: Math.max(8, Math.min(window.innerHeight - 280, clientY)),
    });
  };

  // -------------------------------------------------------------------------
  // Mutations
  // -------------------------------------------------------------------------

  const applyTreeId = (tree: RelationTreeDto, nodeId?: string | null) => {
    setActiveTreeId(tree.treeId);
    activeTreeRef.current = tree.treeId;
    persistTreeId(tree.treeId);
    setLayoutDir(tree.layoutMode === 'horizontal' ? 'horizontal' : 'vertical');
    const next = nodeId === undefined ? selectedRef.current : nodeId;
    const valid = next && tree.nodes.some((n) => n.nodeId === next) ? next : null;
    setSelectedNodeId(valid);
    selectedRef.current = valid;
  };

  const handlePickerPick = async (file: ProjectFileEntry) => {
    if (!picker || !activeTree || !view || busy) return;
    if (picker.kind === 'relocate') {
      setBusy(true);
      try {
        await bridge.relations.relocateNode(project, activeTree.treeId, picker.nodeId, file.rel);
        setPicker(null);
        await reload({ treeId: activeTree.treeId, nodeId: picker.nodeId, applyInitial: false }, true);
        pushToast('success', pick(lang, `تم إصلاح مسار «${file.name}».`, `Relocated "${file.name}".`));
      } catch (e) {
        pushToast('error', errText(e));
      } finally {
        setBusy(false);
      }
      return;
    }

    setBusy(true);
    try {
      const updated = await bridge.relations.addNode(project, activeTree.treeId, file.rel);
      const target =
        updated.nodes.find((n) => n.relPath.toLowerCase() === file.rel.replace(/\\/g, '/').toLowerCase()) ??
        updated.nodes.find((n) => n.name === file.name) ??
        null;

      if (picker.kind === 'add-node') {
        setPicker(null);
        await reload({ treeId: activeTree.treeId, nodeId: target?.nodeId ?? null, applyInitial: false }, true);
        pushToast('success', pick(lang, `أُضيف «${file.name}» إلى الشجرة.`, `Added "${file.name}" to the tree.`));
      } else {
        const sourceId = picker.sourceId;
        setPicker(null);
        if (!target) {
          pushToast('error', pick(lang, 'تعذّر العثور على العقدة المضافة.', 'Could not find the added node.'));
          await reload({ treeId: activeTree.treeId, nodeId: sourceId, applyInitial: false }, true);
          return;
        }
        if (target.nodeId === sourceId) {
          pushToast('warning', pick(lang, 'اختر ملفًا مختلفًا عن العقدة المصدر.', 'Pick a file different from the source node.'));
          await reload({ treeId: activeTree.treeId, nodeId: sourceId, applyInitial: false }, true);
          return;
        }
        await reload({ treeId: activeTree.treeId, nodeId: target.nodeId, applyInitial: false }, true);
        setEdgeDialog({ mode: 'add', sourceId, targetId: target.nodeId });
      }
    } catch (e) {
      pushToast('error', errText(e));
    } finally {
      setBusy(false);
    }
  };

  const saveEdge = async (data: { relationType: string; note: string; reverse: boolean }) => {
    if (!edgeContext || !activeTree || busy) return;
    setBusy(true);
    try {
      if (edgeContext.mode === 'add') {
        await bridge.relations.addEdge(
          project,
          activeTree.treeId,
          edgeContext.sourceId,
          edgeContext.targetId,
          data.relationType,
          data.note || null,
        );
      } else if (edgeContext.edgeId) {
        await bridge.relations.updateEdge(
          project,
          activeTree.treeId,
          edgeContext.edgeId,
          data.relationType,
          data.note || null,
          data.reverse,
        );
      }
      setEdgeDialog(null);
      setConnectMode(false);
      setConnectSourceId(null);
      await reload(
        {
          treeId: activeTree.treeId,
          nodeId: edgeContext.mode === 'add' ? edgeContext.targetId : selectedRef.current,
          applyInitial: false,
        },
        true,
      );
      pushToast(
        'success',
        edgeContext.mode === 'add'
          ? pick(lang, 'أُنشئ الرابط بين العقدتين.', 'Relation link created.')
          : pick(lang, 'حُدّث الرابط بين العقدتين.', 'Relation link updated.'),
      );
    } catch (e) {
      pushToast('error', errText(e));
    } finally {
      setBusy(false);
    }
  };

  const deleteEdge = async () => {
    if (!edgeContext || edgeContext.mode !== 'edit' || !edgeContext.edgeId || !activeTree || busy) return;
    setBusy(true);
    try {
      await bridge.relations.deleteEdge(project, activeTree.treeId, edgeContext.edgeId);
      setEdgeDialog(null);
      await reload({ treeId: activeTree.treeId, nodeId: selectedRef.current, applyInitial: false }, true);
      pushToast('success', pick(lang, 'حُذف الرابط.', 'Relation link deleted.'));
    } catch (e) {
      pushToast('error', errText(e));
    } finally {
      setBusy(false);
    }
  };

  const setRoot = async (node: RelationNodeDto) => {
    if (!activeTree || readOnly || busy) return;
    setCtxMenu(null);
    setBusy(true);
    try {
      await bridge.relations.setRoot(project, activeTree.treeId, node.nodeId);
      await reload({ treeId: activeTree.treeId, nodeId: node.nodeId, applyInitial: false }, true);
      pushToast('success', pick(lang, `«${node.name}» أصبح جذر الشجرة.`, `"${node.name}" is now the tree root.`));
    } catch (e) {
      pushToast('error', errText(e));
    } finally {
      setBusy(false);
    }
  };

  const askDeleteNode = (node: RelationNodeDto) => {
    if (!activeTree || readOnly) return;
    setCtxMenu(null);
    setConfirm({
      title: pick(lang, 'حذف عقدة من الشجرة', 'Delete node from tree'),
      message: pick(
        lang,
        `سيُحذف «${node.name}» وكل روابطه من هذه الشجرة. الملف نفسه لن يُحذف من القرص.`,
        `"${node.name}" and all of its links will be removed from this tree. The file itself is not deleted from disk.`,
      ),
      confirmLabel: pick(lang, 'حذف العقدة', 'Delete node'),
      action: async () => {
        await bridge.relations.removeNode(project, activeTree.treeId, node.nodeId);
        const remaining = activeTree.nodes.filter((n) => n.nodeId !== node.nodeId);
        const next =
          remaining.find((n) => n.nodeId === activeTree.rootNodeId)?.nodeId ??
          remaining[0]?.nodeId ??
          null;
        await reload({ treeId: activeTree.treeId, nodeId: next, applyInitial: false }, true);
        pushToast('success', pick(lang, 'حُذفت العقدة وروابطها.', 'Node and its links deleted.'));
      },
    });
  };

  const runConfirm = async () => {
    if (!confirm || busy) return;
    setBusy(true);
    try {
      await confirm.action();
      setConfirm(null);
    } catch (e) {
      pushToast('error', errText(e));
    } finally {
      setBusy(false);
    }
  };

  const changeLayout = async (dir: LayoutDir) => {
    if (!activeTree || layoutDir === dir) return;
    const previous = layoutDir;
    setLayoutDir(dir);
    setGraphScale(1);
    if (readOnly) return;
    setBusy(true);
    try {
      await bridge.relations.updateTree(project, activeTree.treeId, { layoutMode: dir });
      await reload({ treeId: activeTree.treeId, nodeId: selectedRef.current, applyInitial: false }, true);
    } catch (e) {
      setLayoutDir(previous);
      pushToast('error', errText(e));
    } finally {
      setBusy(false);
    }
  };

  const deleteTree = (tree: RelationTreeDto) => {
    if (tree.isMerged || busy) return;
    const label = tree.name || pick(lang, 'شجرة بلا اسم', 'Untitled tree');
    setConfirm({
      title: pick(lang, 'حذف الشجرة', 'Delete relation tree'),
      message: pick(
        lang,
        `سيُحذف سجل شجرة «${label}» وجميع روابطها من قاعدة البيانات (لن تُمس الملفات على القرص).`,
        `Delete tree "${label}" and its links from the database (files on disk are never touched).`,
      ),
      confirmLabel: pick(lang, 'حذف الشجرة', 'Delete Tree'),
      action: async () => {
        setBusy(true);
        try {
          await bridge.relations.deleteTree(project, tree.treeId);
          setConfirm(null);
          const nextId = activeTreeId === tree.treeId ? ALL_TREES_ID : activeTreeId;
          await reload({ treeId: nextId, nodeId: null, applyInitial: false }, true);
          pushToast('success', pick(lang, `حُذفت شجرة «${label}».`, `Deleted tree "${label}".`));
        } catch (e) {
          pushToast('error', errText(e));
        } finally {
          setBusy(false);
        }
      },
    });
  };

  const createTree = async (name: string, description: string) => {
    if (busy) return;
    setBusy(true);
    try {
      const tree = await bridge.relations.createTree(project, name, description || null);
      setNewTreeOpen(false);
      applyTreeId(tree, null);
      await reload({ treeId: tree.treeId, nodeId: null, applyInitial: false }, true);
      pushToast('success', pick(lang, `أُنشئت شجرة «${tree.name}».`, `Created tree "${tree.name}".`));
    } catch (e) {
      pushToast('error', errText(e));
    } finally {
      setBusy(false);
    }
  };

  const importJson = async (jsonText: string) => {
    const imported = await bridge.relations.importJson(project, jsonText);
    setImportOpen(false);
    const first = imported.trees[0]?.treeId ?? ALL_TREES_ID;
    await reload({ treeId: first, nodeId: null, applyInitial: false }, true);
    pushToast(
      'success',
      pick(
        lang,
        `تم الاستيراد: ${formatInt(imported.trees.length)} شجرة في المشروع.`,
        `Imported ${formatInt(imported.trees.length)} trees into the project.`,
      ),
    );
  };

  const exportJson = async () => {
    if (!view || busy) return;
    setBusy(true);
    try {
      const treeId = activeTreeId === ALL_TREES_ID ? null : activeTreeId || null;
      const text = await bridge.relations.exportJson(project, treeId);
      const blob = new Blob([text], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${safeFileName(activeTree?.name || project)}-relations.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 2000);
      let copied = false;
      try {
        await navigator.clipboard.writeText(text);
        copied = true;
      } catch {
        // clipboard permissions are optional
      }
      pushToast(
        'success',
        copied
          ? pick(lang, 'صُدّر JSON ونُسخ إلى الحافظة.', 'JSON exported and copied to the clipboard.')
          : pick(lang, 'صُدّر ملف JSON.', 'JSON file exported.'),
      );
    } catch (e) {
      pushToast('error', errText(e));
    } finally {
      setBusy(false);
    }
  };

  const fitGraph = () => {
    const el = viewportRef.current;
    if (!el) return;
    const availW = Math.max(120, el.clientWidth - 40);
    const availH = Math.max(120, el.clientHeight - 40);
    const scale = Math.min(1, availW / geometry.width, availH / geometry.height);
    setGraphScale(Math.max(0.32, Math.round(scale * 100) / 100));
    el.scrollTo({ top: 0, left: 0, behavior: 'smooth' });
  };

  // -------------------------------------------------------------------------
  // Opening files / Explorer jump
  // -------------------------------------------------------------------------

  const openNodeFile = async (node: RelationNodeDto) => {
    if (node.missing) {
      pushToast(
        'warning',
        pick(lang, 'الملف مفقود — استخدم «إصلاح مسار الملف» من قائمة العقدة.', 'File missing — use Relocate Missing from the node menu.'),
      );
      return;
    }
    const target = node.absPath || node.filePath;
    if (!target) {
      pushToast('warning', pick(lang, 'مسار الملف غير متاح.', 'The file path is unavailable.'));
      return;
    }
    if (isArchiveFile(node.name) || isArchiveFile(target)) {
      setArchive({ path: target, name: node.name });
      return;
    }
    if (node.kind === 'CAD' || isCadFile(node.name) || isCadFile(target)) {
      try {
        await bridge.cad.openViewer(target);
        pushToast('success', pick(lang, `فُتح «${node.name}» في عارض CAD.`, `"${node.name}" opened in the CAD viewer.`));
      } catch (e) {
        pushToast('error', `${pick(lang, 'تعذّر فتح عارض CAD', 'Could not open the CAD viewer')}: ${errText(e)}`);
      }
      return;
    }
    try {
      await bridge.platform.openExternal(target);
      pushToast('info', pick(lang, `فُتح «${node.name}» في التطبيق الافتراضي.`, `"${node.name}" opened in the default app.`));
    } catch (e) {
      pushToast('error', `${pick(lang, 'تعذّر فتح الملف', 'Could not open the file')}: ${errText(e)}`);
    }
  };

  const handleExtracted = (file: ExtractedFileInfo) => {
    setArchive(null);
    if (isCadFile(file.name) || isCadFile(file.fullPath)) {
      void bridge.cad.openViewer(file.fullPath).catch((e) => {
        pushToast('error', `${pick(lang, 'تعذّر فتح عارض CAD', 'Could not open the CAD viewer')}: ${errText(e)}`);
      });
      return;
    }
    void bridge.platform.openExternal(file.fullPath).catch((e) => {
      pushToast('error', `${pick(lang, 'تعذّر فتح الملف', 'Could not open the file')}: ${errText(e)}`);
    });
  };

  const jumpToExplorer = (node: RelationNodeDto) => {
    const owner = view?.trees.find((t) => t.nodes.some((n) => n.nodeId === node.nodeId)) ?? null;
    const tree = owner ?? activeTree;
    if (onJumpRelated) {
      const rf: RelatedFile = {
        path: node.absPath || node.filePath,
        name: node.name,
        rel: node.relPath,
        relationType:
          tree?.edges.find((e) => e.sourceId === node.nodeId || e.targetId === node.nodeId)?.relationType ?? '',
        treeId: tree?.treeId ?? activeTreeId,
        treeName: tree?.name ?? '',
        direction: 'outgoing',
        exists: !node.missing,
      };
      onJumpRelated(rf);
      return;
    }
    if (!node.absPath) {
      pushToast('warning', pick(lang, 'مسار الملف غير متاح.', 'The file path is unavailable.'));
      return;
    }
    void bridge.platform.revealInFileManager(node.absPath).then(
      () =>
        pushToast(
          'info',
          pick(lang, `أُظهر «${node.name}» في مستكشف الملفات.`, `Revealed "${node.name}" in the file manager.`),
        ),
      (e) =>
        pushToast('error', `${pick(lang, 'تعذّر إظهار الملف', 'Could not reveal the file')}: ${errText(e)}`),
    );
  };

  // -------------------------------------------------------------------------
  // Render
  // -------------------------------------------------------------------------

  const counts = activeTree
    ? `${formatInt(activeTree.nodes.length)} nodes · ${formatInt(activeTree.edges.length)} links · ${formatInt(activeTree.missingCount)} missing`
    : '0 nodes · 0 links · 0 missing';
  const canMutate = Boolean(activeTree) && !readOnly && !busy;

  return (
    <div
      dir={dirFor(lang)}
      className="fixed inset-0 z-[80] flex flex-col bg-surface omarchy-grid-bg p-gutter-md gap-gutter-md overflow-hidden"
      role="dialog"
      aria-modal="true"
      aria-label={pick(lang, 'شجرة الملفات المرتبطة', 'Related Files Tree')}
    >
      {/* 1. Omarchy top bar */}
      <header className="shrink-0 rounded-md bg-surface-container border border-outline overflow-hidden">
        <div className="flex items-center justify-between px-gutter-lg py-gutter-sm gap-gutter-md flex-wrap">
          <div className="flex items-center gap-gutter-md flex-wrap">
            <div className="flex items-center gap-gutter-sm px-gutter-sm py-gutter-xs rounded-sm bg-surface-container-low border border-outline" dir="ltr">
              <RasdLogoSvg className="w-14 h-4 shrink-0" title="RASD" />
              <span className="font-mono text-mono-sm text-secondary">SYSTEM://RELATED_TREE</span>
            </div>

            <div
              role="group"
              aria-label="Workspaces"
              className="flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm bg-surface-container-low border border-outline"
              dir="ltr"
            >
              <Icon name="view_quilt" className="text-label-lg text-secondary" />
              {WORKSPACE_IDS.map((ws) => (
                <button
                  key={ws}
                  type="button"
                  onClick={() => setActiveWs(ws)}
                  aria-pressed={activeWs === ws}
                  className={
                    activeWs === ws
                      ? 'px-2 py-0.5 rounded-sm bg-primary text-on-primary font-mono text-mono-sm'
                      : 'px-2 py-0.5 rounded-sm text-on-surface-variant hover:text-on-surface font-mono text-mono-sm'
                  }
                >
                  {ws}
                </button>
              ))}
            </div>

            <button
              type="button"
              onClick={onClose}
              className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container-low border border-outline text-on-surface hover:bg-surface-container-high hover:border-secondary font-label text-label-md transition-colors"
            >
              <Icon name={lang === 'ar' ? 'arrow_forward' : 'arrow_back'} className="text-label-lg text-secondary" />
              <span>{pick(lang, 'العودة إلى المستكشف', 'Back to Explorer')}</span>
            </button>

            <span className="hidden xl:inline font-mono text-mono-sm text-on-surface-variant px-gutter-sm py-0.5 rounded-sm bg-surface border border-outline" dir="ltr">
              {project}
            </span>
          </div>

          <div className="flex items-center gap-gutter-sm">
            {readOnly ? (
              <span className="inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm bg-surface-container-low border border-warning/50 font-mono text-mono-sm text-warning">
                <Icon name="lock" className="text-label-lg" />
                READ-ONLY
              </span>
            ) : null}
            <button
              type="button"
              onClick={onClose}
              aria-label={pick(lang, 'إغلاق', 'Close')}
              className="w-7 h-7 rounded-sm bg-surface-container-high border border-outline text-on-surface-variant hover:text-error hover:border-error flex items-center justify-center"
            >
              <Icon name="close" className="text-title-md" />
            </button>
          </div>
        </div>
      </header>

      {desktopOnly ? (
        <main className="flex-1 min-h-0 flex items-center justify-center p-gutter-lg">
          <div className="max-w-lg rounded-md bg-surface-container border border-outline p-gutter-lg flex flex-col items-center text-center gap-gutter-md">
            <div className="w-14 h-14 rounded-md bg-secondary-container text-on-secondary-container flex items-center justify-center">
              <Icon name="desktop_windows" className="text-display-md" />
            </div>
            <h2 className="font-headline text-headline-sm text-on-surface">
              {pick(lang, 'شجرة الملفات المرتبطة تتطلب تطبيق راصد المكتبي', 'Related Files Tree requires the Rasd desktop runtime')}
            </h2>
            <p className="font-body text-body-md text-on-surface-variant">
              {pick(
                lang,
                'تُقرأ الأشجار والروابط والعقد من قاعدة SQLite الحقيقية عبر نواة Rust. افتح التطبيق المكتبي لعرض شجرتك الفعلية — لا تُعرض بيانات وهمية هنا.',
                'Trees, links and nodes are read from your real SQLite database by the Rust core. Open the desktop app to see your actual trees — no fabricated data is shown here.',
              )}
            </p>
            <span className="font-mono text-mono-sm text-warning">DESKTOP_ONLY</span>
          </div>
        </main>
      ) : loading && !view ? (
        <main className="flex-1 min-h-0 flex items-center justify-center p-gutter-lg">
          <div className="rounded-md bg-surface-container border border-outline px-gutter-lg py-gutter-md flex items-center gap-gutter-md">
            <Icon name="progress_activity" className="text-title-lg text-secondary animate-spin" />
            <span className="font-mono text-mono-sm text-on-surface">
              {pick(lang, 'جارٍ تحميل أشجار العلاقات…', 'Loading relation trees…')}
            </span>
          </div>
        </main>
      ) : !view ? (
        <main className="flex-1 min-h-0 flex items-center justify-center p-gutter-lg">
          <div className="max-w-lg rounded-md bg-surface-container border border-error/60 p-gutter-lg flex flex-col items-center text-center gap-gutter-md">
            <Icon name="error" className="text-display-md text-error" />
            <h2 className="font-headline text-headline-sm text-on-surface">
              {pick(lang, 'تعذّر تحميل أشجار العلاقات', 'Could not load relation trees')}
            </h2>
            <p className="font-mono text-mono-sm text-on-surface-variant break-all">{error ?? '—'}</p>
            <button
              type="button"
              onClick={() => void reload({ applyInitial: true })}
              className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors"
            >
              <Icon name="refresh" className="text-title-md" />
              <span>{pick(lang, 'إعادة المحاولة', 'Retry')}</span>
            </button>
          </div>
        </main>
      ) : (
        <main className="flex-1 min-h-0 min-w-0 grid grid-cols-1 lg:grid-cols-12 gap-gutter-md items-stretch">
          <RelationsSidebar
            lang={lang}
            view={view}
            activeTreeId={activeTreeId}
            activeTree={activeTree}
            search={search}
            selectedNodeId={selectedNodeId}
            busy={busy}
            onSearch={setSearch}
            onSelectTree={selectTree}
            onSelectNode={focusNode}
            onNewTree={() => setNewTreeOpen(true)}
            onImport={() => setImportOpen(true)}
            onDeleteTree={deleteTree}
          />

          {/* Center: graph */}
          <section
            aria-label={pick(lang, 'رسم شجرة العلاقات التفاعلي', 'Interactive relation graph')}
            className="lg:col-span-6 min-w-0 min-h-0 rounded-md bg-surface-container border border-secondary overflow-hidden flex flex-col"
          >
            <div className="px-gutter-lg py-gutter-sm bg-surface-container-low border-b border-outline flex flex-wrap items-center justify-between gap-gutter-sm">
              <div className="flex items-center gap-gutter-sm min-w-0">
                <Icon name="account_tree" className="text-title-md text-secondary shrink-0" />
                <h1 className="font-headline text-title-md text-on-surface truncate">
                  {activeTree
                    ? activeTree.isMerged
                      ? pick(lang, 'كل الأشجار', 'All Trees')
                      : activeTree.name || pick(lang, 'شجرة بلا اسم', 'Untitled tree')
                    : pick(lang, 'لا توجد شجرة', 'No tree')}
                </h1>
                {activeTree?.isMerged ? (
                  <span className="font-mono text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded-sm bg-surface border border-outline text-on-surface-variant shrink-0">
                    {pick(lang, 'قراءة فقط', 'read-only')}
                  </span>
                ) : null}
              </div>

              <div className="flex items-center gap-gutter-xs flex-wrap">
                <button
                  type="button"
                  disabled={!canMutate || !activeTree}
                  onClick={() => setPicker({ kind: 'add-node' })}
                  className="inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm bg-surface-container border border-outline text-on-surface hover:border-primary font-label text-label-sm transition-colors disabled:opacity-50"
                >
                  <Icon name="add_box" className="text-label-lg text-primary" />
                  <span>{pick(lang, 'إضافة ملف', 'Add File')}</span>
                </button>
                <button
                  type="button"
                  aria-pressed={connectMode}
                  disabled={!canMutate || !activeTree}
                  onClick={toggleConnectMode}
                  className={
                    connectMode
                      ? 'inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm bg-secondary-container border border-secondary text-on-secondary-container font-label text-label-sm transition-colors disabled:opacity-50'
                      : 'inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary font-label text-label-sm transition-colors disabled:opacity-50'
                  }
                >
                  <Icon name="link" className="text-label-lg text-secondary" />
                  <span>{pick(lang, 'ربط عقدتين', 'Connect Nodes')}</span>
                </button>
                <div
                  role="group"
                  aria-label={pick(lang, 'اتجاه التخطيط', 'Layout direction')}
                  className="inline-flex items-center p-0.5 rounded-sm bg-surface border border-outline"
                >
                  <button
                    type="button"
                    aria-pressed={layoutDir === 'vertical'}
                    onClick={() => void changeLayout('vertical')}
                    className={
                      layoutDir === 'vertical'
                        ? 'px-gutter-sm py-0.5 rounded-sm bg-secondary-container text-on-secondary-container font-label text-label-sm'
                        : 'px-gutter-sm py-0.5 rounded-sm text-on-surface-variant hover:text-on-surface font-label text-label-sm'
                    }
                  >
                    {pick(lang, 'رأسي', 'Vertical')}
                  </button>
                  <button
                    type="button"
                    aria-pressed={layoutDir === 'horizontal'}
                    onClick={() => void changeLayout('horizontal')}
                    className={
                      layoutDir === 'horizontal'
                        ? 'px-gutter-sm py-0.5 rounded-sm bg-secondary-container text-on-secondary-container font-label text-label-sm'
                        : 'px-gutter-sm py-0.5 rounded-sm text-on-surface-variant hover:text-on-surface font-label text-label-sm'
                    }
                  >
                    {pick(lang, 'أفقي', 'Horizontal')}
                  </button>
                </div>
                <button
                  type="button"
                  disabled={!activeTree || activeTree.nodes.length === 0}
                  onClick={fitGraph}
                  className="inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface font-mono text-mono-sm disabled:opacity-50"
                >
                  <Icon name="fit_screen" className="text-label-lg" />
                  <span>Fit</span>
                </button>
                <button
                  type="button"
                  disabled={busy || !view}
                  onClick={() => void exportJson()}
                  className="inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary font-label text-label-sm transition-colors disabled:opacity-50"
                >
                  <Icon name={busy ? 'progress_activity' : 'download'} className={`text-label-lg text-secondary ${busy ? 'animate-spin' : ''}`} />
                  <span>Export JSON</span>
                </button>
              </div>
            </div>

            <div
              ref={viewportRef}
              className="relative flex-1 bg-surface tree-dot-grid overflow-auto min-h-0 p-gutter-lg"
            >
              <div className="sticky top-0 z-20 inline-flex flex-wrap items-center gap-gutter-md px-gutter-md py-gutter-xs rounded-sm bg-surface-container/95 border border-outline mb-gutter-md max-w-full">
                {relationOptions.map((t) => (
                  <span key={t.key} className="inline-flex items-center gap-gutter-xs">
                    <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: t.color }} aria-hidden="true" />
                    <span className="font-label text-label-sm text-on-surface">
                      {pick(lang, t.label, t.en)}
                    </span>
                  </span>
                ))}
              </div>

              {error ? (
                <div className="sticky top-10 z-20 mb-gutter-md inline-flex items-center gap-gutter-xs rounded bg-surface-container/95 border border-error/50 px-gutter-md py-gutter-xs font-mono text-mono-sm text-error">
                  <Icon name="warning" className="text-label-lg" />
                  <span className="max-w-[28rem] truncate">{error}</span>
                  <button type="button" onClick={() => void reload(undefined, true)} className="underline hover:text-on-surface">
                    {pick(lang, 'تحديث', 'Refresh')}
                  </button>
                </div>
              ) : null}

              {activeTree && activeTree.nodes.length === 0 ? (
                <div className="min-h-96 flex items-center justify-center p-gutter-lg">
                  <div className="max-w-md rounded-md bg-surface-container border border-dashed border-outline p-gutter-lg flex flex-col items-center text-center gap-gutter-md">
                    <Icon name="hub" className="text-display-md text-on-surface-variant" />
                    <h2 className="font-headline text-title-md text-on-surface">
                      {activeTree.isMerged
                        ? pick(lang, 'لا توجد روابط بعد في هذا المشروع', 'No relations in this project yet')
                        : pick(lang, 'هذه الشجرة لا تحتوي عقدًا بعد', 'This tree has no nodes yet')}
                    </h2>
                    <p className="font-body text-body-md text-on-surface-variant">
                      {activeTree.isMerged
                        ? pick(
                            lang,
                            'أنشئ شجرة جديدة واربط ملفاتك، أو استورد شجرة JSON محفوظة. ستظهر هنا الأشجار المدمجة للقراءة فقط.',
                            'Create a new tree and link your files, or import a saved JSON tree. The merged read-only view will appear here.',
                          )
                        : pick(
                            lang,
                            'أضف أول ملف ثم استخدم «ربط عقدتين» أو قائمة العقدة لإنشاء العلاقات.',
                            'Add the first file, then use Connect Nodes or the node menu to create relations.',
                          )}
                    </p>
                    <div className="flex items-center gap-gutter-sm flex-wrap justify-center">
                      {!activeTree.isMerged ? (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => setPicker({ kind: 'add-node' })}
                          className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container disabled:opacity-50"
                        >
                          <Icon name="add_box" className="text-label-lg" />
                          <span>{pick(lang, 'إضافة أول ملف', 'Add first file')}</span>
                        </button>
                      ) : null}
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setNewTreeOpen(true)}
                        className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md disabled:opacity-50"
                      >
                        <Icon name="account_tree" className="text-label-lg text-secondary" />
                        <span>{pick(lang, 'شجرة جديدة', 'New tree')}</span>
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setImportOpen(true)}
                        className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md disabled:opacity-50"
                      >
                        <Icon name="upload_file" className="text-label-lg text-secondary" />
                        <span>Import JSON</span>
                      </button>
                    </div>
                  </div>
                </div>
              ) : (
                <div
                  className="relative"
                  style={{ width: geometry.width * graphScale, height: geometry.height * graphScale }}
                >
                  <div
                    className="relative"
                    style={{
                      width: geometry.width,
                      height: geometry.height,
                      transform: `scale(${graphScale})`,
                      transformOrigin: 'top left',
                    }}
                    dir="ltr"
                  >
                    <svg
                      width={geometry.width}
                      height={geometry.height}
                      viewBox={`0 0 ${geometry.width} ${geometry.height}`}
                      className="absolute inset-0"
                      aria-hidden="true"
                    >
                      <defs>
                        {relationOptions.map((t) => (
                          <marker
                            key={t.key}
                            id={`arrow-${t.key}`}
                            markerWidth="8"
                            markerHeight="8"
                            refX="7"
                            refY="4"
                            orient="auto"
                          >
                            <path d="M0,1 L7,4 L0,7 Z" fill={t.color} />
                          </marker>
                        ))}
                      </defs>
                      {edgePaths.map(({ edge, geo, meta }) => {
                        const highlighted =
                          !selectedNodeId || edge.sourceId === selectedNodeId || edge.targetId === selectedNodeId;
                        const marker = relationOptions.some((t) => t.key === meta.key) ? meta.key : 'related';
                        return (
                          <g key={edge.edgeId}>
                            <path
                              d={geo.d}
                              fill="none"
                              stroke="transparent"
                              strokeWidth={14}
                              style={{ cursor: readOnly ? 'default' : 'pointer' }}
                              onClick={() => {
                                if (readOnly) {
                                  pushToast('info', pick(lang, 'العرض المدمج للقراءة فقط.', 'The merged view is read-only.'));
                                  return;
                                }
                                setEdgeDialog({ mode: 'edit', edgeId: edge.edgeId });
                              }}
                            >
                              <title>
                                {pick(lang, meta.label, meta.en)}
                                {edge.note ? ` — ${edge.note}` : ''}
                              </title>
                            </path>
                            <path
                              d={geo.d}
                              fill="none"
                              stroke={meta.color}
                              strokeWidth={highlighted ? 2.2 : 1.4}
                              strokeOpacity={highlighted ? 0.95 : 0.25}
                              markerEnd={`url(#arrow-${marker})`}
                              pointerEvents="none"
                            />
                          </g>
                        );
                      })}
                    </svg>

                    <div className="absolute inset-0 z-10">
                      {activeTree?.nodes.map((node) => {
                        const pos = geometry.positions[node.nodeId];
                        if (!pos) return null;
                        const isSelected = node.nodeId === selectedNodeId;
                        const isConnected = connectedNodeIds.has(node.nodeId);
                        const isSource = connectMode && connectSourceId === node.nodeId;
                        const isRoot = activeTree.rootNodeId === node.nodeId;
                        const color = kindColor(node.kind);
                        return (
                          <div
                            key={node.nodeId}
                            data-node-id={node.nodeId}
                            role="button"
                            tabIndex={0}
                            title={node.name}
                            onClick={() => onNodeClick(node.nodeId)}
                            onDoubleClick={() => void openNodeFile(node)}
                            onContextMenu={(e) => {
                              e.preventDefault();
                              e.stopPropagation();
                              openNodeMenu(node.nodeId, e.clientX, e.clientY);
                            }}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault();
                                onNodeClick(node.nodeId);
                              }
                            }}
                            className={[
                              'absolute rounded-md p-gutter-sm flex flex-col justify-between cursor-pointer transition-colors border overflow-hidden',
                              isSelected
                                ? 'bg-surface-container-high border-secondary shadow-lg'
                                : isConnected
                                  ? 'bg-surface-container border-outline-variant hover:border-secondary'
                                  : node.missing
                                    ? 'bg-surface-container-low border-error border-dashed'
                                    : 'bg-surface-container-low border-outline hover:border-secondary',
                            ].join(' ')}
                            style={{ left: pos.x, top: pos.y, width: pos.w, height: pos.h }}
                          >
                            <div className="flex items-center justify-between gap-gutter-xs">
                              <span className="font-mono text-mono-sm shrink-0" style={{ color }}>
                                {node.kind}
                              </span>
                              <div className="flex items-center gap-gutter-xs shrink-0">
                                {isSource ? (
                                  <span className="font-label text-[10px] px-1 rounded-sm bg-secondary-container text-on-secondary-container">
                                    {pick(lang, 'المصدر', 'source')}
                                  </span>
                                ) : null}
                                {node.missing ? (
                                  <span className="font-label text-label-sm text-error">{pick(lang, 'مفقود', 'missing')}</span>
                                ) : null}
                                {isRoot ? <Icon name="star" className="text-label-md text-warning" filled /> : null}
                                {!readOnly ? (
                                  <button
                                    type="button"
                                    aria-label={pick(lang, 'قائمة العقدة', 'Node menu')}
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
                                      openNodeMenu(node.nodeId, r.right, r.bottom);
                                    }}
                                    className="w-5 h-5 rounded-sm text-on-surface-variant hover:text-on-surface hover:bg-surface-container-highest flex items-center justify-center"
                                  >
                                    <Icon name="more_vert" className="text-label-md" />
                                  </button>
                                ) : null}
                              </div>
                            </div>
                            <span className="font-mono text-mono-sm text-on-surface truncate" dir="ltr">
                              {node.name}
                            </span>
                            <div className="flex items-center justify-between text-on-surface-variant">
                              <span className="font-mono text-mono-sm tabular-nums" dir="ltr">
                                {node.inCount} ← | → {node.outCount}
                              </span>
                              <span
                                className={`w-2 h-2 rounded-full ${node.missing ? 'bg-error' : 'bg-primary'}`}
                                aria-hidden="true"
                              />
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                </div>
              )}
            </div>

            <div className="px-gutter-lg py-gutter-xs bg-surface-container-low border-t border-outline flex flex-wrap items-center justify-between gap-gutter-sm">
              <span className="font-mono text-mono-sm text-on-surface-variant tabular-nums" dir="ltr">
                {counts}
              </span>
              <span className="font-label text-label-sm text-secondary">
                {pick(
                  lang,
                  'انقر على عقدة لتمييز روابطها · انقر على سهم لتعديل العلاقة · انقر مزدوجًا لفتح الملف',
                  'Click a node to highlight its links · click an arrow to edit · double-click to open the file',
                )}
              </span>
            </div>
          </section>

          <RelationsInspector
            lang={lang}
            tree={activeTree}
            selectedNode={selectedNode}
            relationTypes={view.relationTypes}
            readOnly={readOnly}
            onSelectNode={focusNode}
            onEditEdge={(edgeId) => {
              if (readOnly) return;
              setEdgeDialog({ mode: 'edit', edgeId });
            }}
            onJumpToExplorer={jumpToExplorer}
          />
        </main>
      )}

      {/* Node context menu */}
      {ctxMenu && ctxNode ? (
        <div
          role="menu"
          className="fixed z-[95] w-64 rounded-md bg-surface-container border border-secondary shadow-2xl py-gutter-xs overflow-hidden"
          style={{ left: ctxMenu.x, top: ctxMenu.y }}
          onClick={(e) => e.stopPropagation()}
        >
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setCtxMenu(null);
              setPicker({ kind: 'linked', sourceId: ctxNode.nodeId });
            }}
            className="w-full px-gutter-md py-gutter-xs flex items-center gap-gutter-sm text-on-surface hover:bg-surface-container-high font-label text-label-md text-start disabled:opacity-50"
          >
            <Icon name="add_link" className="text-label-lg text-primary" />
            <span>{pick(lang, 'إضافة ملف مرتبط جديد', 'Add Linked File')}</span>
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setCtxMenu(null);
              setConnectMode(true);
              setConnectSourceId(ctxNode.nodeId);
              pushToast('info', pick(lang, 'اختر العقدة الهدف على الخريطة.', 'Pick the target node on the graph.'));
            }}
            className="w-full px-gutter-md py-gutter-xs flex items-center gap-gutter-sm text-on-surface hover:bg-surface-container-high font-label text-label-md text-start disabled:opacity-50"
          >
            <Icon name="link" className="text-label-lg text-secondary" />
            <span>{pick(lang, 'ربط بعقدة موجودة', 'Connect Existing')}</span>
          </button>
          <button
            type="button"
            disabled={busy || activeTree?.rootNodeId === ctxNode.nodeId}
            onClick={() => void setRoot(ctxNode)}
            className="w-full px-gutter-md py-gutter-xs flex items-center gap-gutter-sm text-on-surface hover:bg-surface-container-high font-label text-label-md text-start disabled:opacity-40"
          >
            <Icon name="star" className="text-label-lg text-warning" />
            <span>{pick(lang, 'تعيين كجذر للشجرة', 'Set as Root')}</span>
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setCtxMenu(null);
              setPicker({ kind: 'relocate', nodeId: ctxNode.nodeId });
            }}
            className="w-full px-gutter-md py-gutter-xs flex items-center gap-gutter-sm text-on-surface hover:bg-surface-container-high font-label text-label-md text-start disabled:opacity-50"
          >
            <Icon name="sync" className="text-label-lg text-on-surface-variant" />
            <span>{pick(lang, 'إصلاح مسار الملف…', 'Relocate Missing…')}</span>
          </button>
          <div className="my-gutter-xs border-t border-outline" />
          <button
            type="button"
            disabled={busy}
            onClick={() => askDeleteNode(ctxNode)}
            className="w-full px-gutter-md py-gutter-xs flex items-center gap-gutter-sm text-error hover:bg-surface-container-high font-label text-label-md text-start disabled:opacity-50"
          >
            <Icon name="delete" className="text-label-lg" />
            <span>{pick(lang, 'حذف العقدة من الشجرة', 'Delete Node')}</span>
          </button>
        </div>
      ) : null}

      {/* Dialogs */}
      <FilePickerDialog
        open={Boolean(picker)}
        lang={lang}
        title={
          picker?.kind === 'relocate'
            ? pick(lang, 'إصلاح مسار ملف مفقود', 'Relocate missing file')
            : picker?.kind === 'linked'
              ? pick(lang, 'ربط ملف موجود بالعقدة', 'Link an existing file')
              : pick(lang, 'إضافة ملف إلى الشجرة', 'Add a file to the tree')
        }
        subtitle={
          picker?.kind === 'relocate'
            ? pickerNode?.name
            : picker?.kind === 'linked'
              ? linkedSource?.name
              : activeTree?.name
        }
        icon={picker?.kind === 'relocate' ? 'sync' : picker?.kind === 'linked' ? 'add_link' : 'add_box'}
        files={projectFiles ?? []}
        loading={filesLoading}
        busy={busy}
        existingRels={existingRels}
        hideExisting={picker?.kind === 'add-node'}
        emptyHint={
          filesError
            ? filesError
            : picker?.kind === 'add-node'
              ? pick(lang, 'كل ملفات المشروع موجودة في الشجرة بالفعل.', 'Every project file is already in this tree.')
              : undefined
        }
        onPick={(file) => {
          void handlePickerPick(file);
        }}
        onClose={() => {
          if (!busy) setPicker(null);
        }}
      />

      <EdgeDialog
        open={Boolean(edgeContext)}
        mode={edgeContext?.mode ?? 'add'}
        lang={lang}
        sourceName={edgeContext?.sourceName ?? ''}
        targetName={edgeContext?.targetName ?? ''}
        options={relationOptions}
        initialTypeLabel={edgeContext?.initialTypeLabel ?? defaultRelationType}
        initialNote={edgeContext?.initialNote ?? ''}
        busy={busy}
        onSave={(data) => {
          void saveEdge(data);
        }}
        onDelete={edgeContext?.mode === 'edit' ? () => void deleteEdge() : undefined}
        onClose={() => {
          if (busy) return;
          setEdgeDialog(null);
          setConnectMode(false);
          setConnectSourceId(null);
        }}
      />

      <NewTreeDialog
        open={newTreeOpen}
        lang={lang}
        busy={busy}
        onSave={(name, description) => void createTree(name, description)}
        onClose={() => {
          if (!busy) setNewTreeOpen(false);
        }}
      />

      <ImportJsonDialog
        open={importOpen}
        lang={lang}
        onImport={importJson}
        onClose={() => {
          if (!busy) setImportOpen(false);
        }}
      />

      <ConfirmDialog
        open={Boolean(confirm)}
        lang={lang}
        title={confirm?.title ?? ''}
        message={confirm?.message ?? ''}
        confirmLabel={confirm?.confirmLabel}
        busy={busy}
        onConfirm={() => void runConfirm()}
        onClose={() => {
          if (!busy) setConfirm(null);
        }}
      />

      {archive ? (
        <ArchiveBrowserModal
          project={project}
          archivePath={archive.path}
          archiveName={archive.name}
          onClose={() => setArchive(null)}
          onOpenExtracted={handleExtracted}
        />
      ) : null}
    </div>
  );
}
