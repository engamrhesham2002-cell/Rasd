// 60fps Spatial Log Map canvas engine (Canvas 2D + LOD + frustum culling).
// Deterministic 4-tier rendering:
//   LOD 1 (zoom < 0.42)  Districts + tactical emblem
//   LOD 2 (zoom < 0.85)  Sectors
//   LOD 3 (zoom < 1.45)  Blocks + Sub-Blocks + building footprints
//   LOD 4 (zoom >= 1.45) File buildings with ctx.clip() filename + size
// Pan (mouse/touch drag + pinch), wheel zoom anchored at the pointer, animated
// fly-to, clickable 192x108 mini-map and live HUD callbacks.

import type { MapBuilding, MapLayout, MapScope } from '../../lib/types';
import { formatBytes, formatInt } from '../../lib/format';

export interface MapHud {
  zoomPct: number;
  lod: number;
  visible: number;
  total: number;
}

export interface MapEngineCallbacks {
  onHud: (hud: MapHud) => void;
  onSelect: (id: string | null) => void;
}

export interface Cam {
  x: number;
  y: number;
  zoom: number;
}

export const MIN_ZOOM = 0.2;
export const MAX_ZOOM = 3.2;
export const DEFAULT_WORLD_W = 5200;
export const DEFAULT_WORLD_H = 3600;
export const LOD_LABELS: Record<number, { ar: string; en: string }> = {
  1: { ar: 'مستوى الأحياء', en: 'District Level' },
  2: { ar: 'مستوى القطاعات', en: 'Sector Level' },
  3: { ar: 'مستوى الكتل والمجموعات', en: 'Block & Sub-Block Level' },
  4: { ar: 'مستوى الملفات', en: 'File Level' },
};

export function clamp(v: number, lo: number, hi: number): number {
  return v < lo ? lo : v > hi ? hi : v;
}

export function getLod(zoom: number): number {
  if (zoom < 0.42) return 1;
  if (zoom < 0.85) return 2;
  if (zoom < 1.45) return 3;
  return 4;
}

export function cameraForScope(scope: MapScope, worldW = DEFAULT_WORLD_W, worldH = DEFAULT_WORLD_H): Cam {
  if (scope === 'project') return { x: 2600, y: 1740, zoom: 0.72 };
  return { x: worldW / 2, y: worldH / 2, zoom: 0.24 };
}

export function resetCameraForScope(scope: MapScope): Cam {
  if (scope === 'project') return { x: 2600, y: 1740, zoom: 0.72 };
  return { x: 2050, y: 1360, zoom: 1.85 };
}

function roundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
): void {
  const rr = Math.max(0, Math.min(r, w / 2, h / 2));
  ctx.beginPath();
  ctx.moveTo(x + rr, y);
  ctx.lineTo(x + w - rr, y);
  ctx.arcTo(x + w, y, x + w, y + rr, rr);
  ctx.lineTo(x + w, y + h - rr);
  ctx.arcTo(x + w, y + h, x + w - rr, y + h, rr);
  ctx.lineTo(x + rr, y + h);
  ctx.arcTo(x, y + h, x, y + h - rr, rr);
  ctx.lineTo(x, y + rr);
  ctx.arcTo(x, y, x + rr, y, rr);
  ctx.closePath();
}

interface AnimState {
  from: Cam;
  to: Cam;
  start: number;
  dur: number;
}

export class LogMapEngine {
  private canvas: HTMLCanvasElement;
  private ctx: CanvasRenderingContext2D;
  private mini: HTMLCanvasElement | null = null;
  private mctx: CanvasRenderingContext2D | null = null;
  private cb: MapEngineCallbacks;

  private layout: MapLayout | null = null;
  private scope: MapScope = 'global';
  private cam: Cam = { x: DEFAULT_WORLD_W / 2, y: DEFAULT_WORLD_H / 2, zoom: 0.24 };
  private selectedId: string | null = null;
  private hoverId: string | null = null;
  private query = '';
  private anim: AnimState | null = null;
  private raf = 0;
  private destroyed = false;

  private pointers = new Map<number, { x: number; y: number }>();
  private panLast: { x: number; y: number } | null = null;
  private pinch: { dist: number; zoom: number; anchor: { wx: number; wy: number } } | null = null;
  private moved = false;

  private lastHud: MapHud | null = null;
  private ro: ResizeObserver | null = null;

  constructor(canvas: HTMLCanvasElement, mini: HTMLCanvasElement | null, cb: MapEngineCallbacks) {
    this.canvas = canvas;
    this.cb = cb;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('Canvas 2D context unavailable');
    this.ctx = ctx;

    canvas.addEventListener('wheel', this.onWheel, { passive: false });
    canvas.addEventListener('pointerdown', this.onPointerDown);
    canvas.addEventListener('pointermove', this.onPointerMove);
    canvas.addEventListener('pointerup', this.onPointerUp);
    canvas.addEventListener('pointercancel', this.onPointerUp);
    canvas.addEventListener('pointerleave', this.onPointerLeave);
    this.setMiniCanvas(mini);

    if (typeof ResizeObserver !== 'undefined') {
      const parent = canvas.parentElement;
      if (parent) {
        this.ro = new ResizeObserver(() => this.resize());
        this.ro.observe(parent);
      }
    }
    window.addEventListener('resize', this.onWindowResize);

    if (typeof document !== 'undefined' && document.fonts?.ready) {
      document.fonts.ready
        .then(() => {
          if (!this.destroyed) this.requestDraw();
        })
        .catch(() => undefined);
    }
    this.resize();
  }

  setMiniCanvas(mini: HTMLCanvasElement | null): void {
    if (this.mini === mini) return;
    if (this.mini) {
      this.mini.removeEventListener('click', this.onMiniClick);
    }
    this.mini = mini;
    this.mctx = mini ? mini.getContext('2d') : null;
    if (this.mini) {
      this.mini.addEventListener('click', this.onMiniClick);
    }
    this.requestDraw();
  }

  destroy(): void {
    if (this.destroyed) return;
    this.destroyed = true;
    if (this.raf) cancelAnimationFrame(this.raf);
    this.raf = 0;
    this.anim = null;
    this.canvas.removeEventListener('wheel', this.onWheel);
    this.canvas.removeEventListener('pointerdown', this.onPointerDown);
    this.canvas.removeEventListener('pointermove', this.onPointerMove);
    this.canvas.removeEventListener('pointerup', this.onPointerUp);
    this.canvas.removeEventListener('pointercancel', this.onPointerUp);
    this.canvas.removeEventListener('pointerleave', this.onPointerLeave);
    if (this.mini) {
      this.mini.removeEventListener('click', this.onMiniClick);
      this.mini.width = 0;
      this.mini.height = 0;
      this.mini = null;
      this.mctx = null;
    }
    window.removeEventListener('resize', this.onWindowResize);
    this.ro?.disconnect();
    this.ro = null;
    this.layout = null;
    this.selectedId = null;
    this.hoverId = null;
    this.canvas.width = 0;
    this.canvas.height = 0;
  }

  // ---- public API ---------------------------------------------------------

  setLayout(layout: MapLayout | null, scope: MapScope): void {
    this.layout = layout;
    this.scope = scope;
    if (this.selectedId && layout && !layout.buildings.some((b) => b.id === this.selectedId)) {
      this.selectedId = null;
      this.cb.onSelect(null);
    }
    if (this.hoverId && layout && !layout.buildings.some((b) => b.id === this.hoverId)) {
      this.hoverId = null;
    }
    this.requestDraw();
  }

  setScope(scope: MapScope): void {
    this.scope = scope;
    this.requestDraw();
  }

  setSelected(id: string | null): void {
    if (this.selectedId === id) return;
    this.selectedId = id;
    this.requestDraw();
  }

  setQuery(q: string): void {
    this.query = q.trim().toLowerCase();
    this.requestDraw();
  }

  setCamera(cam: Cam, animate = false, duration = 420): void {
    const worldW = this.layout?.worldW ?? DEFAULT_WORLD_W;
    const worldH = this.layout?.worldH ?? DEFAULT_WORLD_H;
    const to: Cam = {
      x: clamp(cam.x, 0, worldW),
      y: clamp(cam.y, 0, worldH),
      zoom: clamp(cam.zoom, MIN_ZOOM, MAX_ZOOM),
    };
    if (animate) {
      this.anim = {
        from: { ...this.cam },
        to,
        start: typeof performance !== 'undefined' ? performance.now() : Date.now(),
        dur: Math.max(1, duration),
      };
      this.requestDraw();
      return;
    }
    this.anim = null;
    this.cam = to;
    this.requestDraw();
  }

  private projectCenter(): { x: number; y: number } {
    const first = this.layout?.districts[0];
    if (first) {
      return { x: first.x + first.w / 2, y: first.y + first.h / 2 };
    }
    return { x: this.worldW / 2, y: this.worldH / 2 };
  }

  resetCamera(animate = false): void {
    if (this.scope === 'project') {
      this.setCamera({ ...this.projectCenter(), zoom: 0.72 }, animate);
      return;
    }
    this.setCamera(cameraForScope('global', this.worldW, this.worldH), animate);
  }

  focusLod(target: number): void {
    const worldW = this.worldW;
    const worldH = this.worldH;
    const pc = this.projectCenter();
    if (target === 1) {
      if (this.scope === 'project') {
        this.setCamera({ x: pc.x, y: pc.y, zoom: 0.36 }, true);
      } else {
        this.setCamera({ x: worldW / 2, y: worldH / 2, zoom: 0.24 }, true);
      }
    } else if (target === 2) {
      this.setCamera({ x: pc.x, y: pc.y, zoom: 0.65 }, true);
    } else if (target === 3) {
      this.setCamera({ x: this.cam.x, y: this.cam.y, zoom: 1.15 }, true);
    } else {
      this.setCamera({ x: this.cam.x, y: this.cam.y, zoom: 1.85 }, true);
    }
  }

  zoomIn(): void {
    this.setCamera({ x: this.cam.x, y: this.cam.y, zoom: this.cam.zoom * 1.25 }, true, 180);
  }

  zoomOut(): void {
    this.setCamera({ x: this.cam.x, y: this.cam.y, zoom: this.cam.zoom * 0.8 }, true, 180);
  }

  /** Applies a search query: dims non-matches and focuses+selects the first match. */
  search(q: string): number {
    this.query = q.trim().toLowerCase();
    if (!this.query || !this.layout) {
      this.requestDraw();
      return 0;
    }
    const matches = this.matchBuildings(this.layout, this.query);
    if (matches.length > 0) {
      const first = matches[0];
      this.selectedId = first.id;
      this.cb.onSelect(first.id);
      const zoom = this.cam.zoom < 1.65 ? 1.85 : this.cam.zoom;
      this.setCamera({ x: first.x + first.w / 2, y: first.y + first.h / 2, zoom }, true, 460);
    } else {
      this.requestDraw();
    }
    return matches.length;
  }

  flyToBuilding(b: MapBuilding, zoom?: number): void {
    const z = zoom ?? (this.cam.zoom < 1.65 ? 1.85 : this.cam.zoom);
    this.selectedId = b.id;
    this.setCamera({ x: b.x + b.w / 2, y: b.y + b.h / 2, zoom: z }, true, 460);
  }

  resize(): void {
    if (this.destroyed) return;
    const rect = this.canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const cw = Math.max(1, Math.floor((rect.width || 960) * dpr));
    const ch = Math.max(1, Math.floor((rect.height || 720) * dpr));
    if (this.canvas.width !== cw || this.canvas.height !== ch) {
      this.canvas.width = cw;
      this.canvas.height = ch;
    }
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.requestDraw();
  }

  // ---- internals ----------------------------------------------------------

  private get worldW(): number {
    return this.layout?.worldW ?? DEFAULT_WORLD_W;
  }

  private get worldH(): number {
    return this.layout?.worldH ?? DEFAULT_WORLD_H;
  }

  private requestDraw(): void {
    if (this.destroyed || this.raf) return;
    this.raf = requestAnimationFrame((now) => this.frame(now));
  }

  private frame(now: number): void {
    this.raf = 0;
    if (this.destroyed) return;
    if (this.anim) {
      const a = this.anim;
      const t = clamp((now - a.start) / a.dur, 0, 1);
      const e = 1 - Math.pow(1 - t, 3);
      this.cam = {
        x: a.from.x + (a.to.x - a.from.x) * e,
        y: a.from.y + (a.to.y - a.from.y) * e,
        zoom: a.from.zoom + (a.to.zoom - a.from.zoom) * e,
      };
      if (t >= 1) {
        this.cam = { ...a.to };
        this.anim = null;
      } else {
        this.requestDraw();
      }
    }
    this.draw();
  }

  private matchBuildings(layout: MapLayout, q: string): MapBuilding[] {
    return layout.buildings.filter((b) => {
      const hay = `${b.name}\n${b.path}\n${b.relPath}`.toLowerCase();
      return hay.includes(q);
    });
  }

  private draw(): void {
    const canvas = this.canvas;
    const w = canvas.clientWidth || 960;
    const h = canvas.clientHeight || 720;
    const ctx = this.ctx;
    const zoom = this.cam.zoom;
    const camX = this.cam.x;
    const camY = this.cam.y;

    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = '#0B0F14';
    ctx.fillRect(0, 0, w, h);

    const layout = this.layout;
    if (!layout) {
      this.emitHud({ zoomPct: Math.round(zoom * 100), lod: getLod(zoom), visible: 0, total: 0 });
      this.drawMini(w, h, null);
      return;
    }

    const lod = getLod(zoom);
    const isProjectScope = this.scope === 'project' || layout.scope === 'project';
    ctx.save();
    ctx.translate(w / 2, h / 2);
    ctx.scale(zoom, zoom);
    ctx.translate(-camX, -camY);

    const viewLeft = camX - w / 2 / zoom - 80;
    const viewRight = camX + w / 2 / zoom + 80;
    const viewTop = camY - h / 2 / zoom - 80;
    const viewBottom = camY + h / 2 / zoom + 80;

    // 1. World grid
    const gridStep = lod === 1 ? 200 : 40;
    const startX = Math.floor(viewLeft / gridStep) * gridStep;
    const startY = Math.floor(viewTop / gridStep) * gridStep;
    ctx.strokeStyle = 'rgba(30, 41, 59, 0.35)';
    ctx.lineWidth = 1 / zoom;
    ctx.beginPath();
    for (let gx = startX; gx <= viewRight; gx += gridStep) {
      ctx.moveTo(gx, viewTop);
      ctx.lineTo(gx, viewBottom);
    }
    for (let gy = startY; gy <= viewBottom; gy += gridStep) {
      ctx.moveTo(viewLeft, gy);
      ctx.lineTo(viewRight, gy);
    }
    ctx.stroke();

    // 2. Arterial highways (global scope only)
    if (!isProjectScope) {
      ctx.strokeStyle = '#161E29';
      ctx.lineWidth = 32;
      ctx.beginPath();
      ctx.moveTo(1755, 0);
      ctx.lineTo(1755, layout.worldH);
      ctx.moveTo(3445, 0);
      ctx.lineTo(3445, layout.worldH);
      ctx.moveTo(0, 1740);
      ctx.lineTo(layout.worldW, 1740);
      ctx.stroke();

      ctx.strokeStyle = 'rgba(6, 182, 212, 0.25)';
      ctx.lineWidth = 1.5 / zoom;
      ctx.setLineDash([16, 16]);
      ctx.beginPath();
      ctx.moveTo(1755, 0);
      ctx.lineTo(1755, layout.worldH);
      ctx.moveTo(3445, 0);
      ctx.lineTo(3445, layout.worldH);
      ctx.moveTo(0, 1740);
      ctx.lineTo(layout.worldW, 1740);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    // 3. Level 1: Districts
    layout.districts.forEach((d, idx) => {
      if (d.x + d.w < viewLeft || d.x > viewRight || d.y + d.h < viewTop || d.y > viewBottom) return;
      ctx.fillStyle = lod === 1 ? 'rgba(17, 23, 32, 0.94)' : 'rgba(14, 19, 26, 0.85)';
      ctx.strokeStyle = d.color || '#06B6D4';
      ctx.lineWidth = (lod === 1 ? 3 : 2) / zoom;
      roundedRect(ctx, d.x, d.y, d.w, d.h, 14);
      ctx.fill();
      ctx.stroke();

      if (lod === 1) {
        ctx.save();
        roundedRect(ctx, d.x, d.y, d.w, d.h, 14);
        ctx.clip();

        const titlePx = Math.round(24 / zoom);
        const subPx = Math.round(13 / zoom);
        const padX = Math.round(20 / zoom);
        const padY = Math.round(22 / zoom);

        ctx.fillStyle = 'rgba(255, 255, 255, 0.03)';
        ctx.fillRect(d.x, d.y, d.w, padY + titlePx + subPx + Math.round(20 / zoom));

        ctx.textAlign = 'left';
        ctx.fillStyle = '#EEF1F8';
        ctx.font = `700 ${titlePx}px "IBM Plex Sans Arabic", sans-serif`;
        ctx.fillText(d.name, d.x + padX, d.y + padY + titlePx * 0.85);

        ctx.fillStyle = d.color || '#06B6D4';
        ctx.font = `600 ${subPx}px "JetBrains Mono", monospace`;
        ctx.fillText(
          `${formatInt(d.sectorCount)} Sectors · ${formatInt(d.blockCount)} Blocks · ${formatInt(d.subBlockCount)} Sub-Blocks · ${formatInt(d.fileCount)} Files`,
          d.x + padX,
          d.y + padY + titlePx + subPx * 1.35,
        );

        ctx.fillStyle = 'rgba(238, 241, 248, 0.06)';
        ctx.font = `700 ${Math.round(42 / zoom)}px "JetBrains Mono", monospace`;
        ctx.textAlign = 'center';
        ctx.fillText(
          `D${idx + 1} // ${formatInt(d.fileCount)} FILES`,
          d.x + d.w / 2,
          d.y + d.h * 0.62,
        );
        ctx.textAlign = 'left';

        ctx.restore();
      } else {
        const headerPx = Math.max(24, Math.round(20 / zoom));
        ctx.fillStyle = '#EEF1F8';
        ctx.textAlign = 'left';
        ctx.font = `700 ${headerPx}px "IBM Plex Sans Arabic", sans-serif`;
        ctx.fillText(`${d.name}  (${formatInt(d.fileCount)})`, d.x + 28, d.y + 38);
      }
    });

    // 4. Level 2: Sectors
    if (lod >= 2) {
      const secColorByDistrict = new Map<string, string>();
      layout.districts.forEach((d) => secColorByDistrict.set(d.id, d.color || '#06B6D4'));
      ctx.textAlign = 'left';
      layout.sectors.forEach((sec) => {
        if (
          sec.x + sec.w < viewLeft ||
          sec.x > viewRight ||
          sec.y + sec.h < viewTop ||
          sec.y > viewBottom
        ) {
          return;
        }
        ctx.fillStyle = 'rgba(11, 15, 20, 0.85)';
        ctx.strokeStyle = '#2B394D';
        ctx.lineWidth = 1.5 / zoom;
        roundedRect(ctx, sec.x, sec.y, sec.w, sec.h, 8);
        ctx.fill();
        ctx.stroke();

        ctx.fillStyle = sec.color || secColorByDistrict.get(sec.districtId) || '#06B6D4';
        ctx.font = '600 12px "JetBrains Mono", monospace';
        ctx.fillText(`${sec.name}/`, sec.x + 14, sec.y + 19);
      });
    }

    // 5. Level 3: Blocks + Sub-Blocks
    if (lod >= 3) {
      ctx.textAlign = 'left';
      layout.blocks.forEach((blk) => {
        if (
          blk.x + blk.w < viewLeft ||
          blk.x > viewRight ||
          blk.y + blk.h < viewTop ||
          blk.y > viewBottom
        ) {
          return;
        }
        ctx.fillStyle = '#0E131A';
        ctx.strokeStyle = '#1E293B';
        ctx.lineWidth = 1 / zoom;
        roundedRect(ctx, blk.x, blk.y, blk.w, blk.h, 6);
        ctx.fill();
        ctx.stroke();

        ctx.fillStyle = '#94A3B8';
        ctx.font = '500 9px "JetBrains Mono", monospace';
        ctx.fillText(`${blk.name}/`, blk.x + 8, blk.y + 13);
      });

      layout.subBlocks.forEach((sub) => {
        if (
          sub.x + sub.w < viewLeft ||
          sub.x > viewRight ||
          sub.y + sub.h < viewTop ||
          sub.y > viewBottom
        ) {
          return;
        }
        ctx.fillStyle = '#0B0F14';
        ctx.strokeStyle = '#1E293B';
        ctx.lineWidth = 0.8 / zoom;
        roundedRect(ctx, sub.x, sub.y, sub.w, sub.h, 4);
        ctx.fill();
        ctx.stroke();

        ctx.fillStyle = '#94A3B8';
        ctx.font = '500 7px "JetBrains Mono", monospace';
        ctx.fillText(`${sub.name}/`, sub.x + 5, sub.y + 11);
      });
    }

    // 6. File buildings (footprints at LOD 3, clipped labels at LOD 4)
    let visibleCount = 0;
    const q = this.query;
    const buildingLimit = 6000;
    let drawnBuildings = 0;
    if (lod >= 3) {
      for (let i = 0; i < layout.buildings.length; i++) {
        const b = layout.buildings[i];
        if (b.x + b.w < viewLeft || b.x > viewRight || b.y + b.h < viewTop || b.y > viewBottom) {
          continue;
        }
        visibleCount++;
        const isSelected = b.id === this.selectedId;
        const isHovered = b.id === this.hoverId;
        const screenW = b.w * zoom;
        const screenH = b.h * zoom;
        if (!isSelected && !isHovered && (screenW < 1.5 || screenH < 1.5)) {
          continue;
        }
        if (!isSelected && !isHovered && drawnBuildings >= buildingLimit) {
          continue;
        }
        drawnBuildings++;
        const isMatch = !q || `${b.name}\n${b.path}\n${b.relPath}`.toLowerCase().includes(q);

        ctx.globalAlpha = isMatch ? 1 : 0.18;

        if (screenW < 5 || screenH < 5) {
          ctx.fillStyle = isSelected ? '#EEF1F8' : b.color || '#94A3B8';
          ctx.fillRect(b.x, b.y, b.w, b.h);
          continue;
        }

        // 2.5D shadow
        ctx.fillStyle = '#05070A';
        ctx.fillRect(b.x - 1.5, b.y + 2, b.w, b.h);

        // Building box
        ctx.fillStyle = isSelected ? '#161E29' : isHovered ? '#1D2735' : b.fill || '#1A2230';
        ctx.strokeStyle = isSelected ? '#EEF1F8' : b.color || '#94A3B8';
        ctx.lineWidth = (isSelected ? 2 : 1) / zoom;
        roundedRect(ctx, b.x, b.y, b.w, b.h, 3);
        ctx.fill();
        ctx.stroke();

        if (lod === 4 && screenW >= 24 && screenH >= 16) {
          ctx.save();
          ctx.beginPath();
          ctx.rect(b.x + 2, b.y + 1, b.w - 4, b.h - 2);
          ctx.clip();

          ctx.fillStyle = b.color || '#94A3B8';
          ctx.fillRect(b.x + 4, b.y + 5, 4, 4);

          ctx.textAlign = 'left';
          ctx.fillStyle = '#EEF1F8';
          ctx.font = '500 7.5px "JetBrains Mono", monospace';
          ctx.fillText(b.name, b.x + 11, b.y + 10);

          ctx.fillStyle = '#94A3B8';
          ctx.font = '400 6.5px "JetBrains Mono", monospace';
          ctx.fillText(formatBytes(b.size), b.x + 11, b.y + 18);

          ctx.restore();
        }
      }
      ctx.globalAlpha = 1;
    }

    ctx.restore();

    const total = layout.buildings.length;
    const visible = lod <= 2 ? total : visibleCount;
    this.emitHud({ zoomPct: Math.round(zoom * 100), lod, visible, total });
    this.drawMini(w, h, layout);
  }

  private emitHud(hud: MapHud): void {
    const prev = this.lastHud;
    if (
      prev &&
      prev.zoomPct === hud.zoomPct &&
      prev.lod === hud.lod &&
      prev.visible === hud.visible &&
      prev.total === hud.total
    ) {
      return;
    }
    this.lastHud = hud;
    this.cb.onHud(hud);
  }

  private drawMini(viewW: number, viewH: number, layout: MapLayout | null): void {
    const mini = this.mini;
    const ctx = this.mctx;
    if (!mini || !ctx) return;
    const mw = mini.width;
    const mh = mini.height;
    ctx.clearRect(0, 0, mw, mh);
    ctx.fillStyle = '#0B0F14';
    ctx.fillRect(0, 0, mw, mh);

    if (!layout) return;
    const sx = mw / layout.worldW;
    const sy = mh / layout.worldH;
    layout.districts.forEach((d) => {
      ctx.fillStyle = 'rgba(22, 30, 41, 0.9)';
      ctx.strokeStyle = d.color || '#06B6D4';
      ctx.lineWidth = 1;
      ctx.fillRect(d.x * sx, d.y * sy, d.w * sx, d.h * sy);
      ctx.strokeRect(d.x * sx, d.y * sy, d.w * sx, d.h * sy);
    });

    const vw = (viewW / this.cam.zoom) * sx;
    const vh = (viewH / this.cam.zoom) * sy;
    const vx = this.cam.x * sx - vw / 2;
    const vy = this.cam.y * sy - vh / 2;
    ctx.strokeStyle = '#EEF1F8';
    ctx.lineWidth = 1.5;
    ctx.strokeRect(vx, vy, Math.max(2, vw), Math.max(2, vh));
  }

  // ---- input handlers -----------------------------------------------------

  private screenToWorld(clientX: number, clientY: number): { wx: number; wy: number } {
    const rect = this.canvas.getBoundingClientRect();
    return {
      wx: this.cam.x + (clientX - rect.left - rect.width / 2) / this.cam.zoom,
      wy: this.cam.y + (clientY - rect.top - rect.height / 2) / this.cam.zoom,
    };
  }

  private hitTest(clientX: number, clientY: number): MapBuilding | null {
    if (!this.layout) return null;
    const { wx, wy } = this.screenToWorld(clientX, clientY);
    const list = this.layout.buildings;
    for (let i = list.length - 1; i >= 0; i--) {
      const b = list[i];
      if (wx >= b.x && wx <= b.x + b.w && wy >= b.y && wy <= b.y + b.h) return b;
    }
    return null;
  }

  private onWheel = (e: WheelEvent): void => {
    e.preventDefault();
    this.anim = null;
    const rect = this.canvas.getBoundingClientRect();
    const factor = e.deltaY < 0 ? 1.15 : 0.87;
    const zoom = clamp(this.cam.zoom * factor, MIN_ZOOM, MAX_ZOOM);
    if (zoom === this.cam.zoom) return;
    const mx = e.clientX - rect.left - rect.width / 2;
    const my = e.clientY - rect.top - rect.height / 2;
    const wx = this.cam.x + mx / this.cam.zoom;
    const wy = this.cam.y + my / this.cam.zoom;
    this.cam = {
      zoom,
      x: clamp(wx - mx / zoom, 0, this.worldW),
      y: clamp(wy - my / zoom, 0, this.worldH),
    };
    this.requestDraw();
  };

  private onPointerDown = (e: PointerEvent): void => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    this.anim = null;
    this.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    try {
      this.canvas.setPointerCapture(e.pointerId);
    } catch {
      // capture unavailable (e.g. synthetic events)
    }
    if (this.pointers.size === 1) {
      this.panLast = { x: e.clientX, y: e.clientY };
      this.moved = false;
      this.pinch = null;
    } else if (this.pointers.size === 2) {
      this.moved = true;
      this.panLast = null;
      const pts = [...this.pointers.values()];
      const dx = pts[0].x - pts[1].x;
      const dy = pts[0].y - pts[1].y;
      const dist = Math.max(1, Math.hypot(dx, dy));
      const midX = (pts[0].x + pts[1].x) / 2;
      const midY = (pts[0].y + pts[1].y) / 2;
      const anchor = this.screenToWorld(midX, midY);
      this.pinch = { dist, zoom: this.cam.zoom, anchor };
    }
  };

  private onPointerMove = (e: PointerEvent): void => {
    const tracked = this.pointers.get(e.pointerId);
    if (!tracked) {
      // hover (mouse only, no buttons pressed)
      if (e.pointerType === 'mouse' && e.buttons === 0 && getLod(this.cam.zoom) >= 3) {
        const hit = this.hitTest(e.clientX, e.clientY);
        const next = hit ? hit.id : null;
        if (next !== this.hoverId) {
          this.hoverId = next;
          this.canvas.style.cursor = hit ? 'pointer' : 'grab';
          this.requestDraw();
        }
      }
      return;
    }
    tracked.x = e.clientX;
    tracked.y = e.clientY;

    if (this.pointers.size >= 2 && this.pinch) {
      const pts = [...this.pointers.values()].slice(0, 2);
      const dx = pts[0].x - pts[1].x;
      const dy = pts[0].y - pts[1].y;
      const dist = Math.max(1, Math.hypot(dx, dy));
      const midX = (pts[0].x + pts[1].x) / 2;
      const midY = (pts[0].y + pts[1].y) / 2;
      const rect = this.canvas.getBoundingClientRect();
      const zoom = clamp((this.pinch.zoom * dist) / this.pinch.dist, MIN_ZOOM, MAX_ZOOM);
      this.cam = {
        zoom,
        x: clamp(
          this.pinch.anchor.wx - (midX - rect.left - rect.width / 2) / zoom,
          0,
          this.worldW,
        ),
        y: clamp(
          this.pinch.anchor.wy - (midY - rect.top - rect.height / 2) / zoom,
          0,
          this.worldH,
        ),
      };
      this.requestDraw();
      return;
    }

    if (this.panLast) {
      const dx = e.clientX - this.panLast.x;
      const dy = e.clientY - this.panLast.y;
      if (Math.abs(dx) > 0 || Math.abs(dy) > 0) {
        if (Math.abs(dx) > 2 || Math.abs(dy) > 2) this.moved = true;
        this.cam = {
          ...this.cam,
          x: clamp(this.cam.x - dx / this.cam.zoom, 0, this.worldW),
          y: clamp(this.cam.y - dy / this.cam.zoom, 0, this.worldH),
        };
        this.panLast = { x: e.clientX, y: e.clientY };
        if (this.hoverId) {
          this.hoverId = null;
          this.canvas.style.cursor = 'grab';
        }
        this.requestDraw();
      }
    }
  };

  private onPointerUp = (e: PointerEvent): void => {
    if (!this.pointers.has(e.pointerId)) return;
    this.pointers.delete(e.pointerId);
    try {
      this.canvas.releasePointerCapture(e.pointerId);
    } catch {
      // ignore
    }
    if (this.pointers.size < 2) this.pinch = null;
    if (this.pointers.size === 1) {
      const only = [...this.pointers.values()][0];
      this.panLast = { x: only.x, y: only.y };
      return;
    }
    if (this.pointers.size === 0) {
      const wasClick = !this.moved && e.type === 'pointerup';
      this.panLast = null;
      if (wasClick && getLod(this.cam.zoom) >= 3) {
        const hit = this.hitTest(e.clientX, e.clientY);
        if (hit) {
          this.selectedId = hit.id;
          this.cb.onSelect(hit.id);
          this.requestDraw();
        }
      }
      this.moved = false;
    }
  };

  private onPointerLeave = (): void => {
    if (this.pointers.size === 0 && this.hoverId) {
      this.hoverId = null;
      this.requestDraw();
    }
  };

  private onMiniClick = (e: MouseEvent): void => {
    if (!this.mini) return;
    const rect = this.mini.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const fx = clamp((e.clientX - rect.left) / rect.width, 0, 1);
    const fy = clamp((e.clientY - rect.top) / rect.height, 0, 1);
    this.anim = null;
    this.cam = { ...this.cam, x: fx * this.worldW, y: fy * this.worldH };
    this.requestDraw();
  };

  private onWindowResize = (): void => {
    this.resize();
  };
}
