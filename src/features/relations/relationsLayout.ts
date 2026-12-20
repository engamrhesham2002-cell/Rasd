// Pure layout + geometry helpers for the Related Files dependency graph.
// Deterministic level-based placement identical to the Stitch reference:
// vertical: levels stacked in rows (card 172x80, gapX 16, gapY 68); horizontal:
// levels as columns (gapX 84, gapY 28). Stored node x/y (when both present)
// override the computed position.

import type {
  RelationEdgeDto,
  RelationNodeDto,
  RelationTreeDto,
  RelationTypeMeta,
} from '../../lib/types';

export type LayoutDir = 'vertical' | 'horizontal';

export interface NodePos {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface GraphGeometry {
  positions: Record<string, NodePos>;
  width: number;
  height: number;
}

export const CARD_W = 172;
export const CARD_H = 80;

function hasStoredPos(n: RelationNodeDto): n is RelationNodeDto & { x: number; y: number } {
  return typeof n.x === 'number' && typeof n.y === 'number' && Number.isFinite(n.x) && Number.isFinite(n.y);
}

export function computeGraphGeometry(tree: RelationTreeDto, dir: LayoutDir): GraphGeometry {
  const byLevel = new Map<number, RelationNodeDto[]>();
  const custom: RelationNodeDto[] = [];
  for (const n of tree.nodes) {
    if (hasStoredPos(n)) {
      custom.push(n);
      continue;
    }
    const lvl = Number.isFinite(n.level) ? n.level : 0;
    const row = byLevel.get(lvl);
    if (row) row.push(n);
    else byLevel.set(lvl, [n]);
  }
  const levels = [...byLevel.keys()].sort((a, b) => a - b);
  const positions: Record<string, NodePos> = {};
  let width = 0;
  let height = 0;

  if (dir === 'vertical') {
    const gapX = 16;
    const gapY = 68;
    let maxRowW = 560;
    for (const lvl of levels) {
      const count = byLevel.get(lvl)?.length ?? 0;
      maxRowW = Math.max(maxRowW, count * CARD_W + Math.max(0, count - 1) * gapX + 40);
    }
    levels.forEach((lvl, li) => {
      const row = byLevel.get(lvl) ?? [];
      const rowW = row.length * CARD_W + Math.max(0, row.length - 1) * gapX;
      const startX = Math.max(20, (maxRowW - rowW) / 2);
      const y = 20 + li * (CARD_H + gapY);
      row.forEach((n, idx) => {
        positions[n.nodeId] = { x: startX + idx * (CARD_W + gapX), y, w: CARD_W, h: CARD_H };
      });
    });
    width = maxRowW;
    height = Math.max(440, levels.length * (CARD_H + gapY) + 40);
  } else {
    const gapX = 84;
    const gapY = 28;
    let maxColH = 440;
    for (const lvl of levels) {
      const count = byLevel.get(lvl)?.length ?? 0;
      maxColH = Math.max(maxColH, count * CARD_H + Math.max(0, count - 1) * gapY + 40);
    }
    levels.forEach((lvl, li) => {
      const col = byLevel.get(lvl) ?? [];
      const colH = col.length * CARD_H + Math.max(0, col.length - 1) * gapY;
      const startY = Math.max(20, (maxColH - colH) / 2);
      const x = 20 + li * (CARD_W + gapX);
      col.forEach((n, idx) => {
        positions[n.nodeId] = { x, y: startY + idx * (CARD_H + gapY), w: CARD_W, h: CARD_H };
      });
    });
    width = Math.max(720, levels.length * (CARD_W + gapX) + 40);
    height = maxColH;
  }

  for (const n of custom) {
    const x = n.x as number;
    const y = n.y as number;
    positions[n.nodeId] = { x, y, w: CARD_W, h: CARD_H };
    width = Math.max(width, x + CARD_W + 40);
    height = Math.max(height, y + CARD_H + 40);
  }

  return { positions, width: Math.max(320, width), height: Math.max(240, height) };
}

export interface EdgeGeometry {
  d: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

/** Cubic bezier path between two cards (vertical: bottom -> top, horizontal: right -> left). */
export function computeEdgeGeometry(
  edge: RelationEdgeDto,
  positions: Record<string, NodePos>,
  dir: LayoutDir,
): EdgeGeometry | null {
  const p1 = positions[edge.sourceId];
  const p2 = positions[edge.targetId];
  if (!p1 || !p2) return null;
  if (dir === 'vertical') {
    // Loop back when source and target sit on the same row.
    if (Math.abs(p1.y - p2.y) < 1) {
      const down = p1.y <= p2.y;
      const x1 = p1.x + p1.w * 0.75;
      const y1 = down ? p1.y + p1.h : p1.y;
      const x2 = p2.x + p2.w * 0.75;
      const y2 = down ? p2.y + p2.h : p2.y;
      const off = 46 + Math.min(90, Math.abs(x2 - x1) * 0.25);
      const s = down ? 1 : -1;
      return {
        d: `M ${x1} ${y1} C ${x1 + 22} ${y1 + s * off}, ${x2 - 22} ${y2 + s * off}, ${x2} ${y2}`,
        x1,
        y1,
        x2,
        y2,
      };
    }
    const x1 = p1.x + p1.w / 2;
    const y1 = p1.y + p1.h;
    const x2 = p2.x + p2.w / 2;
    const y2 = p2.y;
    const midY = (y1 + y2) / 2;
    return { d: `M ${x1} ${y1} C ${x1} ${midY}, ${x2} ${midY}, ${x2} ${y2}`, x1, y1, x2, y2 };
  }
  if (Math.abs(p1.x - p2.x) < 1) {
    const right = p1.x <= p2.x;
    const x1 = right ? p1.x + p1.w : p1.x;
    const y1 = p1.y + p1.h * 0.75;
    const x2 = right ? p2.x + p2.w : p2.x;
    const y2 = p2.y + p2.h * 0.75;
    const off = 46 + Math.min(90, Math.abs(y2 - y1) * 0.25);
    const s = right ? 1 : -1;
    return {
      d: `M ${x1} ${y1} C ${x1 + s * off} ${y1 + 22}, ${x2 + s * off} ${y2 - 22}, ${x2} ${y2}`,
      x1,
      y1,
      x2,
      y2,
    };
  }
  const x1 = p1.x + p1.w;
  const y1 = p1.y + p1.h / 2;
  const x2 = p2.x;
  const y2 = p2.y + p2.h / 2;
  const midX = (x1 + x2) / 2;
  return { d: `M ${x1} ${y1} C ${midX} ${y1}, ${midX} ${y2}, ${x2} ${y2}`, x1, y1, x2, y2 };
}

export interface ResolvedRelationMeta {
  key: string;
  label: string;
  en: string;
  color: string;
}

const FALLBACK_LABELS: Record<string, { ar: string; en: string; color: string }> = {
  related: { ar: 'مرتبط بـ', en: 'Related to', color: '#06B6D4' },
  updates: { ar: 'يحدّث', en: 'Updates', color: '#38BDF8' },
  based_on: { ar: 'مبني على', en: 'Based on', color: '#A78BFA' },
  attached_with: { ar: 'مرفق مع', en: 'Attached with', color: '#94A3B8' },
  depends_on: { ar: 'يعتمد على', en: 'Depends on', color: '#F59E0B' },
  review_of: { ar: 'مراجعة لـ', en: 'Review of', color: '#F472B6' },
  extracted_from: { ar: 'مستخرج من', en: 'Extracted from', color: '#10B981' },
};

const KEY_EN: Record<string, string> = {
  related: 'Related to',
  updates: 'Updates',
  based_on: 'Based on',
  attached_with: 'Attached with',
  depends_on: 'Depends on',
  review_of: 'Review of',
  extracted_from: 'Extracted from',
};

const KEY_AR: Record<string, string> = {
  related: 'مرتبط بـ',
  updates: 'يحدّث',
  based_on: 'مبني على',
  attached_with: 'مرفق مع',
  depends_on: 'يعتمد على',
  review_of: 'مراجعة لـ',
  extracted_from: 'مستخرج من',
};

/** Stable English label for a relation type key. */
export function typeEn(key: string): string {
  return KEY_EN[key] ?? 'Related to';
}

/** Arabic label for a relation type key (bilingual label builder). */
export function typeAr(key: string): string {
  return KEY_AR[key] ?? 'مرتبط بـ';
}

/** Localizes a stored relation type label (Arabic or key) into the active UI language. */
export function localizeRelationType(raw: string | null | undefined, lang: 'ar' | 'en'): string {
  const value = (raw ?? '').trim();
  if (!value) return lang === 'ar' ? KEY_AR.related : KEY_EN.related;
  const lower = value.toLowerCase();
  for (const [key, ar] of Object.entries(KEY_AR)) {
    const en = KEY_EN[key] ?? value;
    if (lower === key || value === ar || lower === en.toLowerCase()) {
      return lang === 'ar' ? ar : en;
    }
  }
  return value;
}

export function relationMetaForEdge(
  edge: RelationEdgeDto,
  catalog: RelationTypeMeta[],
): ResolvedRelationMeta {
  const hit =
    catalog.find((t) => t.key === edge.typeKey) ??
    catalog.find((t) => t.label === edge.relationType) ??
    catalog.find((t) => t.key === edge.typeKey);
  const key = hit?.key ?? edge.typeKey ?? 'related';
  const fallback = FALLBACK_LABELS[key] ?? FALLBACK_LABELS.related;
  return {
    key,
    label: hit?.label || edge.relationType || fallback.ar,
    en: KEY_EN[key] ?? fallback.en,
    color: hit?.color || edge.typeColor || fallback.color,
  };
}

/** Relation type options for the Edit Relation modal (Arabic canonical labels). */
export function typeOptions(catalog: RelationTypeMeta[]): Array<{ key: string; label: string; en: string; color: string }> {
  const list = catalog.length > 0
    ? catalog.map((t) => ({
        key: t.key,
        label: t.label,
        en: KEY_EN[t.key] ?? t.label,
        color: t.color,
      }))
    : Object.entries(FALLBACK_LABELS).map(([key, v]) => ({ key, label: v.ar, en: v.en, color: v.color }));
  // Dedupe by key while keeping backend order.
  const seen = new Set<string>();
  return list.filter((t) => {
    if (seen.has(t.key)) return false;
    seen.add(t.key);
    return true;
  });
}

const KIND_COLORS: Record<string, string> = {
  CAD: '#06B6D4',
  Excel: '#10B981',
  PDF: '#F59E0B',
  Word: '#38BDF8',
  Image: '#A78BFA',
  Other: '#94A3B8',
};

export function kindColor(kind: string): string {
  return KIND_COLORS[kind] ?? KIND_COLORS.Other;
}

export function kindIcon(kind: string): string {
  switch (kind) {
    case 'CAD':
      return 'design_services';
    case 'Excel':
      return 'table_chart';
    case 'PDF':
      return 'picture_as_pdf';
    case 'Word':
      return 'description';
    case 'Image':
      return 'image';
    default:
      return 'insert_drive_file';
  }
}

const CAD_EXT = new Set(['dwg', 'dxf', 'dgn']);
const ARCHIVE_EXT = new Set(['zip', 'rar', '7z', 'tar', 'gz', 'tgz', 'bz2', 'xz']);

export function extOf(nameOrPath: string): string {
  const base = nameOrPath.replace(/\\/g, '/').split('/').pop() ?? nameOrPath;
  const i = base.lastIndexOf('.');
  return i >= 0 ? base.slice(i + 1).toLowerCase() : '';
}

export function isCadFile(nameOrPath: string): boolean {
  return CAD_EXT.has(extOf(nameOrPath));
}

export function isArchiveFile(nameOrPath: string): boolean {
  return ARCHIVE_EXT.has(extOf(nameOrPath));
}

export function normalizeSlashes(p: string): string {
  return (p || '').replace(/\\/g, '/').replace(/\/+/g, '/').trim();
}

/** Matches a node (rel / abs / file path) against a requested path from the Explorer. */
export function nodeMatchesPath(node: RelationNodeDto, wanted: string): boolean {
  const w = normalizeSlashes(wanted).toLowerCase();
  if (!w) return false;
  const candidates = [node.filePath, node.relPath, node.absPath].map((p) => normalizeSlashes(p).toLowerCase()).filter(Boolean);
  return candidates.some((c) => c === w || c.endsWith(`/${w}`) || w.endsWith(`/${c}`));
}

/** Finds the first tree containing a node that matches `wanted`, or null. */
export function treeContainingPath(trees: RelationTreeDto[], wanted: string): string | null {
  if (!wanted) return null;
  for (const t of trees) {
    if (t.nodes.some((n) => nodeMatchesPath(n, wanted))) return t.treeId;
  }
  return null;
}
