// 60 fps Canvas 2D renderer for the decoded `RASD` viewport frame plus vector
// markup overlays (distance / area / polygon / revision cloud / note).
// Coordinates in frames and markups are world units; `CadCamera` maps them to
// CSS pixels with Y pointing up in world space and down on screen.

import type { CadMarkup, CadPoint, Lang } from '../../lib/types';
import type { CadBlockHighlightDto, CadSpaceImageDto } from './cadQsTypes';
import {
  packedRgb,
  type CadFrame,
  type CadPolylinePrim,
  type CadShapePrim,
  type CadTextPrim,
  type CadPointPrim,
} from './cadBuffer';
import {
  formatArea,
  formatLength,
  measureDistance,
  measurePolygonArea,
  polygonCentroid,
} from './cadFormat';

export type CadBackground = 'dark' | 'light' | 'blueprint';

export interface CadCamera {
  cx: number;
  cy: number;
  /** CSS pixels per drawing unit */
  scale: number;
}

export interface CadViewportSize {
  width: number;
  height: number;
}

export interface CadDrawOptions {
  background: CadBackground | string;
  monochrome: boolean;
  showText: boolean;
}

export interface CadScreenPoint {
  x: number;
  y: number;
}

export interface CadPreview {
  /** `distance` | `area` | `polygon` | `cloud` | `note` */
  kind: string;
  points: CadPoint[];
  cursor?: CadPoint | null;
  label?: string;
}

export interface CadWorldRect {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

export interface CadOverlay {
  markups: CadMarkup[];
  activeSpace: string;
  selectedMarkupId?: string | null;
  lang: Lang;
  unitLabel: string;
  unitScale: number;
  preview?: CadPreview | null;
  snap?: CadPoint | null;
  /** `endpoint` | `midpoint` | `center` */
  snapKind?: string | null;
  /** Drag-select rectangle in world coordinates (area / cloud tools). */
  marquee?: CadWorldRect | null;
  /** Selected or in-progress Window-Crop export rectangle in world coordinates. */
  cropRect?: CadWorldRect | null;
  /** Zoom-window rectangle in CSS pixels. */
  zoomRect?: { x0: number; y0: number; x1: number; y1: number } | null;
  /** Highlighted block instances from Select Similar / QS inspection. */
  selectedBlocks?: CadBlockHighlightDto[] | null;
  /** Focused index within `selectedBlocks` (drawn with target pulse). */
  focusedBlockIndex?: number;
}

export interface LoadedCadRasterImage {
  meta: CadSpaceImageDto;
  image: HTMLImageElement;
}

export const CAD_BG_HEX: Record<CadBackground, string> = {
  dark: '#0B0F14',
  light: '#F8FAFC',
  blueprint: '#0A2442',
};

interface BackgroundPalette {
  fill: string;
  gridMinor: string;
  gridMajor: string;
  gridAxis: string;
  pillBg: string;
  pillBorder: string;
  pillText: string;
  overlay: {
    distance: string;
    area: string;
    cloud: string;
    note: string;
    snap: string;
    marquee: string;
    zoom: string;
  };
}

const PALETTES: Record<CadBackground, BackgroundPalette> = {
  dark: {
    fill: CAD_BG_HEX.dark,
    gridMinor: 'rgba(148, 163, 184, 0.075)',
    gridMajor: 'rgba(148, 163, 184, 0.16)',
    gridAxis: 'rgba(56, 189, 248, 0.24)',
    pillBg: 'rgba(15, 23, 42, 0.92)',
    pillBorder: 'rgba(148, 163, 184, 0.38)',
    pillText: '#F8FAFC',
    overlay: {
      distance: '#38BDF8',
      area: '#34D399',
      cloud: '#FBBF24',
      note: '#C4B5FD',
      snap: '#F59E0B',
      marquee: '#22D3EE',
      zoom: '#22D3EE',
    },
  },
  light: {
    fill: CAD_BG_HEX.light,
    gridMinor: 'rgba(15, 23, 42, 0.055)',
    gridMajor: 'rgba(15, 23, 42, 0.12)',
    gridAxis: 'rgba(3, 105, 161, 0.22)',
    pillBg: 'rgba(255, 255, 255, 0.95)',
    pillBorder: 'rgba(15, 23, 42, 0.22)',
    pillText: '#0F172A',
    overlay: {
      distance: '#0369A1',
      area: '#047857',
      cloud: '#B45309',
      note: '#6D28D9',
      snap: '#B45309',
      marquee: '#0369A1',
      zoom: '#0369A1',
    },
  },
  blueprint: {
    fill: CAD_BG_HEX.blueprint,
    gridMinor: 'rgba(191, 219, 254, 0.08)',
    gridMajor: 'rgba(191, 219, 254, 0.17)',
    gridAxis: 'rgba(103, 232, 249, 0.26)',
    pillBg: 'rgba(6, 24, 46, 0.93)',
    pillBorder: 'rgba(147, 197, 253, 0.42)',
    pillText: '#EFF6FF',
    overlay: {
      distance: '#7DD3FC',
      area: '#86EFAC',
      cloud: '#FDE68A',
      note: '#DDD6FE',
      snap: '#FDE68A',
      marquee: '#67E8F9',
      zoom: '#67E8F9',
    },
  },
};

export function normalizeBackground(raw: string): CadBackground {
  const key = raw.trim().toLowerCase();
  if (key === 'light' || key === 'white') return 'light';
  if (key === 'blueprint' || key === 'blue') return 'blueprint';
  return 'dark';
}

export function cssColor(rgb: [number, number, number], alpha = 1): string {
  if (alpha >= 1) return `rgb(${rgb[0]}, ${rgb[1]}, ${rgb[2]})`;
  return `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${alpha})`;
}

/**
 * Mirrors the backend export palette adaptation so the live canvas matches
 * PDF/PNG output on dark, light and blueprint sheets.
 */
export function adaptCadColor(
  rgb: [number, number, number],
  background: CadBackground,
  monochrome: boolean,
): [number, number, number] {
  if (monochrome) {
    return background === 'light' ? [15, 23, 42] : [238, 241, 248];
  }
  const lum = (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]) / 255;
  if (background === 'light' && lum > 0.8) return [30, 41, 59];
  if ((background === 'dark' || background === 'blueprint') && lum < 0.08) return [238, 241, 248];
  return rgb;
}

export function worldToScreen(
  camera: CadCamera,
  x: number,
  y: number,
  size: CadViewportSize,
): CadScreenPoint {
  return {
    x: size.width / 2 + (x - camera.cx) * camera.scale,
    y: size.height / 2 - (y - camera.cy) * camera.scale,
  };
}

export function screenToWorld(
  camera: CadCamera,
  sx: number,
  sy: number,
  size: CadViewportSize,
): CadPoint {
  return [
    camera.cx + (sx - size.width / 2) / camera.scale,
    camera.cy - (sy - size.height / 2) / camera.scale,
  ];
}

// ---------------------------------------------------------------------------
// Grid
// ---------------------------------------------------------------------------

function gridStepFor(scale: number): number {
  const target = 64 / Math.max(scale, 1e-12);
  const exponent = Math.floor(Math.log10(target));
  const base = 10 ** exponent;
  const fraction = target / base;
  const mult = fraction <= 1.5 ? 1 : fraction <= 3.5 ? 2 : fraction <= 7.5 ? 5 : 10;
  return mult * base;
}

function drawGrid(
  ctx: CanvasRenderingContext2D,
  camera: CadCamera,
  width: number,
  height: number,
  palette: BackgroundPalette,
): void {
  if (!(camera.scale > 0) || !Number.isFinite(camera.scale)) return;
  const step = gridStepFor(camera.scale);
  if (!(step > 0) || !Number.isFinite(step)) return;
  const left = camera.cx - width / 2 / camera.scale;
  const right = camera.cx + width / 2 / camera.scale;
  const bottom = camera.cy - height / 2 / camera.scale;
  const top = camera.cy + height / 2 / camera.scale;

  const i0 = Math.floor(left / step) - 1;
  const i1 = Math.ceil(right / step) + 1;
  const j0 = Math.floor(bottom / step) - 1;
  const j1 = Math.ceil(top / step) + 1;
  if (![i0, i1, j0, j1].every((n) => Number.isFinite(n))) return;
  if (i1 - i0 > 600 || j1 - j0 > 600) return;

  ctx.lineWidth = 1;
  const drawSet = (major: boolean): void => {
    ctx.beginPath();
    for (let i = i0; i <= i1; i += 1) {
      if ((i % 5 === 0) !== major || i === 0) continue;
      const sx = Math.round(width / 2 + (i * step - camera.cx) * camera.scale) + 0.5;
      ctx.moveTo(sx, 0);
      ctx.lineTo(sx, height);
    }
    for (let j = j0; j <= j1; j += 1) {
      if ((j % 5 === 0) !== major || j === 0) continue;
      const sy = Math.round(height / 2 - (j * step - camera.cy) * camera.scale) + 0.5;
      ctx.moveTo(0, sy);
      ctx.lineTo(width, sy);
    }
    ctx.strokeStyle = major ? palette.gridMajor : palette.gridMinor;
    ctx.stroke();
  };
  drawSet(false);
  drawSet(true);

  // Origin axes.
  ctx.beginPath();
  const ox = Math.round(width / 2 - camera.cx * camera.scale) + 0.5;
  const oy = Math.round(height / 2 + camera.cy * camera.scale) + 0.5;
  if (ox >= 0 && ox <= width) {
    ctx.moveTo(ox, 0);
    ctx.lineTo(ox, height);
  }
  if (oy >= 0 && oy <= height) {
    ctx.moveTo(0, oy);
    ctx.lineTo(width, oy);
  }
  ctx.strokeStyle = palette.gridAxis;
  ctx.stroke();
}

// ---------------------------------------------------------------------------
// Viewport frame geometry (color-batched for 10x-30x faster Canvas 2D draws)
// ---------------------------------------------------------------------------

function drawTextPrim(
  ctx: CanvasRenderingContext2D,
  text: CadTextPrim,
  camera: CadCamera,
  halfW: number,
  halfH: number,
  width: number,
  height: number,
  fillStyle: string,
): void {
  if (!text.text) return;
  const fontSize = text.height * camera.scale;
  // Skip illegible sub-5px text during zoomed-out overview so labels never clog rendering.
  if (!(fontSize >= 5) || !Number.isFinite(fontSize)) return;
  const sx = halfW + (text.x - camera.cx) * camera.scale;
  const sy = halfH - (text.y - camera.cy) * camera.scale;
  if (sx < -2000 || sy < -2000 || sx > width + 2000 || sy > height + 2000) {
    return;
  }
  const px = Math.min(fontSize, 420);
  ctx.save();
  ctx.translate(sx, sy);
  ctx.rotate(-text.rotation);
  ctx.font = `500 ${px}px "IBM Plex Sans Arabic", "Segoe UI", sans-serif`;
  ctx.textAlign = text.hAlign === 1 ? 'center' : text.hAlign === 2 ? 'right' : 'left';
  ctx.textBaseline =
    text.vAlign === 3
      ? 'top'
      : text.vAlign === 2
        ? 'middle'
        : text.vAlign === 1
          ? 'bottom'
          : 'alphabetic';
  ctx.fillStyle = fillStyle;
  if (text.text.indexOf('\n') === -1) {
    ctx.fillText(text.text, 0, 0);
  } else {
    const lines = text.text.split('\n');
    const n = lines.length;
    const lineH = px * 1.35;
    for (let i = 0; i < n; i += 1) {
      let ly: number;
      if (text.vAlign === 3) {
        ly = i * lineH;
      } else if (text.vAlign === 2) {
        ly = (i - (n - 1) * 0.5) * lineH;
      } else {
        ly = (i - (n - 1)) * lineH;
      }
      ctx.fillText(lines[i], 0, ly);
    }
  }
  ctx.restore();
}

/** Draws the solid CAD canvas background and live adaptive grid/axes. */
export function drawCadBackgroundAndGrid(
  ctx: CanvasRenderingContext2D,
  camera: CadCamera,
  width: number,
  height: number,
  background: CadBackground | string,
): void {
  const bg = normalizeBackground(background);
  const palette = PALETTES[bg];
  ctx.save();
  ctx.fillStyle = palette.fill;
  ctx.fillRect(0, 0, width, height);
  drawGrid(ctx, camera, width, height, palette);
  ctx.restore();
}

/** Draws cached Space Raster Images (company logos, stamps, aerials) beneath vector linework. */
export function drawCadImages(
  ctx: CanvasRenderingContext2D,
  images: LoadedCadRasterImage[] | null | undefined,
  camera: CadCamera,
  width: number,
  height: number,
): void {
  if (!images || images.length === 0) return;
  const size: CadViewportSize = { width, height };
  for (let i = 0; i < images.length; i += 1) {
    const item = images[i];
    const el = item.image;
    if (!el.complete || el.naturalWidth <= 0 || el.naturalHeight <= 0) continue;
    const { origin, uVec, vVec, clipPts } = item.meta;
    // Pixel (0, 0) = top-left = origin + vVec; (w, 0) = origin + uVec + vVec; (0, h) = origin.
    const tl = worldToScreen(camera, origin[0] + vVec[0], origin[1] + vVec[1], size);
    const tr = worldToScreen(
      camera,
      origin[0] + uVec[0] + vVec[0],
      origin[1] + uVec[1] + vVec[1],
      size,
    );
    const bl = worldToScreen(camera, origin[0], origin[1], size);
    const nw = el.naturalWidth;
    const nh = el.naturalHeight;
    const a = (tr.x - tl.x) / nw;
    const b = (tr.y - tl.y) / nw;
    const c = (bl.x - tl.x) / nh;
    const d = (bl.y - tl.y) / nh;
    if (![a, b, c, d, tl.x, tl.y].every((n) => Number.isFinite(n))) continue;

    ctx.save();
    if (clipPts && clipPts.length >= 3) {
      ctx.beginPath();
      const p0 = worldToScreen(camera, clipPts[0][0], clipPts[0][1], size);
      ctx.moveTo(p0.x, p0.y);
      for (let k = 1; k < clipPts.length; k += 1) {
        const pk = worldToScreen(camera, clipPts[k][0], clipPts[k][1], size);
        ctx.lineTo(pk.x, pk.y);
      }
      ctx.closePath();
      ctx.clip();
    }
    ctx.transform(a, b, c, d, tl.x, tl.y);
    ctx.drawImage(el, 0, 0, nw, nh);
    ctx.restore();
  }
}

/**
 * Draws CAD frame geometry onto a transparent canvas using color-batched
 * `beginPath()` / `stroke()` calls (one stroke per unique color instead of one
 * per entity) and zero per-vertex object allocations.
 */
export function drawCadGeometry(
  ctx: CanvasRenderingContext2D,
  frame: CadFrame | null,
  camera: CadCamera,
  width: number,
  height: number,
  options: CadDrawOptions,
): void {
  if (!frame) return;
  const background = normalizeBackground(options.background);
  const halfW = width / 2;
  const halfH = height / 2;
  const cx = camera.cx;
  const cy = camera.cy;
  const scale = camera.scale;

  const colorCache = new Map<number, [number, number, number]>();
  const resolveColor = (packed: number): [number, number, number] => {
    let hit = colorCache.get(packed);
    if (!hit) {
      hit = adaptCadColor(packedRgb(packed), background, options.monochrome);
      colorCache.set(packed, hit);
    }
    return hit;
  };

  ctx.save();
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';

  // 1. Filled hatches/solids (drawn beneath strokes so outlines stay crisp).
  for (let idx = 0; idx < frame.polylines.length; idx += 1) {
    const poly = frame.polylines[idx];
    if (!poly.filled) continue;
    const pts = poly.points;
    const n = Math.floor(pts.length / 2);
    if (n < 2) continue;
    const color = resolveColor(poly.color);
    ctx.beginPath();
    ctx.moveTo(halfW + (pts[0] - cx) * scale, halfH - (pts[1] - cy) * scale);
    for (let i = 1; i < n; i += 1) {
      ctx.lineTo(halfW + (pts[i * 2] - cx) * scale, halfH - (pts[i * 2 + 1] - cy) * scale);
    }
    if (poly.closed) ctx.closePath();
    ctx.fillStyle = cssColor(color, poly.closed ? 0.2 : 0.16);
    ctx.fill();
  }

  // 2. Stroked polylines batched by resolved color (1 stroke() per unique color).
  const polyBatches = new Map<string, CadPolylinePrim[]>();
  for (let idx = 0; idx < frame.polylines.length; idx += 1) {
    const poly = frame.polylines[idx];
    if ((poly.flags & 3) === 0 && poly.points.length < 2) continue;
    if (poly.points.length < 4) continue;
    const style = cssColor(resolveColor(poly.color));
    let list = polyBatches.get(style);
    if (!list) {
      list = [];
      polyBatches.set(style, list);
    }
    list.push(poly);
  }
  ctx.lineWidth = 1.15;
  for (const [style, list] of polyBatches) {
    ctx.strokeStyle = style;
    ctx.beginPath();
    for (let j = 0; j < list.length; j += 1) {
      const poly = list[j];
      const pts = poly.points;
      const n = Math.floor(pts.length / 2);
      ctx.moveTo(halfW + (pts[0] - cx) * scale, halfH - (pts[1] - cy) * scale);
      for (let i = 1; i < n; i += 1) {
        ctx.lineTo(halfW + (pts[i * 2] - cx) * scale, halfH - (pts[i * 2 + 1] - cy) * scale);
      }
      if (poly.closed) ctx.closePath();
    }
    ctx.stroke();
  }

  // 3. Circles & arcs batched by resolved color (1 stroke() per unique color).
  const shapeBatches = new Map<string, CadShapePrim[]>();
  for (let idx = 0; idx < frame.shapes.length; idx += 1) {
    const shape = frame.shapes[idx];
    if (!(shape.r > 0) || !Number.isFinite(shape.start) || !Number.isFinite(shape.sweep)) continue;
    const rpx = shape.r * scale;
    if (!(rpx > 0.15) || !Number.isFinite(rpx)) continue;
    const style = cssColor(resolveColor(shape.color));
    let list = shapeBatches.get(style);
    if (!list) {
      list = [];
      shapeBatches.set(style, list);
    }
    list.push(shape);
  }
  ctx.lineWidth = 1.15;
  for (const [style, list] of shapeBatches) {
    ctx.strokeStyle = style;
    ctx.beginPath();
    for (let j = 0; j < list.length; j += 1) {
      const shape = list[j];
      const scx = halfW + (shape.cx - cx) * scale;
      const scy = halfH - (shape.cy - cy) * scale;
      const rpx = shape.r * scale;
      const a0 = -shape.start;
      const a1 = -(shape.start + shape.sweep);
      ctx.moveTo(scx + Math.cos(a0) * rpx, scy + Math.sin(a0) * rpx);
      ctx.arc(scx, scy, rpx, a0, a1, true);
    }
    ctx.stroke();
  }

  // 4. Points batched by resolved color (1 fill() per unique color).
  const pointBatches = new Map<string, CadPointPrim[]>();
  for (let idx = 0; idx < frame.points.length; idx += 1) {
    const pt = frame.points[idx];
    const sx = halfW + (pt.x - cx) * scale;
    const sy = halfH - (pt.y - cy) * scale;
    if (sx < -8 || sy < -8 || sx > width + 8 || sy > height + 8) continue;
    const style = cssColor(resolveColor(pt.color));
    let list = pointBatches.get(style);
    if (!list) {
      list = [];
      pointBatches.set(style, list);
    }
    list.push(pt);
  }
  for (const [style, list] of pointBatches) {
    ctx.fillStyle = style;
    ctx.beginPath();
    for (let j = 0; j < list.length; j += 1) {
      const pt = list[j];
      const sx = halfW + (pt.x - cx) * scale;
      const sy = halfH - (pt.y - cy) * scale;
      ctx.moveTo(sx + 2.2, sy);
      ctx.arc(sx, sy, 2.2, 0, Math.PI * 2);
    }
    ctx.fill();
  }

  // 5. Text entities (skipping sub-5px labels).
  if (options.showText) {
    for (let idx = 0; idx < frame.texts.length; idx += 1) {
      const text = frame.texts[idx];
      const fillStyle = cssColor(resolveColor(text.color));
      drawTextPrim(ctx, text, camera, halfW, halfH, width, height, fillStyle);
    }
  }

  ctx.restore();
}

export function drawCadFrame(
  ctx: CanvasRenderingContext2D,
  frame: CadFrame | null,
  camera: CadCamera,
  width: number,
  height: number,
  options: CadDrawOptions,
): void {
  drawCadBackgroundAndGrid(ctx, camera, width, height, options.background);
  drawCadGeometry(ctx, frame, camera, width, height, options);
}

// ---------------------------------------------------------------------------
// Markup overlay helpers
// ---------------------------------------------------------------------------

function clampPill(
  x: number,
  y: number,
  pillW: number,
  pillH: number,
  width: number,
  height: number,
): { x: number; y: number } {
  return {
    x: Math.max(4, Math.min(width - pillW - 4, x - pillW / 2)),
    y: Math.max(4, Math.min(height - pillH - 4, y - pillH - 4)),
  };
}

function drawPill(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  text: string,
  palette: BackgroundPalette,
  width: number,
  height: number,
  accent?: string,
): void {
  const label = text.length > 48 ? `${text.slice(0, 45)}…` : text;
  ctx.save();
  ctx.font = '600 11px "JetBrains Mono", "IBM Plex Sans Arabic", monospace';
  const textW = Math.max(18, ctx.measureText(label).width);
  const pillW = Math.ceil(textW + 18);
  const pillH = 22;
  const pos = clampPill(x, y, pillW, pillH, width, height);
  const r = 5;
  ctx.beginPath();
  ctx.moveTo(pos.x + r, pos.y);
  ctx.arcTo(pos.x + pillW, pos.y, pos.x + pillW, pos.y + pillH, r);
  ctx.arcTo(pos.x + pillW, pos.y + pillH, pos.x, pos.y + pillH, r);
  ctx.arcTo(pos.x, pos.y + pillH, pos.x, pos.y, r);
  ctx.arcTo(pos.x, pos.y, pos.x + pillW, pos.y, r);
  ctx.closePath();
  ctx.fillStyle = palette.pillBg;
  ctx.fill();
  ctx.strokeStyle = accent ?? palette.pillBorder;
  ctx.lineWidth = 1;
  ctx.stroke();
  ctx.fillStyle = palette.pillText;
  ctx.textAlign = 'left';
  ctx.textBaseline = 'middle';
  ctx.fillText(label, pos.x + 9, pos.y + pillH / 2 + 0.5);
  ctx.restore();
}

function screenPoints(
  points: CadPoint[],
  camera: CadCamera,
  size: CadViewportSize,
): CadScreenPoint[] {
  return points.map((p) => worldToScreen(camera, p[0], p[1], size));
}

function drawDistanceTool(
  ctx: CanvasRenderingContext2D,
  _camera: CadCamera,
  size: CadViewportSize,
  a: CadScreenPoint,
  b: CadScreenPoint,
  color: string,
  palette: BackgroundPalette,
  pillText: string,
  selected: boolean,
  dashed: boolean,
): void {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = selected ? 3 : 2;
  ctx.setLineDash(dashed ? [7, 5] : []);
  ctx.beginPath();
  ctx.moveTo(a.x, a.y);
  ctx.lineTo(b.x, b.y);
  ctx.stroke();
  ctx.setLineDash([]);
  for (const p of [a, b]) {
    ctx.beginPath();
    ctx.arc(p.x, p.y, selected ? 5 : 4, 0, Math.PI * 2);
    ctx.fillStyle = palette.fill;
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = color;
    ctx.stroke();
  }
  // Small perpendicular tick at the midpoint for a drafting feel.
  const mx = (a.x + b.x) / 2;
  const my = (a.y + b.y) / 2;
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = Math.hypot(dx, dy) || 1;
  const nx = -dy / len;
  const ny = dx / len;
  ctx.beginPath();
  ctx.moveTo(mx - nx * 5, my - ny * 5);
  ctx.lineTo(mx + nx * 5, my + ny * 5);
  ctx.stroke();
  drawPill(ctx, mx, my - 8, pillText, palette, size.width, size.height, color);
  ctx.restore();
}

function drawAreaTool(
  ctx: CanvasRenderingContext2D,
  _camera: CadCamera,
  size: CadViewportSize,
  pts: CadScreenPoint[],
  color: string,
  palette: BackgroundPalette,
  pillText: string | null,
  selected: boolean,
  closed: boolean,
): void {
  if (pts.length === 0) return;
  ctx.save();
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = selected ? 3 : 2;
  ctx.lineJoin = 'round';
  if (closed) ctx.setLineDash([]);
  else ctx.setLineDash([6, 4]);
  ctx.beginPath();
  ctx.moveTo(pts[0].x, pts[0].y);
  for (let i = 1; i < pts.length; i += 1) ctx.lineTo(pts[i].x, pts[i].y);
  if (closed) ctx.closePath();
  if (closed && pts.length >= 3) {
    ctx.save();
    ctx.globalAlpha = 0.14;
    ctx.fill();
    ctx.restore();
  }
  ctx.stroke();
  ctx.setLineDash([]);
  if (pts.length <= 64) {
    for (const p of pts) {
      ctx.beginPath();
      ctx.arc(p.x, p.y, selected ? 4 : 3, 0, Math.PI * 2);
      ctx.fillStyle = palette.fill;
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = color;
      ctx.stroke();
    }
  }
  if (pillText && closed && pts.length >= 3) {
    let cx = 0;
    let cy = 0;
    for (const p of pts) {
      cx += p.x;
      cy += p.y;
    }
    cx /= pts.length;
    cy /= pts.length;
    drawPill(ctx, cx, cy - 4, pillText, palette, size.width, size.height, color);
  }
  ctx.restore();
}

function expandCloudPoints(points: CadPoint[]): CadPoint[] {
  if (points.length === 2) {
    const [a, b] = points;
    return [
      [a[0], a[1]],
      [b[0], a[1]],
      [b[0], b[1]],
      [a[0], b[1]],
    ];
  }
  return points;
}

function drawCloudScallops(
  ctx: CanvasRenderingContext2D,
  pts: CadScreenPoint[],
  color: string,
  lineWidth: number,
  fillAlpha: number,
): void {
  if (pts.length < 2) return;
  let cx = 0;
  let cy = 0;
  for (const p of pts) {
    cx += p.x;
    cy += p.y;
  }
  cx /= pts.length;
  cy /= pts.length;

  ctx.save();
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = lineWidth;
  ctx.lineJoin = 'round';
  ctx.beginPath();
  ctx.moveTo(pts[0].x, pts[0].y);
  for (let i = 0; i < pts.length; i += 1) {
    const a = pts[i];
    const b = pts[(i + 1) % pts.length];
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const edgeLen = Math.hypot(dx, dy);
    if (!(edgeLen > 0.5)) continue;
    let nx = -dy / edgeLen;
    let ny = dx / edgeLen;
    const mx = (a.x + b.x) / 2;
    const my = (a.y + b.y) / 2;
    if ((mx - cx) * nx + (my - cy) * ny < 0) {
      nx = -nx;
      ny = -ny;
    }
    const scallops = Math.max(1, Math.min(80, Math.round(edgeLen / 20)));
    const segLen = edgeLen / scallops;
    const bulge = Math.min(11, segLen * 0.42);
    for (let s = 0; s < scallops; s += 1) {
      const t0 = s / scallops;
      const t1 = (s + 1) / scallops;
      const ex = a.x + dx * t1;
      const ey = a.y + dy * t1;
      const cmx = a.x + dx * ((t0 + t1) / 2);
      const cmy = a.y + dy * ((t0 + t1) / 2);
      ctx.quadraticCurveTo(cmx + nx * bulge, cmy + ny * bulge, ex, ey);
    }
  }
  ctx.closePath();
  if (fillAlpha > 0) {
    ctx.save();
    ctx.globalAlpha = fillAlpha;
    ctx.fill();
    ctx.restore();
  }
  ctx.stroke();
  ctx.restore();
}

function drawCloudTool(
  ctx: CanvasRenderingContext2D,
  camera: CadCamera,
  size: CadViewportSize,
  worldPts: CadPoint[],
  color: string,
  palette: BackgroundPalette,
  pillText: string | null,
  selected: boolean,
): void {
  const pts = screenPoints(expandCloudPoints(worldPts), camera, size);
  if (pts.length < 2) return;
  if (selected) {
    drawCloudScallops(ctx, pts, color, 3.4, 0.1);
  } else {
    drawCloudScallops(ctx, pts, color, 2.1, 0.07);
  }
  if (pillText) {
    const b = boundingBoxScreen(pts);
    drawPill(
      ctx,
      (b.minX + b.maxX) / 2,
      b.minY - 4,
      pillText,
      palette,
      size.width,
      size.height,
      color,
    );
  }
}

function boundingBoxScreen(pts: CadScreenPoint[]): {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
} {
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const p of pts) {
    if (p.x < minX) minX = p.x;
    if (p.y < minY) minY = p.y;
    if (p.x > maxX) maxX = p.x;
    if (p.y > maxY) maxY = p.y;
  }
  return { minX, minY, maxX, maxY };
}

function drawNoteTool(
  ctx: CanvasRenderingContext2D,
  camera: CadCamera,
  size: CadViewportSize,
  points: CadPoint[],
  color: string,
  palette: BackgroundPalette,
  label: string,
  selected: boolean,
): void {
  if (points.length === 0) return;
  const p = worldToScreen(camera, points[0][0], points[0][1], size);
  ctx.save();
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = selected ? 3 : 2;
  ctx.beginPath();
  ctx.arc(p.x, p.y, selected ? 6 : 5, 0, Math.PI * 2);
  ctx.fillStyle = palette.fill;
  ctx.fill();
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(p.x, p.y, 2, 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
  ctx.restore();
  drawPill(
    ctx,
    p.x + 14,
    p.y - 10,
    label || '•',
    palette,
    size.width,
    size.height,
    color,
  );
}

function drawSavedMarkup(
  ctx: CanvasRenderingContext2D,
  camera: CadCamera,
  size: CadViewportSize,
  markup: CadMarkup,
  palette: BackgroundPalette,
  lang: Lang,
  unitLabel: string,
  unitScale: number,
  selected: boolean,
): void {
  const pts = markup.points ?? [];
  switch (markup.kind) {
    case 'distance': {
      if (pts.length < 2) return;
      const a = worldToScreen(camera, pts[0][0], pts[0][1], size);
      const b = worldToScreen(camera, pts[1][0], pts[1][1], size);
      const len = markup.value ?? measureDistance(pts[0], pts[1]).length;
      drawDistanceTool(
        ctx,
        camera,
        size,
        a,
        b,
        palette.overlay.distance,
        palette,
        formatLength(len, unitLabel, unitScale),
        selected,
        true,
      );
      return;
    }
    case 'area':
    case 'polygon': {
      if (pts.length < 3) return;
      const value = markup.value ?? measurePolygonArea(pts);
      drawAreaTool(
        ctx,
        camera,
        size,
        screenPoints(pts, camera, size),
        palette.overlay.area,
        palette,
        formatArea(value, unitLabel, unitScale),
        selected,
        true,
      );
      return;
    }
    case 'cloud':
    case 'revision_cloud': {
      if (pts.length < 2) return;
      const label = markup.label?.trim() || (lang === 'ar' ? 'سحابة مراجعة' : 'Revision cloud');
      drawCloudTool(
        ctx,
        camera,
        size,
        pts,
        palette.overlay.cloud,
        palette,
        label,
        selected,
      );
      return;
    }
    default: {
      const label = markup.label?.trim() || (lang === 'ar' ? 'ملاحظة' : 'Note');
      drawNoteTool(ctx, camera, size, pts, palette.overlay.note, palette, label, selected);
    }
  }
}

function previewWithCursor(preview: CadPreview): CadPoint[] {
  const pts = preview.points.slice();
  const cursor = preview.cursor;
  if (!cursor) return pts;
  if (preview.kind === 'distance' && pts.length === 1) return [pts[0], cursor];
  if (preview.kind === 'note') return pts;
  if (pts.length >= 1) {
    const last = pts[pts.length - 1];
    if (Math.hypot(last[0] - cursor[0], last[1] - cursor[1]) > 1e-9) return [...pts, cursor];
  }
  return pts;
}

function drawPreview(
  ctx: CanvasRenderingContext2D,
  camera: CadCamera,
  size: CadViewportSize,
  preview: CadPreview,
  palette: BackgroundPalette,
  unitLabel: string,
  unitScale: number,
): void {
  const pts = previewWithCursor(preview);
  if (preview.kind === 'distance') {
    if (pts.length < 2) return;
    const a = worldToScreen(camera, pts[0][0], pts[0][1], size);
    const b = worldToScreen(camera, pts[1][0], pts[1][1], size);
    const len = measureDistance(pts[0], pts[1]).length;
    drawDistanceTool(
      ctx,
      camera,
      size,
      a,
      b,
      palette.overlay.distance,
      palette,
      formatLength(len, unitLabel, unitScale),
      false,
      true,
    );
    return;
  }
  if (preview.kind === 'area' || preview.kind === 'polygon') {
    const screen = screenPoints(pts, camera, size);
    const closed = pts.length >= 3 && !preview.cursor;
    const area = pts.length >= 3 ? measurePolygonArea(pts) : null;
    drawAreaTool(
      ctx,
      camera,
      size,
      screen,
      palette.overlay.area,
      palette,
      area !== null ? formatArea(area, unitLabel, unitScale) : null,
      false,
      closed,
    );
    if (!closed && pts.length >= 3 && area !== null) {
      const c = worldToScreen(camera, ...polygonCentroid(pts), size);
      drawPill(
        ctx,
        c.x,
        c.y - 4,
        formatArea(area, unitLabel, unitScale),
        palette,
        size.width,
        size.height,
        palette.overlay.area,
      );
    }
    return;
  }
  if (preview.kind === 'cloud') {
    const expanded = preview.cursor ? [...pts, preview.cursor] : pts;
    drawCloudTool(
      ctx,
      camera,
      size,
      expanded,
      palette.overlay.cloud,
      palette,
      null,
      false,
    );
    return;
  }
  if (preview.kind === 'note' && pts.length > 0) {
    drawNoteTool(
      ctx,
      camera,
      size,
      pts,
      palette.overlay.note,
      palette,
      preview.label ?? '',
      false,
    );
  }
}

function drawSnapMarker(
  ctx: CanvasRenderingContext2D,
  camera: CadCamera,
  size: CadViewportSize,
  snap: CadPoint,
  kind: string | null | undefined,
  color: string,
  palette: BackgroundPalette,
): void {
  const p = worldToScreen(camera, snap[0], snap[1], size);
  if (p.x < -20 || p.y < -20 || p.x > size.width + 20 || p.y > size.height + 20) return;
  const k = (kind ?? '').toLowerCase();
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.beginPath();
  if (k === 'midpoint') {
    // AutoCAD-style triangle for midpoint OSNAP.
    ctx.moveTo(p.x, p.y - 8);
    ctx.lineTo(p.x + 7, p.y + 6);
    ctx.lineTo(p.x - 7, p.y + 6);
    ctx.closePath();
  } else if (k === 'center') {
    // AutoCAD-style circle + center crosshair for center OSNAP.
    ctx.arc(p.x, p.y, 7, 0, Math.PI * 2);
  } else {
    // Endpoint / generic square OSNAP marker.
    ctx.rect(p.x - 6, p.y - 6, 12, 12);
  }
  ctx.moveTo(p.x - 11, p.y);
  ctx.lineTo(p.x + 11, p.y);
  ctx.moveTo(p.x, p.y - 11);
  ctx.lineTo(p.x, p.y + 11);
  ctx.stroke();
  ctx.restore();
  if (k === 'endpoint' || k === 'midpoint' || k === 'center') {
    const tag = k === 'endpoint' ? 'END' : k === 'midpoint' ? 'MID' : 'CEN';
    drawPill(ctx, p.x + 22, p.y - 10, tag, palette, size.width, size.height, color);
  }
}

export function drawCadOverlay(
  ctx: CanvasRenderingContext2D,
  camera: CadCamera,
  width: number,
  height: number,
  background: CadBackground | string,
  overlay: CadOverlay,
): void {
  const bg = normalizeBackground(background);
  const palette = PALETTES[bg];
  const size: CadViewportSize = { width, height };
  const activeSpace = overlay.activeSpace.trim().toLowerCase();

  ctx.save();
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';

  for (const markup of overlay.markups) {
    const space = (markup.space ?? '').trim().toLowerCase();
    if (activeSpace && space && space !== activeSpace) continue;
    drawSavedMarkup(
      ctx,
      camera,
      size,
      markup,
      palette,
      overlay.lang,
      overlay.unitLabel,
      overlay.unitScale,
      markup.id === overlay.selectedMarkupId,
    );
  }

  if (overlay.preview) {
    drawPreview(
      ctx,
      camera,
      size,
      overlay.preview,
      palette,
      overlay.unitLabel,
      overlay.unitScale,
    );
  }

  if (overlay.marquee) {
    const p0 = worldToScreen(camera, overlay.marquee.minX, overlay.marquee.maxY, size);
    const p1 = worldToScreen(camera, overlay.marquee.maxX, overlay.marquee.minY, size);
    ctx.save();
    ctx.fillStyle = palette.overlay.marquee;
    ctx.globalAlpha = 0.1;
    ctx.fillRect(p0.x, p0.y, p1.x - p0.x, p1.y - p0.y);
    ctx.globalAlpha = 1;
    ctx.strokeStyle = palette.overlay.marquee;
    ctx.lineWidth = 1.5;
    ctx.setLineDash([6, 4]);
    ctx.strokeRect(p0.x, p0.y, p1.x - p0.x, p1.y - p0.y);
    ctx.restore();
  }

  if (overlay.cropRect) {
    const r = overlay.cropRect;
    const p0 = worldToScreen(camera, r.minX, r.maxY, size);
    const p1 = worldToScreen(camera, r.maxX, r.minY, size);
    const rx = Math.min(p0.x, p1.x);
    const ry = Math.min(p0.y, p1.y);
    const rw = Math.abs(p1.x - p0.x);
    const rh = Math.abs(p1.y - p0.y);
    const accent = palette.overlay.area;
    ctx.save();
    // Subtle outside dim mask using even-odd fill so the export window stands out clearly.
    ctx.beginPath();
    ctx.rect(0, 0, width, height);
    ctx.rect(rx, ry, rw, rh);
    ctx.fillStyle = bg === 'light' ? 'rgba(15, 23, 42, 0.22)' : 'rgba(6, 10, 16, 0.45)';
    ctx.fill('evenodd');
    // Glowing emerald/cyan crop border.
    ctx.strokeStyle = accent;
    ctx.lineWidth = 2;
    ctx.setLineDash([8, 5]);
    ctx.strokeRect(rx + 0.5, ry + 0.5, rw, rh);
    ctx.setLineDash([]);
    // Crisp corner brackets.
    const br = Math.min(12, rw / 3, rh / 3);
    if (br >= 4) {
      ctx.lineWidth = 3;
      ctx.beginPath();
      // top-left
      ctx.moveTo(rx, ry + br);
      ctx.lineTo(rx, ry);
      ctx.lineTo(rx + br, ry);
      // top-right
      ctx.moveTo(rx + rw - br, ry);
      ctx.lineTo(rx + rw, ry);
      ctx.lineTo(rx + rw, ry + br);
      // bottom-right
      ctx.moveTo(rx + rw, ry + rh - br);
      ctx.lineTo(rx + rw, ry + rh);
      ctx.lineTo(rx + rw - br, ry + rh);
      // bottom-left
      ctx.moveTo(rx + br, ry + rh);
      ctx.lineTo(rx, ry + rh);
      ctx.lineTo(rx, ry + rh - br);
      ctx.stroke();
    }
    ctx.restore();
    const wWorld = Math.abs(r.maxX - r.minX);
    const hWorld = Math.abs(r.maxY - r.minY);
    const dimLabel = `${formatLength(wWorld, overlay.unitLabel, overlay.unitScale)} × ${formatLength(hWorld, overlay.unitLabel, overlay.unitScale)}`;
    drawPill(ctx, rx + rw / 2, Math.max(28, ry - 6), dimLabel, palette, width, height, accent);
  }

  if (overlay.zoomRect) {
    const { x0, y0, x1, y1 } = overlay.zoomRect;
    const rx = Math.min(x0, x1);
    const ry = Math.min(y0, y1);
    const rw = Math.abs(x1 - x0);
    const rh = Math.abs(y1 - y0);
    ctx.save();
    ctx.fillStyle = palette.overlay.zoom;
    ctx.globalAlpha = 0.1;
    ctx.fillRect(rx, ry, rw, rh);
    ctx.globalAlpha = 1;
    ctx.strokeStyle = palette.overlay.zoom;
    ctx.lineWidth = 1.5;
    ctx.setLineDash([5, 4]);
    ctx.strokeRect(rx + 0.5, ry + 0.5, rw, rh);
    ctx.restore();
  }

  if (overlay.selectedBlocks && overlay.selectedBlocks.length > 0) {
    const blocks = overlay.selectedBlocks;
    const focusIdx = overlay.focusedBlockIndex ?? -1;
    const accent = bg === 'light' ? '#0284C7' : '#38BDF8';
    const focusAccent = bg === 'light' ? '#D97706' : '#FBBF24';
    ctx.save();
    for (let i = 0; i < blocks.length; i += 1) {
      const bi = blocks[i];
      const p0 = worldToScreen(camera, bi.bbox[0], bi.bbox[3], size);
      const p1 = worldToScreen(camera, bi.bbox[2], bi.bbox[1], size);
      const rx = Math.min(p0.x, p1.x);
      const ry = Math.min(p0.y, p1.y);
      const rw = Math.max(8, Math.abs(p1.x - p0.x));
      const rh = Math.max(8, Math.abs(p1.y - p0.y));
      const pad = 3;
      if (rx + rw < -40 || ry + rh < -40 || rx > width + 40 || ry > height + 40) continue;
      const isFocused = i === focusIdx;
      const col = isFocused ? focusAccent : accent;
      ctx.fillStyle = col;
      ctx.globalAlpha = isFocused ? 0.22 : 0.1;
      ctx.fillRect(rx - pad, ry - pad, rw + pad * 2, rh + pad * 2);
      ctx.globalAlpha = 1;
      ctx.strokeStyle = col;
      ctx.lineWidth = isFocused ? 2.4 : 1.5;
      ctx.setLineDash(isFocused ? [] : [5, 3]);
      ctx.strokeRect(rx - pad, ry - pad, rw + pad * 2, rh + pad * 2);
      if (isFocused) {
        const cx = rx + rw / 2;
        const cy = ry + rh / 2;
        ctx.beginPath();
        ctx.arc(cx, cy, Math.max(10, Math.min(24, Math.max(rw, rh) * 0.65)), 0, Math.PI * 2);
        ctx.stroke();
      }
    }
    ctx.setLineDash([]);
    ctx.restore();
  }

  if (overlay.snap) {
    drawSnapMarker(ctx, camera, size, overlay.snap, overlay.snapKind, palette.overlay.snap, palette);
  }

  ctx.restore();
}
