// Phase 5 — standalone interactive CAD viewer window (`cad-*` Tauri window).
// Loads a real DWG/DXF through the Rust CAD engine, renders a 60 fps viewport
// frame on Canvas 2D with layer control, OSNAP measuring, revision clouds,
// notes, persistent markups, exports, print, converter picking and adaptive
// prewarm controls. In a plain browser (`?cad=<path>`) it renders an honest
// desktop-only state and never pretends to run the engine.

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
} from 'react';
import { Icon } from '../../components/Icon';
import { RasdLogoSvg } from '../../components/RasdLogoSvg';
import { bridge, isTauri } from '../../lib/bridge';
import { applyDocumentLang, isLang, LANG_STORAGE_KEY, pick } from '../../lib/i18n';
import { useAppStore } from '../../stores/app';
import { usePhase6Store } from '../../stores/phase6Store';
import { QuickPrintModal } from '../print/QuickPrintModal';
import type {
  CadBBox4,
  CadConverterMissingDto,
  CadDocumentDto,
  CadExportOptions,
  CadLoadState,
  CadMarkup,
  CadPoint,
  CadPrewarmStatus,
  CadResourceMode,
  CadWindowContext,
  Lang,
} from '../../lib/types';
import { decodeCadFrame, type CadFrame } from './cadBuffer';
import {
  errorMessage,
  fileNameOf,
  formatArea,
  formatBytes,
  formatCoordinate,
  formatLength,
  measureDistance,
  measurePolygonArea,
  measurePolygonPerimeter,
} from './cadFormat';
import {
  drawCadBackgroundAndGrid,
  drawCadGeometry,
  drawCadImages,
  drawCadOverlay,
  normalizeBackground,
  screenToWorld,
  worldToScreen,
  type CadBackground,
  type CadCamera,
  type CadPreview,
  type CadWorldRect,
  type LoadedCadRasterImage,
} from './cadRender';
import type { CadBlockHighlightDto, CadPickedBlockDto } from './cadQsTypes';
import { CadLayersSidebar } from './CadLayersSidebar';
import { CadLayoutsSwitcher } from './CadLayoutsSwitcher';
import { CadQuantityScheduleModal } from './CadQuantityScheduleModal';
import { ConverterPickerModal } from './ConverterPickerModal';

export interface CadViewerPageProps {
  context: CadWindowContext;
}

type Phase = 'loading' | 'ready' | 'converterMissing' | 'error';
type CadTool = 'pan' | 'select' | 'zoom' | 'crop' | 'distance' | 'area' | 'cloud' | 'note';
type MeasureTool = 'crop' | 'distance' | 'area' | 'cloud' | 'note';

interface ScreenPoint {
  x: number;
  y: number;
}

interface ViewportSize {
  width: number;
  height: number;
}

interface SceneSnapshot {
  canvas: HTMLCanvasElement;
  camera: CadCamera;
  bounds: CadWorldRect;
  background: CadBackground;
  monochrome: boolean;
  showText: boolean;
}

interface Interaction {
  kind: 'distance' | 'polygon';
  points: CadPoint[];
}

interface PanDrag {
  mode: 'pan';
  pointerId: number;
  startScreen: ScreenPoint;
  startCamera: { cx: number; cy: number };
  moved: boolean;
}

interface ZoomDrag {
  mode: 'zoom';
  pointerId: number;
  startScreen: ScreenPoint;
  moved: boolean;
}

type DragState = PanDrag | ZoomDrag | null;

interface PressState {
  pointerId: number;
  tool: MeasureTool;
  startScreen: ScreenPoint;
  startRaw: CadPoint;
  startWorld: CadPoint | null;
  resolved: boolean;
  released: boolean;
  releaseScreen: ScreenPoint | null;
  releaseRaw: CadPoint | null;
  moved: boolean;
  completing: boolean;
}

interface LocalToast {
  id: number;
  kind: 'success' | 'info' | 'warning' | 'error';
  message: string;
}

interface LatestState {
  phase: Phase;
  doc: CadDocumentDto | null;
  activeSpace: string;
  visibleLayers: Set<string>;
  background: CadBackground;
  monochrome: boolean;
  showText: boolean;
  osnapEnabled: boolean;
  tool: CadTool;
  markups: CadMarkup[];
  markupsDirty: boolean;
  selectedMarkupId: string | null;
  lang: Lang;
  noteAnchor: CadPoint | null;
  noteDraft: string;
  cropBounds: CadWorldRect | null;
  modalOpen: boolean;
}

interface ToolDef {
  id: CadTool;
  icon: string;
  ar: string;
  en: string;
}

const TOOL_DEFS: ToolDef[] = [
  { id: 'pan', icon: 'pan_tool', ar: 'تحريك', en: 'Pan' },
  { id: 'select', icon: 'ads_click', ar: 'تحديد / حصر', en: 'Select / QS' },
  { id: 'zoom', icon: 'zoom_in', ar: 'تكبير نافذة', en: 'Zoom window' },
  { id: 'crop', icon: 'crop', ar: 'قص وتصدير', en: 'Window export' },
  { id: 'distance', icon: 'straighten', ar: 'مسافة', en: 'Distance' },
  { id: 'area', icon: 'square_foot', ar: 'مساحة', en: 'Area' },
  { id: 'cloud', icon: 'cloud', ar: 'سحابة مراجعة', en: 'Revision cloud' },
  { id: 'note', icon: 'sticky_note_2', ar: 'ملاحظة', en: 'Note' },
];

const BG_OPTIONS: Array<{ id: CadBackground; icon: string; ar: string; en: string }> = [
  { id: 'dark', icon: 'dark_mode', ar: 'داكن', en: 'Dark' },
  { id: 'light', icon: 'light_mode', ar: 'فاتح', en: 'Light' },
  { id: 'blueprint', icon: 'architecture', ar: 'مخطط', en: 'Blueprint' },
];

function isMeasureTool(tool: CadTool): tool is MeasureTool {
  return tool === 'crop' || tool === 'distance' || tool === 'area' || tool === 'cloud' || tool === 'note';
}

function initialLang(): Lang {
  try {
    const raw = localStorage.getItem(LANG_STORAGE_KEY);
    if (isLang(raw)) return raw;
  } catch {
    // storage unavailable — default to Arabic
  }
  return 'ar';
}

function formatCount(n: number): string {
  try {
    return new Intl.NumberFormat('en-US').format(Number.isFinite(n) ? n : 0);
  } catch {
    return String(n);
  }
}

function extentsForSpace(doc: CadDocumentDto, spaceName: string): CadBBox4 | null {
  const wanted = spaceName.trim().toLowerCase();
  const space = doc.spaces.find((s) => s.name.trim().toLowerCase() === wanted);
  return space?.extents ?? doc.extents;
}

function computeFitCamera(ext: CadBBox4 | null, size: ViewportSize): CadCamera {
  const w = Math.max(size.width, 1);
  const h = Math.max(size.height, 1);
  if (!ext || !ext.every((n) => Number.isFinite(n))) {
    return { cx: 0, cy: 0, scale: 1 };
  }
  const [minX, minY, maxX, maxY] = ext;
  const cx = (minX + maxX) / 2;
  const cy = (minY + maxY) / 2;
  const dx = Math.abs(maxX - minX);
  const dy = Math.abs(maxY - minY);
  if (dx < 1e-12 && dy < 1e-12) {
    return { cx, cy, scale: Math.max(1e-6, Math.min(w, h) / 40) };
  }
  const sx = dx > 1e-12 ? w / (dx * 1.12) : Infinity;
  const sy = dy > 1e-12 ? h / (dy * 1.12) : Infinity;
  let scale = Math.min(sx, sy);
  if (!Number.isFinite(scale) || scale <= 0) scale = 1;
  return { cx, cy, scale: Math.max(scale, 1e-12) };
}

function focusCameraForMarkup(
  markup: CadMarkup,
  spaceExtents: CadBBox4 | null,
  size: ViewportSize,
): CadCamera {
  const base = computeFitCamera(spaceExtents, size);
  const baseScale = base.scale > 0 ? base.scale : 1;
  const w = Math.max(size.width, 1);
  const h = Math.max(size.height, 1);
  let pts = markup.points ?? [];
  if ((markup.kind === 'cloud' || markup.kind === 'revision_cloud') && pts.length === 2) {
    const [a, b] = pts;
    pts = [
      [a[0], a[1]],
      [b[0], a[1]],
      [b[0], b[1]],
      [a[0], b[1]],
    ];
  }
  if (pts.length === 0) return base;
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const p of pts) {
    if (!Number.isFinite(p[0]) || !Number.isFinite(p[1])) continue;
    if (p[0] < minX) minX = p[0];
    if (p[1] < minY) minY = p[1];
    if (p[0] > maxX) maxX = p[0];
    if (p[1] > maxY) maxY = p[1];
  }
  if (!Number.isFinite(minX) || !Number.isFinite(minY)) return base;
  const cx = (minX + maxX) / 2;
  const cy = (minY + maxY) / 2;
  const dx = maxX - minX;
  const dy = maxY - minY;
  if (dx < 1e-9 && dy < 1e-9) {
    return { cx, cy, scale: Math.min(baseScale * 8, baseScale * 4) };
  }
  const sx = dx > 1e-9 ? w / (dx * 1.7) : Infinity;
  const sy = dy > 1e-9 ? h / (dy * 1.7) : Infinity;
  let scale = Math.min(sx, sy);
  if (!Number.isFinite(scale) || scale <= 0) scale = baseScale * 2;
  scale = Math.min(baseScale * 120, Math.max(baseScale * 0.25, scale));
  return { cx, cy, scale };
}

function rectCorners(a: CadPoint, b: CadPoint): CadPoint[] {
  const minX = Math.min(a[0], b[0]);
  const maxX = Math.max(a[0], b[0]);
  const minY = Math.min(a[1], b[1]);
  const maxY = Math.max(a[1], b[1]);
  return [
    [minX, minY],
    [maxX, minY],
    [maxX, maxY],
    [minX, maxY],
  ];
}

function worldRectOf(a: CadPoint, b: CadPoint): CadWorldRect {
  return {
    minX: Math.min(a[0], b[0]),
    minY: Math.min(a[1], b[1]),
    maxX: Math.max(a[0], b[0]),
    maxY: Math.max(a[1], b[1]),
  };
}

function modeName(mode: string, lang: Lang): string {
  switch (mode) {
    case 'auto':
      return pick(lang, 'تلقائي', 'Auto');
    case 'eco':
      return pick(lang, 'اقتصادي', 'Eco');
    case 'performance':
      return pick(lang, 'أداء', 'Performance');
    case 'balanced':
      return pick(lang, 'متوازن', 'Balanced');
    default:
      return mode;
  }
}

function snapKindLabel(kind: string | null, lang: Lang): string {
  switch (kind) {
    case 'endpoint':
      return pick(lang, 'نهاية', 'Endpoint');
    case 'midpoint':
      return pick(lang, 'منتصف', 'Midpoint');
    case 'center':
      return pick(lang, 'مركز', 'Center');
    default:
      return '';
  }
}

function toolHintText(
  tool: CadTool,
  lang: Lang,
  interaction: Interaction | null,
  noteOpen: boolean,
): string {
  switch (tool) {
    case 'pan':
      return pick(
        lang,
        'اسحب للتحريك • عجلة الفأرة للتكبير • Space + سحب للتحريك من أي أداة',
        'Drag to pan • Mouse wheel to zoom • Space + drag pans from any tool',
      );
    case 'select':
      return pick(
        lang,
        'انقر على أي بلوك لتحديده وعرض خيارات Select Similar وحصر الكميات',
        'Click any block to inspect, Select Similar, and count quantities',
      );
    case 'zoom':
      return pick(
        lang,
        'اسحب إطاراً لتكبير المنطقة • انقر نقرة واحدة للتكبير حول النقطة',
        'Drag a window to zoom into an area • Single click zooms in around the point',
      );
    case 'crop':
      return pick(
        lang,
        'اسحب نافذة على الجزء المطلوب لتصديره كـ Vector PDF أو PNG فائق الدقة • Esc للإلغاء',
        'Drag a window over any region to export as Vector PDF or Ultra-HD PNG • Esc cancels',
      );
    case 'distance':
      return interaction?.kind === 'distance' && interaction.points.length === 1
        ? pick(
            lang,
            'انقر النقطة الثانية لإكمال القياس • Esc للإلغاء',
            'Click the second point to finish measuring • Esc cancels',
          )
        : pick(
            lang,
            'انقر نقطة البداية ثم نقطة النهاية • التقاط تلقائي للنهايات والمنتصفات والمراكز',
            'Click a start point then an end point • Auto-snaps to endpoints, midpoints and centers',
          );
    case 'area':
      return interaction?.kind === 'polygon' && interaction.points.length >= 1
        ? pick(
            lang,
            'انقر لإضافة رؤوس • Enter أو زر الفأرة الأيمن أو النقر المزدوج للإنهاء • Esc للإلغاء',
            'Click to add vertices • Enter, right-click or double-click finishes • Esc cancels',
          )
        : pick(
            lang,
            'اسحب مستطيلاً للمساحة • أو انقر نقطة البداية لتكوين مضلع بالنقرات',
            'Drag a rectangle to measure area • Or click a start point to draw a polygon vertex by vertex',
          );
    case 'cloud':
      return pick(
        lang,
        'اسحب مستطيلاً لسحابة مراجعة • أو انقر لوضع سحابة قياسية حول النقطة',
        'Drag a rectangle for a revision cloud • Or click to place a standard cloud around the point',
      );
    case 'note':
      return noteOpen
        ? pick(lang, 'اكتب الملاحظة ثم اضغط Enter للحفظ • Esc للإلغاء', 'Type the note and press Enter to save • Esc cancels')
        : pick(lang, 'انقر على الرسم لتثبيت نقطة الملاحظة', 'Click on the drawing to anchor a note');
    default:
      return '';
  }
}

const BTN_BASE =
  'inline-flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-sm border font-label text-label-md whitespace-nowrap transition-colors disabled:opacity-40 disabled:cursor-not-allowed';
const GHOST_BTN = `${BTN_BASE} bg-surface-container-high border-outline text-on-surface hover:border-secondary hover:text-secondary disabled:hover:border-outline disabled:hover:text-on-surface`;
const PRIMARY_BTN = `${BTN_BASE} bg-primary border-primary text-on-primary hover:bg-primary-container hover:border-primary-container hover:text-on-primary-container disabled:hover:bg-primary disabled:hover:text-on-primary`;
const CLOSE_BTN =
  'inline-flex items-center justify-center gap-1 px-2 py-1.5 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-error hover:border-error font-label text-label-md whitespace-nowrap transition-colors shrink-0 disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:text-on-surface-variant disabled:hover:border-outline';
const ICON_BTN =
  'inline-flex items-center justify-center w-8 h-8 rounded-sm text-on-surface-variant hover:text-secondary hover:bg-surface-container-high transition-colors shrink-0 disabled:opacity-40 disabled:cursor-not-allowed';

function Spinner({ className = 'w-3.5 h-3.5' }: { className?: string }) {
  return (
    <span
      className={`inline-block shrink-0 rounded-full border-2 border-current border-t-transparent animate-spin ${className}`}
      aria-hidden="true"
    />
  );
}

export function CadViewerPage({ context }: CadViewerPageProps) {
  const browserOnly = context.label === 'browser' || !isTauri();

  // Local language (the standalone window does not bootstrap the main app shell).
  const [lang, setLang] = useState<Lang>(initialLang);
  const quickPrint = usePhase6Store((s) => s.quickPrint);
  const closeQuickPrint = usePhase6Store((s) => s.closeQuickPrint);
  const appToasts = useAppStore((s) => s.toasts);
  const dismissAppToast = useAppStore((s) => s.dismissToast);
  useEffect(() => {
    applyDocumentLang(lang);
    useAppStore.getState().setLang(lang);
    document.documentElement.style.backgroundColor = '#0B0F14';
    document.body.style.backgroundColor = '#0B0F14';
    try {
      localStorage.setItem(LANG_STORAGE_KEY, lang);
    } catch {
      // storage unavailable — document language still applied
    }
  }, [lang]);

  // Document lifecycle.
  const [phase, setPhase] = useState<Phase>('loading');
  const [doc, setDoc] = useState<CadDocumentDto | null>(null);
  const [missing, setMissing] = useState<CadConverterMissingDto | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  // View configuration.
  const [activeSpace, setActiveSpace] = useState('Model');
  const [visibleLayers, setVisibleLayers] = useState<Set<string>>(() => new Set());
  const [background, setBackground] = useState<CadBackground>('dark');
  const [monochrome, setMonochrome] = useState(false);
  const [showText, setShowText] = useState(true);
  const [osnapEnabled, setOsnapEnabled] = useState(true);
  const [tool, setTool] = useState<CadTool>('pan');

  // Markups.
  const [markups, setMarkups] = useState<CadMarkup[]>([]);
  const [selectedMarkupId, setSelectedMarkupId] = useState<string | null>(null);
  const [markupsDirty, setMarkupsDirty] = useState(false);
  const [savingMarkups, setSavingMarkups] = useState(false);
  const [clearingMarkups, setClearingMarkups] = useState(false);
  const [clearConfirmOpen, setClearConfirmOpen] = useState(false);
  const [focusNonce, setFocusNonce] = useState(0);

  // Adaptive prewarm + overlays.
  const [prewarm, setPrewarm] = useState<CadPrewarmStatus | null>(null);
  const [modeBusy, setModeBusy] = useState(false);
  const [converterOpen, setConverterOpen] = useState(false);
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const [frameReady, setFrameReady] = useState(false);
  const [frameError, setFrameError] = useState<string | null>(null);
  const [noteAnchor, setNoteAnchor] = useState<CadPoint | null>(null);
  const [noteDraft, setNoteDraft] = useState('');
  const [cropBounds, setCropBounds] = useState<CadWorldRect | null>(null);
  const [qsModalOpen, setQsModalOpen] = useState(false);
  const [pickedBlock, setPickedBlock] = useState<CadPickedBlockDto | null>(null);
  const [selectedBlocks, setSelectedBlocks] = useState<CadBlockHighlightDto[]>([]);
  const [focusedBlockIdx, setFocusedBlockIdx] = useState(0);
  const [toasts, setToasts] = useState<LocalToast[]>([]);
  const spaceImagesRef = useRef<LoadedCadRasterImage[]>([]);
  const selectedBlocksRef = useRef<CadBlockHighlightDto[]>([]);
  const focusedBlockIdxRef = useRef(0);
  selectedBlocksRef.current = selectedBlocks;
  focusedBlockIdxRef.current = focusedBlockIdx;

  // Canvas / camera refs (mutated at 60 fps without React re-renders).
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const cameraRef = useRef<CadCamera>({ cx: 0, cy: 0, scale: 1 });
  const baseScaleRef = useRef(1);
  const sizeRef = useRef<ViewportSize>({ width: 0, height: 0 });
  const dprRef = useRef(1);
  const frameRef = useRef<CadFrame | null>(null);
  const frameCameraRef = useRef<CadCamera | null>(null);
  const sceneCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const sceneSnapRef = useRef<SceneSnapshot | null>(null);
  const rafDrawRef = useRef<number | null>(null);
  const drawFnRef = useRef<() => void>(() => undefined);
  const mountedRef = useRef(true);

  // Overlay DOM readouts updated directly on the draw frame.
  const zoomRef = useRef<HTMLSpanElement | null>(null);
  const coordsRef = useRef<HTMLSpanElement | null>(null);
  const hintRef = useRef<HTMLDivElement | null>(null);
  const liveRef = useRef<HTMLDivElement | null>(null);

  // Latest render values readable from stable async callbacks/effects.
  const latestRef = useRef<LatestState>({
    phase: 'loading',
    doc: null,
    activeSpace: 'Model',
    visibleLayers: new Set(),
    background: 'dark',
    monochrome: false,
    showText: true,
    osnapEnabled: true,
    tool: 'pan',
    markups: [],
    markupsDirty: false,
    selectedMarkupId: null,
    lang,
    noteAnchor: null,
    noteDraft: '',
    cropBounds: null,
    modalOpen: false,
  });
  latestRef.current = {
    phase,
    doc,
    activeSpace,
    visibleLayers,
    background,
    monochrome,
    showText,
    osnapEnabled,
    tool,
    markups,
    markupsDirty,
    selectedMarkupId,
    lang,
    noteAnchor,
    noteDraft,
    cropBounds,
    modalOpen: converterOpen || clearConfirmOpen || qsModalOpen || Boolean(quickPrint),
  };

  // Interaction refs.
  const interactionRef = useRef<Interaction | null>(null);
  const marqueeRef = useRef<CadWorldRect | null>(null);
  const zoomRectRef = useRef<{ x0: number; y0: number; x1: number; y1: number } | null>(null);
  const dragRef = useRef<DragState>(null);
  const pressRef = useRef<PressState | null>(null);
  const cursorWorldRef = useRef<CadPoint | null>(null);
  const cursorScreenRef = useRef<ScreenPoint | null>(null);
  const latestRawWorldRef = useRef<CadPoint | null>(null);
  const snapRef = useRef<CadPoint | null>(null);
  const snapKindRef = useRef<string | null>(null);
  const snapSeqRef = useRef(0);
  const snapTimerRef = useRef<number | null>(null);
  const lastHoverSnapAtRef = useRef(0);
  const spaceHeldRef = useRef(false);

  // Lifecycle / viewport request refs.
  const bootedRef = useRef(false);
  const loadSeqRef = useRef(0);
  const viewportGenRef = useRef(0);
  const viewportInFlightRef = useRef(false);
  const viewportQueuedRef = useRef(false);
  const viewportTimerRef = useRef<number | null>(null);
  const lastViewportAtRef = useRef(0);
  const prevPhaseRef = useRef<Phase>('loading');
  const prevDocRef = useRef<CadDocumentDto | null>(null);
  const prevSpaceRef = useRef('');
  const prevConfigSigRef = useRef('');
  const skipAutoFitRef = useRef(false);
  const frameFetchRef = useRef<(gen: number) => void>(() => undefined);
  const keyHandlerRef = useRef<(e: KeyboardEvent) => void>(() => undefined);
  const wheelHandlerRef = useRef<(e: WheelEvent) => void>(() => undefined);
  const finalizePolygonRef = useRef<() => void>(() => undefined);
  const deleteMarkupRef = useRef<(id: string) => void>(() => undefined);
  const markupSeqRef = useRef(0);
  const toastSeqRef = useRef(0);
  const toastTimersRef = useRef<Map<number, number>>(new Map());

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // Local toasts -------------------------------------------------------------
  const dismissToast = useCallback((id: number) => {
    const timer = toastTimersRef.current.get(id);
    if (timer != null) {
      window.clearTimeout(timer);
      toastTimersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const pushToast = useCallback((kind: LocalToast['kind'], message: string) => {
    const id = ++toastSeqRef.current;
    setToasts((prev) => [...prev.slice(-3), { id, kind, message }]);
    const timer = window.setTimeout(() => {
      toastTimersRef.current.delete(id);
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 5600);
    toastTimersRef.current.set(id, timer);
  }, []);

  useEffect(
    () => () => {
      toastTimersRef.current.forEach((timer) => window.clearTimeout(timer));
      toastTimersRef.current.clear();
    },
    [],
  );

  // Canvas draw scheduling ---------------------------------------------------
  const scheduleDraw = useCallback(() => {
    if (rafDrawRef.current != null) return;
    rafDrawRef.current = requestAnimationFrame(() => {
      rafDrawRef.current = null;
      drawFnRef.current();
    });
  }, []);

  useEffect(() => {
    scheduleDraw();
  }, [cropBounds, scheduleDraw]);

  const resizeCanvas = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const width = Math.max(1, Math.round(rect.width || canvas.clientWidth || 1));
    const height = Math.max(1, Math.round(rect.height || canvas.clientHeight || 1));
    const dpr = Math.max(1, Math.min(window.devicePixelRatio || 1, 3));
    sizeRef.current = { width, height };
    dprRef.current = dpr;
    const bw = Math.max(1, Math.round(width * dpr));
    const bh = Math.max(1, Math.round(height * dpr));
    if (canvas.width !== bw || canvas.height !== bh) {
      canvas.width = bw;
      canvas.height = bh;
    }
    scheduleDraw();
  }, [scheduleDraw]);

  function renderSceneSnapshot(
    frame: CadFrame,
    cam: CadCamera,
    size: ViewportSize,
    dpr: number,
    background: CadBackground,
    monochrome: boolean,
    showText: boolean,
  ): SceneSnapshot | null {
    if (size.width < 1 || size.height < 1 || !(cam.scale > 0)) return null;
    let sc = sceneCanvasRef.current;
    if (!sc) {
      sc = document.createElement('canvas');
      sceneCanvasRef.current = sc;
    }
    const bw = Math.max(1, Math.round(size.width * dpr));
    const bh = Math.max(1, Math.round(size.height * dpr));
    if (sc.width !== bw || sc.height !== bh) {
      sc.width = bw;
      sc.height = bh;
    }
    const sctx = sc.getContext('2d');
    if (!sctx) return null;
    sctx.setTransform(1, 0, 0, 1, 0, 0);
    sctx.clearRect(0, 0, bw, bh);
    sctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    drawCadImages(sctx, spaceImagesRef.current, cam, size.width, size.height);
    drawCadGeometry(sctx, frame, cam, size.width, size.height, {
      background,
      monochrome,
      showText,
    });
    const halfW = size.width / 2 / cam.scale;
    const halfH = size.height / 2 / cam.scale;
    const snap: SceneSnapshot = {
      canvas: sc,
      camera: { cx: cam.cx, cy: cam.cy, scale: cam.scale },
      bounds: {
        minX: cam.cx - halfW,
        minY: cam.cy - halfH,
        maxX: cam.cx + halfW,
        maxY: cam.cy + halfH,
      },
      background,
      monochrome,
      showText,
    };
    sceneSnapRef.current = snap;
    return snap;
  }

  function drawNow(): void {
    const canvas = canvasRef.current;
    const ls = latestRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const size = sizeRef.current;
    if (size.width < 1 || size.height < 1) return;
    const dpr = dprRef.current;
    const cam = cameraRef.current;
    const bg = normalizeBackground(ls.background);
    const unitLabel = ls.doc?.unitLabel ?? '';
    const unitScale = ls.doc?.unitScale ?? 1;
    const inter = interactionRef.current;
    const cursor = cursorWorldRef.current;

    let preview: CadPreview | null = null;
    if (inter?.kind === 'distance' && inter.points.length >= 1) {
      preview = { kind: 'distance', points: [inter.points[0]], cursor };
    } else if (inter?.kind === 'polygon' && inter.points.length >= 1) {
      preview = { kind: 'polygon', points: inter.points, cursor };
    } else if (ls.tool === 'note' && ls.noteAnchor) {
      preview = {
        kind: 'note',
        points: [ls.noteAnchor],
        label: ls.noteDraft.trim() || pick(ls.lang, 'ملاحظة', 'Note'),
      };
    }

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    // 1. Crisp live background + grid (always 60-120fps).
    drawCadBackgroundAndGrid(ctx, cam, size.width, size.height, bg);

    // 2. Offscreen sceneCanvas instant affine blit (< 1ms during pan/zoom).
    let snap = sceneSnapRef.current;
    if (
      frameRef.current &&
      (!snap ||
        snap.background !== bg ||
        snap.monochrome !== ls.monochrome ||
        snap.showText !== ls.showText)
    ) {
      snap = renderSceneSnapshot(
        frameRef.current,
        frameCameraRef.current ?? cam,
        size,
        dpr,
        bg,
        ls.monochrome,
        ls.showText,
      );
    }
    if (snap && snap.canvas.width > 0 && snap.canvas.height > 0) {
      const tl = worldToScreen(cam, snap.bounds.minX, snap.bounds.maxY, size);
      const br = worldToScreen(cam, snap.bounds.maxX, snap.bounds.minY, size);
      const dw = br.x - tl.x;
      const dh = br.y - tl.y;
      if (Number.isFinite(dw) && Number.isFinite(dh) && dw > 0.5 && dh > 0.5) {
        ctx.drawImage(snap.canvas, tl.x, tl.y, dw, dh);
      }
    }

    // 3. Crisp live vector overlays (markups, OSNAP, crop rect, zoom rect).
    drawCadOverlay(ctx, cam, size.width, size.height, bg, {
      markups: ls.markups,
      activeSpace: ls.activeSpace,
      selectedMarkupId: ls.selectedMarkupId,
      lang: ls.lang,
      unitLabel,
      unitScale,
      preview,
      snap: snapRef.current,
      snapKind: snapKindRef.current,
      marquee: ls.tool === 'crop' ? null : marqueeRef.current,
      cropRect: ls.tool === 'crop' && marqueeRef.current ? marqueeRef.current : ls.cropBounds,
      zoomRect: zoomRectRef.current,
      selectedBlocks: selectedBlocksRef.current,
      focusedBlockIndex: focusedBlockIdxRef.current,
    });

    // DOM readouts (no React re-render per pointer move).
    const baseScale = baseScaleRef.current > 0 ? baseScaleRef.current : 1;
    if (zoomRef.current) {
      zoomRef.current.textContent = `${Math.round((cam.scale / baseScale) * 100)}%`;
    }
    if (coordsRef.current) {
      const p: CadPoint = cursor ?? [cam.cx, cam.cy];
      coordsRef.current.textContent = `X ${formatCoordinate(p[0])}  Y ${formatCoordinate(p[1])}`;
    }
    if (hintRef.current) {
      const snapText = snapKindRef.current ? ` • ${snapKindLabel(snapKindRef.current, ls.lang)}` : '';
      hintRef.current.textContent =
        toolHintText(ls.tool, ls.lang, inter, Boolean(ls.noteAnchor)) + snapText;
    }
    if (liveRef.current) {
      let live = '';
      if (inter?.kind === 'distance' && inter.points.length >= 1 && cursor) {
        const m = measureDistance(inter.points[0], cursor);
        live = `L ${formatLength(m.length, unitLabel, unitScale)}   ΔX ${formatCoordinate(m.dx)}   ΔY ${formatCoordinate(m.dy)}   ∠ ${m.angleDeg.toFixed(1)}°`;
      } else if (inter?.kind === 'polygon' && inter.points.length >= 2) {
        const pts = cursor ? [...inter.points, cursor] : inter.points;
        const perim = measurePolygonPerimeter(pts, pts.length >= 3);
        live = `Area ${formatArea(measurePolygonArea(pts), unitLabel, unitScale)}   •   P ${formatLength(perim, unitLabel, unitScale)}   •   ${pts.length} pts`;
      } else if (ls.tool === 'crop' && marqueeRef.current) {
        const r = marqueeRef.current;
        const w = Math.abs(r.maxX - r.minX);
        const h = Math.abs(r.maxY - r.minY);
        live = `${formatLength(w, unitLabel, unitScale)} × ${formatLength(h, unitLabel, unitScale)}   •   Area ${formatArea(w * h, unitLabel, unitScale)}`;
      }
      liveRef.current.textContent = live;
      liveRef.current.hidden = !live;
    }
  }
  drawFnRef.current = drawNow;

  // Viewport frame fetching (padded, LOD, serialized with sequence guard) ---
  const fetchViewport = useCallback(
    async (gen: number) => {
      const ls = latestRef.current;
      const docNow = ls.doc;
      const canvas = canvasRef.current;
      if (ls.phase !== 'ready' || !docNow || !canvas) return;
      if (typeof bridge.cad?.viewportBuffer !== 'function') return;
      const size = sizeRef.current;
      if (size.width < 1 || size.height < 1) return;
      viewportInFlightRef.current = true;
      lastViewportAtRef.current = performance.now();
      const cam = { ...cameraRef.current };
      const snapSize = { ...size };
      const snapDpr = dprRef.current;
      const pad = 1.15;
      const halfW = ((snapSize.width / 2) / Math.max(cam.scale, 1e-12)) * pad;
      const halfH = ((snapSize.height / 2) / Math.max(cam.scale, 1e-12)) * pad;
      const bounds = {
        minX: cam.cx - halfW,
        minY: cam.cy - halfH,
        maxX: cam.cx + halfW,
        maxY: cam.cy + halfH,
      };
      const req = {
        space: ls.activeSpace || docNow.defaultSpace,
        bounds,
        visibleLayers: Array.from(ls.visibleLayers),
        monochrome: ls.monochrome,
        showText: ls.showText,
        lod: true,
        unitsPerPx: 1 / Math.max(cam.scale, 1e-12),
      };
      try {
        const bytes = await bridge.cad.viewportBuffer(docNow.sha1, req);
        if (gen !== viewportGenRef.current) return;
        if (latestRef.current.doc?.sha1 !== docNow.sha1) return;
        const frame = decodeCadFrame(bytes);
        const lsNow = latestRef.current;
        frameRef.current = frame;
        frameCameraRef.current = cam;
        renderSceneSnapshot(
          frame,
          cam,
          snapSize,
          snapDpr,
          normalizeBackground(lsNow.background),
          lsNow.monochrome,
          lsNow.showText,
        );
        if (mountedRef.current) {
          setFrameReady(true);
          setFrameError(null);
        }
        scheduleDraw();
      } catch (e) {
        if (gen === viewportGenRef.current && mountedRef.current) {
          setFrameError(errorMessage(e));
        }
      } finally {
        viewportInFlightRef.current = false;
        if (viewportQueuedRef.current) {
          viewportQueuedRef.current = false;
          frameFetchRef.current(viewportGenRef.current);
        }
      }
    },
    [scheduleDraw],
  );
  frameFetchRef.current = (gen: number) => {
    void fetchViewport(gen);
  };

  const scheduleViewportFetch = useCallback(
    (immediate = false) => {
      const ls = latestRef.current;
      if (ls.phase !== 'ready' || !ls.doc) return;
      viewportGenRef.current += 1;
      const gen = viewportGenRef.current;
      if (immediate) {
        if (viewportTimerRef.current != null) {
          window.clearTimeout(viewportTimerRef.current);
          viewportTimerRef.current = null;
        }
        if (viewportInFlightRef.current) {
          viewportQueuedRef.current = true;
          return;
        }
        void fetchViewport(gen);
        return;
      }
      // Debounce crisp backend refreshes during continuous pan/zoom so the
      // offscreen sceneCanvas blit stays locked at 60-120fps without IPC stalls.
      if (viewportTimerRef.current != null) {
        window.clearTimeout(viewportTimerRef.current);
      }
      viewportTimerRef.current = window.setTimeout(() => {
        viewportTimerRef.current = null;
        if (viewportInFlightRef.current) viewportQueuedRef.current = true;
        else frameFetchRef.current(viewportGenRef.current);
      }, 100);
    },
    [fetchViewport],
  );

  // Document loading ---------------------------------------------------------
  function clearInteractionRefs(releasePointer = false): void {
    const press = pressRef.current;
    const drag = dragRef.current;
    if (releasePointer) {
      const canvas = canvasRef.current;
      try {
        if (press) canvas?.releasePointerCapture(press.pointerId);
        if (drag) canvas?.releasePointerCapture(drag.pointerId);
      } catch {
        // pointer capture already released
      }
    }
    pressRef.current = null;
    dragRef.current = null;
    interactionRef.current = null;
    marqueeRef.current = null;
    zoomRectRef.current = null;
    snapRef.current = null;
    snapKindRef.current = null;
    snapSeqRef.current += 1;
    if (snapTimerRef.current != null) {
      window.clearTimeout(snapTimerRef.current);
      snapTimerRef.current = null;
    }
  }

  function cancelActiveInteraction(): void {
    clearInteractionRefs(true);
    cursorWorldRef.current = null;
    latestRawWorldRef.current = null;
    cursorScreenRef.current = null;
    setNoteAnchor(null);
    setNoteDraft('');
    setCropBounds(null);
    scheduleDraw();
  }

  async function applyLoadState(state: CadLoadState, seq: number): Promise<void> {
    if (state.status === 'converterMissing') {
      if (seq !== loadSeqRef.current) return;
      frameRef.current = null;
      frameCameraRef.current = null;
      sceneSnapRef.current = null;
      clearInteractionRefs(false);
      setDoc(null);
      setMissing(state.missing);
      setLoadError(null);
      setFrameReady(false);
      setFrameError(null);
      setPhase('converterMissing');
      return;
    }

    const nextDoc = state.document;
    let loadedMarkups: CadMarkup[] = [];
    let markupError: string | null = null;
    try {
      loadedMarkups = await bridge.cad.loadMarkups(nextDoc.sha1);
    } catch (e) {
      markupError = errorMessage(e);
    }
    if (seq !== loadSeqRef.current) return;

    frameRef.current = null;
    frameCameraRef.current = null;
    sceneSnapRef.current = null;
    clearInteractionRefs(false);
    cursorWorldRef.current = null;
    latestRawWorldRef.current = null;
    cursorScreenRef.current = null;
    skipAutoFitRef.current = false;

    const defaultSpace = nextDoc.defaultSpace || nextDoc.spaces[0]?.name || 'Model';
    setDoc(nextDoc);
    setMissing(null);
    setLoadError(null);
    setActiveSpace(defaultSpace);
    setVisibleLayers(new Set(nextDoc.layers.filter((l) => l.visible).map((l) => l.name)));
    setMarkups(loadedMarkups);
    setSelectedMarkupId(null);
    setMarkupsDirty(false);
    setNoteAnchor(null);
    setNoteDraft('');
    setClearConfirmOpen(false);
    setTool('pan');
    setFrameReady(false);
    setFrameError(null);
    setPhase('ready');

    if (markupError) {
      pushToast(
        'warning',
        pick(
          lang,
          `تعذّر تحميل القياسات المحفوظة: ${markupError}`,
          `Could not load saved markups: ${markupError}`,
        ),
      );
    }
  }

  async function loadFromBackend(kind: 'initial' | 'cacheReload' | 'converter'): Promise<void> {
    if (browserOnly) return;
    const seq = ++loadSeqRef.current;
    setLoadError(null);
    setMissing(null);
    setPhase('loading');
    clearInteractionRefs(true);
    setNoteAnchor(null);
    setNoteDraft('');
    try {
      const state =
        kind === 'initial'
          ? await bridge.cad.loadDocument(context.path)
          : await bridge.cad.clearCacheReload(context.path);
      if (seq !== loadSeqRef.current) return;
      await applyLoadState(state, seq);
      if (kind === 'cacheReload' && state.status === 'ready') {
        pushToast(
          'success',
          pick(
            lang,
            'تم مسح الذاكرة المؤقتة وإعادة تحميل الرسم.',
            'Cache cleared and the drawing was reloaded.',
          ),
        );
      }
    } catch (e) {
      if (seq !== loadSeqRef.current) return;
      setLoadError(errorMessage(e));
      setPhase('error');
    }
  }

  // Camera helpers -----------------------------------------------------------
  function clampCameraScale(scale: number): number {
    const base = baseScaleRef.current > 0 ? baseScaleRef.current : 1;
    const min = Math.max(base * 0.02, 1e-12);
    const max = Math.max(base * 400, 1e-6);
    return Math.min(max, Math.max(min, scale));
  }

  function zoomAtScreen(sx: number, sy: number, factor: number): void {
    const cam = cameraRef.current;
    const size = sizeRef.current;
    if (size.width < 1 || size.height < 1) return;
    const before = screenToWorld(cam, sx, sy, size);
    const next = clampCameraScale(cam.scale * factor);
    if (next === cam.scale) return;
    cameraRef.current = {
      cx: before[0] - (sx - size.width / 2) / next,
      cy: before[1] + (sy - size.height / 2) / next,
      scale: next,
    };
    scheduleDraw();
    scheduleViewportFetch(false);
  }

  function fitCurrentSpace(): void {
    const ls = latestRef.current;
    const docNow = ls.doc;
    if (!docNow) return;
    resizeCanvas();
    const cam = computeFitCamera(extentsForSpace(docNow, ls.activeSpace), sizeRef.current);
    cameraRef.current = cam;
    baseScaleRef.current = cam.scale > 0 ? cam.scale : 1;
    scheduleDraw();
    scheduleViewportFetch(true);
  }

  wheelHandlerRef.current = (e: WheelEvent) => {
    if (latestRef.current.phase !== 'ready') return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    e.preventDefault();
    const rect = canvas.getBoundingClientRect();
    const sx = Math.min(Math.max(e.clientX - rect.left, 0), Math.max(rect.width, 1));
    const sy = Math.min(Math.max(e.clientY - rect.top, 0), Math.max(rect.height, 1));
    const delta = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY;
    const factor = Math.exp(-delta * 0.0015);
    zoomAtScreen(sx, sy, factor);
  };

  // Markup models ------------------------------------------------------------
  function makeMarkup(
    kind: string,
    points: CadPoint[],
    label: string,
    value: number | null,
  ): CadMarkup {
    const ls = latestRef.current;
    const space = ls.activeSpace || ls.doc?.defaultSpace || 'Model';
    return {
      id: `m-${Date.now().toString(36)}-${(++markupSeqRef.current).toString(36)}`,
      kind,
      space,
      points,
      value,
      label,
      layer: null,
      createdAt: new Date().toISOString(),
    };
  }

  function commitMarkup(
    kind: string,
    points: CadPoint[],
    label: string,
    value: number | null,
  ): CadMarkup {
    const markup = makeMarkup(kind, points, label, value);
    setMarkups((prev) => [...prev, markup]);
    setMarkupsDirty(true);
    setSelectedMarkupId(markup.id);
    return markup;
  }

  function deleteMarkupById(id: string): void {
    if (!latestRef.current.markups.some((m) => m.id === id)) return;
    setMarkups((prev) => prev.filter((m) => m.id !== id));
    setMarkupsDirty(true);
    setSelectedMarkupId((prev) => (prev === id ? null : prev));
  }
  deleteMarkupRef.current = deleteMarkupById;

  function focusMarkup(markup: CadMarkup): void {
    const ls = latestRef.current;
    const docNow = ls.doc;
    if (!docNow) return;
    const targetRaw = markup.space?.trim() ?? '';
    const actual = targetRaw
      ? docNow.spaces.find((s) => s.name.toLowerCase() === targetRaw.toLowerCase())?.name ?? null
      : null;
    clearInteractionRefs(true);
    setNoteAnchor(null);
    setNoteDraft('');
    setSelectedMarkupId(markup.id);
    if (actual && actual.toLowerCase() !== ls.activeSpace.toLowerCase()) {
      skipAutoFitRef.current = true;
      setActiveSpace(actual);
    }
    setFocusNonce((n) => n + 1);
  }

  async function handleSaveMarkups(): Promise<void> {
    const ls = latestRef.current;
    const docNow = ls.doc;
    if (!docNow || savingMarkups || !markupsDirty) return;
    setSavingMarkups(true);
    try {
      const saved = await bridge.cad.saveMarkups(docNow.sha1, ls.activeSpace, ls.markups);
      if (!mountedRef.current) return;
      setMarkups(saved);
      setMarkupsDirty(false);
      setSelectedMarkupId((prev) => (prev && saved.some((m) => m.id === prev) ? prev : null));
      scheduleDraw();
      pushToast(
        'success',
        pick(
          lang,
          `تم حفظ ${saved.length} من القياسات والملاحظات.`,
          `Saved ${saved.length} measurement(s) and note(s).`,
        ),
      );
    } catch (e) {
      pushToast(
        'error',
        `${pick(lang, 'تعذّر حفظ القياسات', 'Could not save markups')}: ${errorMessage(e)}`,
      );
    } finally {
      if (mountedRef.current) setSavingMarkups(false);
    }
  }

  async function performClearMarkups(): Promise<void> {
    const docNow = latestRef.current.doc;
    if (!docNow || clearingMarkups) return;
    setClearingMarkups(true);
    try {
      await bridge.cad.clearMarkups(docNow.sha1);
      if (!mountedRef.current) return;
      setMarkups([]);
      setMarkupsDirty(false);
      setSelectedMarkupId(null);
      setClearConfirmOpen(false);
      scheduleDraw();
      pushToast(
        'info',
        pick(
          lang,
          'تم مسح كل القياسات والملاحظات المحفوظة.',
          'All saved measurements and notes were cleared.',
        ),
      );
    } catch (e) {
      pushToast(
        'error',
        `${pick(lang, 'تعذّر مسح القياسات', 'Could not clear markups')}: ${errorMessage(e)}`,
      );
    } finally {
      if (mountedRef.current) setClearingMarkups(false);
    }
  }

  function saveNoteDraft(): void {
    const anchor = noteAnchor;
    const text = noteDraft.trim();
    if (!anchor || !text) return;
    commitMarkup('note', [anchor], text, null);
    setNoteAnchor(null);
    setNoteDraft('');
    snapRef.current = null;
    snapKindRef.current = null;
    scheduleDraw();
  }

  // Export / print / external actions ---------------------------------------
  function buildExportOptions(cropOverride?: CadWorldRect | null): CadExportOptions {
    const ls = latestRef.current;
    return {
      space: ls.activeSpace,
      visibleLayers: Array.from(ls.visibleLayers),
      background: normalizeBackground(ls.background),
      monochrome: ls.monochrome,
      showText: ls.showText,
      extents: cropOverride ?? null,
    };
  }

  async function handleExport(
    kind: 'pdf' | 'png' | 'print',
    cropOverride?: CadWorldRect | null,
  ): Promise<void> {
    const ls = latestRef.current;
    const docNow = ls.doc;
    if (!docNow || actionBusy) return;
    setActionBusy(kind);
    try {
      const opts = buildExportOptions(cropOverride);
      const res =
        kind === 'pdf'
          ? await bridge.cad.exportPdf(docNow.sha1, opts)
          : kind === 'png'
            ? await bridge.cad.exportPng(docNow.sha1, opts)
            : await bridge.cad.print(docNow.sha1, opts);
      if (!mountedRef.current) return;
      const isCrop = Boolean(cropOverride);
      const prefix =
        kind === 'pdf'
          ? isCrop
            ? pick(lang, 'تم تصدير نافذة PDF متجهي', 'Window Vector PDF exported')
            : pick(lang, 'تم تصدير PDF', 'PDF exported')
          : kind === 'png'
            ? isCrop
              ? pick(lang, 'تم تصدير نافذة PNG فائق الدقة', 'Window Ultra-HD PNG exported')
              : pick(lang, 'تم تصدير PNG فائق الدقة', 'Ultra-HD PNG exported')
            : isCrop
              ? pick(lang, 'تم إرسال نافذة الرسم للطباعة', 'Window region sent to printer')
              : pick(lang, 'تم إرسال الرسم للطباعة', 'Drawing sent to printer');
      pushToast(
        'success',
        `${prefix}: ${fileNameOf(res.path)} • ${formatBytes(res.bytes)} • ${res.engine}`,
      );
    } catch (e) {
      const prefix =
        kind === 'print'
          ? pick(lang, 'فشلت الطباعة', 'Print failed')
          : pick(lang, 'فشل التصدير', 'Export failed');
      pushToast('error', `${prefix}: ${errorMessage(e)}`);
    } finally {
      if (mountedRef.current) setActionBusy(null);
    }
  }

  async function handleOpenInAutoCad(): Promise<void> {
    const docNow = latestRef.current.doc;
    if (!docNow || actionBusy) return;
    setActionBusy('autocad');
    try {
      await bridge.cad.openInAutoCad(docNow.path);
      if (!mountedRef.current) return;
      pushToast(
        'info',
        pick(
          lang,
          'تم فتح الرسم في تطبيق CAD الافتراضي.',
          'Opened the drawing in the default CAD application.',
        ),
      );
    } catch (e) {
      pushToast(
        'error',
        `${pick(lang, 'تعذّر فتح الرسم في AutoCAD', 'Could not open in AutoCAD')}: ${errorMessage(e)}`,
      );
    } finally {
      if (mountedRef.current) setActionBusy(null);
    }
  }

  async function handleClearCacheReload(): Promise<void> {
    const ls = latestRef.current;
    if (actionBusy) return;
    if (ls.markupsDirty) {
      pushToast(
        'info',
        pick(
          lang,
          'لديك قياسات غير محفوظة. احفظ القياسات أولاً ثم أعد المحاولة.',
          'You have unsaved markups. Save them before clearing the cache and reloading.',
        ),
      );
      return;
    }
    setActionBusy('reload');
    try {
      await loadFromBackend('cacheReload');
    } finally {
      if (mountedRef.current) setActionBusy(null);
    }
  }

  function handleConverterApplied(): void {
    setConverterOpen(false);
    setActionBusy('reload');
    void loadFromBackend('converter').finally(() => {
      if (mountedRef.current) setActionBusy(null);
    });
  }

  async function handleOpenMissingExternal(): Promise<void> {
    const m = missing;
    if (!m || actionBusy) return;
    setActionBusy('external');
    try {
      await bridge.platform.openExternal(m.path);
      if (!mountedRef.current) return;
      pushToast(
        'info',
        pick(
          lang,
          'تم فتح الملف في التطبيق الافتراضي.',
          'Opened the file in the default application.',
        ),
      );
    } catch (e) {
      pushToast(
        'error',
        `${pick(lang, 'تعذّر فتح الملف', 'Could not open the file')}: ${errorMessage(e)}`,
      );
    } finally {
      if (mountedRef.current) setActionBusy(null);
    }
  }

  function releaseViewerResources(): void {
    loadSeqRef.current += 1;
    viewportGenRef.current += 1;
    viewportQueuedRef.current = false;
    snapSeqRef.current += 1;
    if (rafDrawRef.current != null) {
      cancelAnimationFrame(rafDrawRef.current);
      rafDrawRef.current = null;
    }
    if (snapTimerRef.current != null) {
      window.clearTimeout(snapTimerRef.current);
      snapTimerRef.current = null;
    }
    if (viewportTimerRef.current != null) {
      window.clearTimeout(viewportTimerRef.current);
      viewportTimerRef.current = null;
    }
    frameRef.current = null;
    frameCameraRef.current = null;
    sceneSnapRef.current = null;
    if (sceneCanvasRef.current) {
      sceneCanvasRef.current.width = 0;
      sceneCanvasRef.current.height = 0;
      sceneCanvasRef.current = null;
    }
    pressRef.current = null;
    dragRef.current = null;
    interactionRef.current = null;
    marqueeRef.current = null;
    zoomRectRef.current = null;
    snapRef.current = null;
    snapKindRef.current = null;
    const canvas = canvasRef.current;
    if (canvas) {
      canvas.width = 0;
      canvas.height = 0;
    }
  }

  async function handleClose(): Promise<void> {
    releaseViewerResources();
    if (browserOnly) {
      const url = new URL(window.location.href);
      url.searchParams.delete('cad');
      window.location.assign(url.toString());
      return;
    }
    if (actionBusy === 'close') return;
    setActionBusy('close');
    try {
      await bridge.cad.closeViewer();
    } catch (e) {
      try {
        const { getCurrentWindow } = await import('@tauri-apps/api/window');
        const win = getCurrentWindow();
        await win.close().catch(() => win.destroy());
        return;
      } catch {
        // fallback close failed — surface original error
      }
      if (mountedRef.current) {
        setActionBusy(null);
        pushToast(
          'error',
          `${pick(lang, 'تعذّر إغلاق العارض', 'Could not close the viewer')}: ${errorMessage(e)}`,
        );
      }
    }
  }

  async function handleModeChange(mode: CadResourceMode): Promise<void> {
    if (modeBusy) return;
    setModeBusy(true);
    try {
      const next = await bridge.cad.setResourceMode(mode);
      if (!mountedRef.current) return;
      setPrewarm(next);
      pushToast(
        'success',
        pick(
          lang,
          `تم ضبط وضع الموارد على «${modeName(mode, lang)}» (الفعّال: ${modeName(next.mode, lang)}).`,
          `Resource mode set to "${modeName(mode, lang)}" (effective: ${modeName(next.mode, lang)}).`,
        ),
      );
    } catch (e) {
      pushToast(
        'error',
        `${pick(lang, 'تعذّر تغيير وضع الموارد', 'Could not change resource mode')}: ${errorMessage(e)}`,
      );
    } finally {
      if (mountedRef.current) setModeBusy(false);
    }
  }

  // Snapping + press state machine ------------------------------------------
  async function freshSnap(raw: CadPoint): Promise<CadPoint> {
    const ls = latestRef.current;
    const docNow = ls.doc;
    if (!docNow || ls.phase !== 'ready' || !ls.osnapEnabled) return raw;
    const cam = cameraRef.current;
    try {
      const res = await bridge.cad.osnap(docNow.sha1, {
        space: ls.activeSpace,
        x: raw[0],
        y: raw[1],
        radius: 13 / Math.max(cam.scale, 1e-12),
        visibleLayers: Array.from(ls.visibleLayers),
      });
      if (res && Number.isFinite(res.x) && Number.isFinite(res.y)) return [res.x, res.y];
    } catch {
      // OSNAP is best-effort; fall back to the raw cursor point.
    }
    return raw;
  }

  async function runHoverSnap(): Promise<void> {
    const ls = latestRef.current;
    const docNow = ls.doc;
    const raw = latestRawWorldRef.current;
    if (!docNow || ls.phase !== 'ready' || !raw) return;
    if (!isMeasureTool(ls.tool) || !ls.osnapEnabled) {
      snapRef.current = null;
      snapKindRef.current = null;
      cursorWorldRef.current = raw;
      scheduleDraw();
      return;
    }
    lastHoverSnapAtRef.current = performance.now();
    const seq = ++snapSeqRef.current;
    const cam = cameraRef.current;
    try {
      const res = await bridge.cad.osnap(docNow.sha1, {
        space: ls.activeSpace,
        x: raw[0],
        y: raw[1],
        radius: 13 / Math.max(cam.scale, 1e-12),
        visibleLayers: Array.from(ls.visibleLayers),
      });
      if (seq !== snapSeqRef.current) return;
      if (res && Number.isFinite(res.x) && Number.isFinite(res.y)) {
        cursorWorldRef.current = [res.x, res.y];
        snapRef.current = [res.x, res.y];
        snapKindRef.current = res.kind;
      } else {
        cursorWorldRef.current = latestRawWorldRef.current ?? raw;
        snapRef.current = null;
        snapKindRef.current = null;
      }
      scheduleDraw();
    } catch {
      if (seq === snapSeqRef.current) {
        cursorWorldRef.current = latestRawWorldRef.current ?? raw;
        snapRef.current = null;
        snapKindRef.current = null;
        scheduleDraw();
      }
    }
  }

  function requestHoverSnap(raw: CadPoint): void {
    latestRawWorldRef.current = raw;
    if (snapTimerRef.current != null) return;
    const wait = Math.max(0, 36 - (performance.now() - lastHoverSnapAtRef.current));
    if (wait <= 0) {
      void runHoverSnap();
      return;
    }
    snapTimerRef.current = window.setTimeout(() => {
      snapTimerRef.current = null;
      void runHoverSnap();
    }, wait);
  }

  function updatePressPreview(press: PressState): void {
    if (
      !press.startWorld ||
      !press.moved ||
      (press.tool !== 'area' && press.tool !== 'cloud' && press.tool !== 'crop')
    ) {
      marqueeRef.current = null;
      return;
    }
    const cursor = cursorWorldRef.current;
    marqueeRef.current = cursor ? worldRectOf(press.startWorld, cursor) : null;
  }

  function finalizePolygon(pointsOverride?: CadPoint[]): void {
    const inter = interactionRef.current;
    const rawPts =
      pointsOverride ?? (inter && inter.kind === 'polygon' ? inter.points : null);
    if (!rawPts || rawPts.length < 3) return;
    const pts: CadPoint[] = [];
    for (const p of rawPts) {
      const last = pts[pts.length - 1];
      if (!last || Math.hypot(p[0] - last[0], p[1] - last[1]) > 1e-12) pts.push(p);
    }
    if (
      pts.length > 3 &&
      Math.hypot(pts[0][0] - pts[pts.length - 1][0], pts[0][1] - pts[pts.length - 1][1]) <= 1e-12
    ) {
      pts.pop();
    }
    if (pts.length < 3) return;
    interactionRef.current = null;
    marqueeRef.current = null;
    commitMarkup('polygon', pts, '', measurePolygonArea(pts));
    scheduleDraw();
  }
  finalizePolygonRef.current = () => finalizePolygon();

  function completePress(
    pressTool: MeasureTool,
    start: CadPoint,
    end: CadPoint,
    isDrag: boolean,
  ): void {
    if (pressTool === 'crop') {
      marqueeRef.current = null;
      interactionRef.current = null;
      if (isDrag) {
        const rect = worldRectOf(start, end);
        if (Math.abs(rect.maxX - rect.minX) > 1e-9 && Math.abs(rect.maxY - rect.minY) > 1e-9) {
          setCropBounds(rect);
        }
      }
      scheduleDraw();
      return;
    }

    if (pressTool === 'distance') {
      const cur = interactionRef.current;
      if (cur && cur.kind === 'distance' && cur.points.length === 1) {
        const first = cur.points[0];
        interactionRef.current = null;
        commitMarkup('distance', [first, start], '', measureDistance(first, start).length);
        cursorWorldRef.current = start;
        snapRef.current = start;
      } else {
        interactionRef.current = { kind: 'distance', points: [start] };
        cursorWorldRef.current = start;
        snapRef.current = start;
      }
      marqueeRef.current = null;
      scheduleDraw();
      return;
    }

    if (pressTool === 'note') {
      interactionRef.current = null;
      marqueeRef.current = null;
      snapRef.current = null;
      snapKindRef.current = null;
      cursorWorldRef.current = start;
      setNoteAnchor(start);
      setNoteDraft('');
      scheduleDraw();
      return;
    }

    if (pressTool === 'area') {
      marqueeRef.current = null;
      if (isDrag) {
        const rect = rectCorners(start, end);
        interactionRef.current = null;
        snapRef.current = null;
        snapKindRef.current = null;
        commitMarkup('area', rect, '', measurePolygonArea(rect));
        scheduleDraw();
        return;
      }
      const cur = interactionRef.current;
      let pts: CadPoint[] = cur && cur.kind === 'polygon' ? cur.points : [];
      const scale = cameraRef.current.scale;
      if (pts.length >= 3) {
        const first = pts[0];
        if (Math.hypot(first[0] - start[0], first[1] - start[1]) * scale <= 11) {
          finalizePolygon(pts);
          return;
        }
      }
      const last = pts[pts.length - 1];
      if (!last || Math.hypot(last[0] - start[0], last[1] - start[1]) * scale > 4) {
        pts = [...pts, start];
      }
      interactionRef.current = { kind: 'polygon', points: pts };
      cursorWorldRef.current = start;
      snapRef.current = start;
      scheduleDraw();
      return;
    }

    // Revision cloud: drag rectangle or click-place default 132×72 px.
    marqueeRef.current = null;
    interactionRef.current = null;
    const corners = isDrag
      ? rectCorners(start, end)
      : (() => {
          const scale = Math.max(cameraRef.current.scale, 1e-12);
          const hw = 66 / scale;
          const hh = 36 / scale;
          return rectCorners([start[0] - hw, start[1] - hh], [start[0] + hw, start[1] + hh]);
        })();
    cursorWorldRef.current = start;
    snapRef.current = null;
    snapKindRef.current = null;
    commitMarkup('cloud', corners, '', null);
    scheduleDraw();
  }

  async function finishReleasedPress(press: PressState): Promise<void> {
    if (press.completing || !press.resolved || !press.startWorld) return;
    if (pressRef.current !== press) return;
    press.completing = true;
    const pressTool = press.tool;
    const start = press.startWorld;
    let end = start;
    const drag = press.moved && (pressTool === 'area' || pressTool === 'cloud' || pressTool === 'crop');
    if (drag && press.releaseRaw) {
      end = await freshSnap(press.releaseRaw);
      if (pressRef.current !== press) return;
    }
    if (pressRef.current === press) pressRef.current = null;
    marqueeRef.current = null;
    completePress(pressTool, start, end, drag);
  }

  // Effects ------------------------------------------------------------------
  useEffect(() => {
    if (browserOnly || bootedRef.current) return;
    bootedRef.current = true;
    void loadFromBackend('initial');
    // Only the fixed window context is loaded once; reloads go through explicit actions.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [browserOnly]);

  useEffect(() => {
    if (browserOnly) return;
    let active = true;
    const poll = (): void => {
      if (!active || document.hidden) return;
      void bridge.cad
        .prewarmStatus()
        .then((status) => {
          if (active) setPrewarm(status);
        })
        .catch(() => {
          // prewarm telemetry is optional; keep the last known status
        });
    };
    poll();
    const timer = window.setInterval(poll, 5000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [browserOnly]);

  // Fit / refetch when document, space or frame-affecting config changes.
  useEffect(() => {
    if (browserOnly || phase !== 'ready' || !doc) {
      prevPhaseRef.current = phase;
      return;
    }
    const fitChanged =
      prevPhaseRef.current !== 'ready' ||
      prevDocRef.current !== doc ||
      prevSpaceRef.current !== activeSpace;
    const configSig = `${Array.from(visibleLayers).sort().join('\u0001')}|${monochrome ? '1' : '0'}|${showText ? '1' : '0'}`;
    const configChanged = prevConfigSigRef.current !== configSig;
    prevPhaseRef.current = 'ready';
    prevDocRef.current = doc;
    prevSpaceRef.current = activeSpace;
    prevConfigSigRef.current = configSig;

    if (fitChanged) {
      frameRef.current = null;
      frameCameraRef.current = null;
      sceneSnapRef.current = null;
      setFrameReady(false);
      setFrameError(null);
      const skipFit = skipAutoFitRef.current;
      skipAutoFitRef.current = false;
      const raf = requestAnimationFrame(() => {
        if (skipFit) {
          // A markup focus request owns the camera for this space switch.
          scheduleDraw();
          return;
        }
        resizeCanvas();
        const cam = computeFitCamera(extentsForSpace(doc, activeSpace), sizeRef.current);
        cameraRef.current = cam;
        baseScaleRef.current = cam.scale > 0 ? cam.scale : 1;
        scheduleDraw();
        scheduleViewportFetch(true);
      });
      return () => cancelAnimationFrame(raf);
    }
    if (configChanged) {
      scheduleDraw();
      scheduleViewportFetch(true);
    }
    return undefined;
  }, [
    phase,
    doc,
    activeSpace,
    visibleLayers,
    monochrome,
    showText,
    browserOnly,
    resizeCanvas,
    scheduleDraw,
    scheduleViewportFetch,
  ]);

  // Fetch & decode cached Space Raster Images (logos, stamps, aerials) for the active space.
  useEffect(() => {
    if (browserOnly || phase !== 'ready' || !doc) {
      spaceImagesRef.current = [];
      return;
    }
    let cancelled = false;
    const vis = Array.from(visibleLayers);
    void bridge.cad
      .spaceImages(doc.sha1, activeSpace, vis)
      .then((list) => {
        if (cancelled) return;
        const loaded: LoadedCadRasterImage[] = list.map((meta) => {
          const el = new Image();
          el.onload = () => {
            if (!cancelled) {
              sceneSnapRef.current = null;
              scheduleDraw();
            }
          };
          el.src = meta.dataUrl;
          return { meta, image: el };
        });
        spaceImagesRef.current = loaded;
        sceneSnapRef.current = null;
        scheduleDraw();
      })
      .catch(() => {
        if (!cancelled) spaceImagesRef.current = [];
      });
    return () => {
      cancelled = true;
    };
  }, [browserOnly, phase, doc, activeSpace, visibleLayers, scheduleDraw]);

  const focusBlockInstance = useCallback(
    (inst: CadBlockHighlightDto) => {
      const size = sizeRef.current;
      if (size.width < 1 || size.height < 1) return;
      const cx = (inst.bbox[0] + inst.bbox[2]) * 0.5;
      const cy = (inst.bbox[1] + inst.bbox[3]) * 0.5;
      const bw = Math.max(Math.abs(inst.bbox[2] - inst.bbox[0]), 1e-4);
      const bh = Math.max(Math.abs(inst.bbox[3] - inst.bbox[1]), 1e-4);
      const targetScale = Math.min(size.width / (bw * 6), size.height / (bh * 6));
      const base = baseScaleRef.current > 0 ? baseScaleRef.current : 1;
      cameraRef.current = {
        cx,
        cy,
        scale: Math.max(base * 0.5, Math.min(base * 200, targetScale)),
      };
      scheduleDraw();
      scheduleViewportFetch(true);
    },
    [scheduleDraw, scheduleViewportFetch],
  );

  const runSelectSimilar = useCallback(
    async (blockName: string, layerFilter: string | null) => {
      const ls = latestRef.current;
      if (!ls.doc) return;
      try {
        const res = await bridge.cad.selectSimilar(ls.doc.sha1, {
          space: ls.activeSpace,
          blockName,
          layerFilter,
          bounds: ls.cropBounds,
          visibleLayers: Array.from(ls.visibleLayers),
        });
        setSelectedBlocks(res.instances);
        setFocusedBlockIdx(0);
        if (res.instances.length > 0) {
          focusBlockInstance(res.instances[0]);
        }
        setPickedBlock((prev) =>
          prev && prev.blockName.toLowerCase() === blockName.toLowerCase()
            ? { ...prev, totalInSpace: res.count }
            : {
                id: res.instances[0]?.id ?? 0,
                blockName,
                layer: layerFilter ?? res.instances[0]?.layer ?? '0',
                layerColor: '#38BDF8',
                insertPt: res.instances[0]?.insertPt ?? [0, 0],
                bbox: res.instances[0]?.bbox ?? [0, 0, 0, 0],
                scale: [1, 1],
                rotationDeg: 0,
                attribs: [],
                totalInSpace: res.count,
              },
        );
        pushToast(
          'info',
          pick(
            ls.lang,
            `تم تحديد ${res.count} نسخة من البلوك ${blockName}`,
            `Selected ${res.count} instances of ${blockName}`,
          ),
        );
        scheduleDraw();
      } catch (err) {
        pushToast('error', errorMessage(err));
      }
    },
    [focusBlockInstance, pushToast, scheduleDraw],
  );

  const stepFocusedBlock = useCallback(
    (delta: number) => {
      const list = selectedBlocksRef.current;
      if (list.length === 0) return;
      const next = (focusedBlockIdxRef.current + delta + list.length) % list.length;
      setFocusedBlockIdx(next);
      focusBlockInstance(list[next]);
      scheduleDraw();
    },
    [focusBlockInstance, scheduleDraw],
  );

  useEffect(() => {
    scheduleDraw();
  }, [selectedBlocks, focusedBlockIdx, scheduleDraw]);

  // Redraw for visual-only changes (background, markups, tool hints, notes).
  useEffect(() => {
    if (browserOnly) return;
    scheduleDraw();
  }, [
    background,
    lang,
    markups,
    selectedMarkupId,
    noteAnchor,
    noteDraft,
    tool,
    activeSpace,
    phase,
    browserOnly,
    scheduleDraw,
  ]);

  // Markup focus: center/fit the selected measurement (switching space if needed).
  useEffect(() => {
    if (browserOnly || focusNonce === 0 || phase !== 'ready' || !doc) return;
    const ls = latestRef.current;
    const markup = ls.markups.find((m) => m.id === ls.selectedMarkupId);
    if (!markup) return;
    const raf = requestAnimationFrame(() => {
      resizeCanvas();
      const spaceNow = latestRef.current.activeSpace || doc.defaultSpace;
      const ext = extentsForSpace(doc, spaceNow);
      const base = computeFitCamera(ext, sizeRef.current);
      baseScaleRef.current = base.scale > 0 ? base.scale : 1;
      cameraRef.current = focusCameraForMarkup(markup, ext, sizeRef.current);
      scheduleDraw();
      scheduleViewportFetch(true);
    });
    return () => cancelAnimationFrame(raf);
  }, [focusNonce, phase, doc, browserOnly, resizeCanvas, scheduleDraw, scheduleViewportFetch]);

  // Canvas mounting: ResizeObserver + DPR backing store + non-passive wheel zoom.
  useEffect(() => {
    if (browserOnly || phase !== 'ready') return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    resizeCanvas();
    const ro = new ResizeObserver(() => {
      resizeCanvas();
      const ls = latestRef.current;
      if (ls.phase === 'ready' && ls.doc) scheduleViewportFetch(false);
    });
    ro.observe(canvas);
    const onWheel = (e: WheelEvent): void => wheelHandlerRef.current(e);
    canvas.addEventListener('wheel', onWheel, { passive: false });
    return () => {
      ro.disconnect();
      canvas.removeEventListener('wheel', onWheel);
    };
  }, [phase, browserOnly, resizeCanvas, scheduleViewportFetch]);

  // Global keyboard shortcuts: Space+drag pan, Esc cancel, Enter/right-click finish polygon.
  useEffect(() => {
    const onDown = (e: KeyboardEvent): void => keyHandlerRef.current(e);
    const onUp = (e: KeyboardEvent): void => {
      if (e.code === 'Space') spaceHeldRef.current = false;
    };
    window.addEventListener('keydown', onDown);
    window.addEventListener('keyup', onUp);
    return () => {
      window.removeEventListener('keydown', onDown);
      window.removeEventListener('keyup', onUp);
      spaceHeldRef.current = false;
    };
  }, []);

  // Frame/DOM buffer & timer cleanup on unmount or OS window unload.
  useEffect(() => {
    const onUnload = (): void => releaseViewerResources();
    window.addEventListener('beforeunload', onUnload);
    return () => {
      window.removeEventListener('beforeunload', onUnload);
      releaseViewerResources();
    };
  }, []);

  keyHandlerRef.current = (e: KeyboardEvent) => {
    const ls = latestRef.current;
    if (e.defaultPrevented) return;
    if (e.key === 'Escape' && usePhase6Store.getState().quickPrint) {
      e.preventDefault();
      usePhase6Store.getState().closeQuickPrint();
      return;
    }
    if (ls.modalOpen) return;
    const target = e.target as HTMLElement | null;
    const editable = Boolean(
      target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable),
    );
    if (editable) return;
    if (e.key === 'F3' && ls.phase === 'ready') {
      e.preventDefault();
      setOsnapEnabled((prev) => {
        const next = !prev;
        if (!next) {
          snapRef.current = null;
          snapKindRef.current = null;
          scheduleDraw();
        }
        return next;
      });
      return;
    }
    if (e.code === 'Space') {
      if (ls.phase === 'ready') {
        spaceHeldRef.current = true;
        e.preventDefault();
      }
      return;
    }
    if (e.key === 'Escape') {
      if (ls.phase === 'ready') {
        e.preventDefault();
        cancelActiveInteraction();
      }
      return;
    }
    if (e.key === 'Enter') {
      if (interactionRef.current?.kind === 'polygon') {
        e.preventDefault();
        finalizePolygonRef.current();
      }
      return;
    }
    if ((e.key === 'Delete' || e.key === 'Backspace') && ls.selectedMarkupId && !interactionRef.current) {
      e.preventDefault();
      deleteMarkupRef.current(ls.selectedMarkupId);
    }
  };

  // Pointer / keyboard handlers ---------------------------------------------
  function eventScreenPoint(e: { clientX: number; clientY: number }): ScreenPoint {
    const canvas = canvasRef.current;
    if (!canvas) return { x: 0, y: 0 };
    const rect = canvas.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  }

  function ensureCanvasSize(): ViewportSize {
    if (sizeRef.current.width < 1 || sizeRef.current.height < 1) resizeCanvas();
    return sizeRef.current;
  }

  function handlePointerDown(e: ReactPointerEvent<HTMLCanvasElement>): void {
    if (browserOnly || e.button === 2) return;
    const ls = latestRef.current;
    if (ls.phase !== 'ready') return;
    const canvas = e.currentTarget;
    const size = ensureCanvasSize();
    const sp = eventScreenPoint(e);
    const raw = screenToWorld(cameraRef.current, sp.x, sp.y, size);
    try {
      canvas.setPointerCapture(e.pointerId);
    } catch {
      // capture is a best-effort nicety
    }
    if (e.button === 1) e.preventDefault();

    const wantPan =
      e.button === 1 || ls.tool === 'pan' || (spaceHeldRef.current && e.button === 0);
    if (wantPan) {
      dragRef.current = {
        mode: 'pan',
        pointerId: e.pointerId,
        startScreen: sp,
        startCamera: { cx: cameraRef.current.cx, cy: cameraRef.current.cy },
        moved: false,
      };
      pressRef.current = null;
      marqueeRef.current = null;
      zoomRectRef.current = null;
      cursorWorldRef.current = null;
      snapRef.current = null;
      snapKindRef.current = null;
      scheduleDraw();
      return;
    }
    if (ls.tool === 'zoom') {
      dragRef.current = {
        mode: 'zoom',
        pointerId: e.pointerId,
        startScreen: sp,
        moved: false,
      };
      zoomRectRef.current = null;
      scheduleDraw();
      return;
    }
    if (ls.tool === 'select') {
      const docNow = ls.doc;
      if (!docNow) return;
      const tol = Math.max(1e-4, 14 / Math.max(cameraRef.current.scale, 1e-12));
      const vis = Array.from(ls.visibleLayers);
      void bridge.cad
        .pickBlock(docNow.sha1, {
          space: ls.activeSpace,
          x: raw[0],
          y: raw[1],
          tolerance: tol,
          visibleLayers: vis,
        })
        .then((hit) => {
          if (!mountedRef.current) return;
          if (!hit) {
            setPickedBlock(null);
            setSelectedBlocks([]);
            setFocusedBlockIdx(0);
            scheduleDraw();
            return;
          }
          setPickedBlock(hit);
          setSelectedBlocks([
            { id: hit.id, insertPt: hit.insertPt, bbox: hit.bbox, layer: hit.layer },
          ]);
          setFocusedBlockIdx(0);
          scheduleDraw();
        })
        .catch(() => {
          // ignore transient pick errors
        });
      return;
    }
    if (!isMeasureTool(ls.tool)) return;

    if (ls.tool === 'note') {
      setNoteAnchor(null);
      setNoteDraft('');
    }
    const press: PressState = {
      pointerId: e.pointerId,
      tool: ls.tool,
      startScreen: sp,
      startRaw: raw,
      startWorld: null,
      resolved: false,
      released: false,
      releaseScreen: null,
      releaseRaw: null,
      moved: false,
      completing: false,
    };
    pressRef.current = press;
    cursorScreenRef.current = sp;
    cursorWorldRef.current = raw;
    latestRawWorldRef.current = raw;
    snapRef.current = null;
    snapKindRef.current = null;
    scheduleDraw();

    void freshSnap(raw).then((snapped) => {
      if (pressRef.current !== press || press.completing) return;
      press.startWorld = snapped;
      press.resolved = true;
      if (!press.released) {
        snapRef.current = snapped;
        snapKindRef.current = null;
        cursorWorldRef.current = snapped;
        updatePressPreview(press);
        scheduleDraw();
      } else {
        void finishReleasedPress(press);
      }
    });
  }

  function handlePointerMove(e: ReactPointerEvent<HTMLCanvasElement>): void {
    if (browserOnly) return;
    const ls = latestRef.current;
    if (ls.phase !== 'ready') return;
    const drag = dragRef.current;
    if (drag && drag.pointerId === e.pointerId) {
      const sp = eventScreenPoint(e);
      if (drag.mode === 'pan') {
        const dx = sp.x - drag.startScreen.x;
        const dy = sp.y - drag.startScreen.y;
        if (Math.hypot(dx, dy) > 2) drag.moved = true;
        const scale = Math.max(cameraRef.current.scale, 1e-12);
        cameraRef.current = {
          cx: drag.startCamera.cx - dx / scale,
          cy: drag.startCamera.cy + dy / scale,
          scale: cameraRef.current.scale,
        };
        cursorWorldRef.current = null;
        snapRef.current = null;
        snapKindRef.current = null;
        scheduleDraw();
        scheduleViewportFetch(false);
        return;
      }
      if (drag.mode === 'zoom') {
        const dx = sp.x - drag.startScreen.x;
        const dy = sp.y - drag.startScreen.y;
        if (!drag.moved && Math.hypot(dx, dy) > 5) drag.moved = true;
        if (drag.moved) {
          zoomRectRef.current = {
            x0: drag.startScreen.x,
            y0: drag.startScreen.y,
            x1: sp.x,
            y1: sp.y,
          };
        }
        scheduleDraw();
        return;
      }
    }

    const press = pressRef.current;
    if (press && press.pointerId === e.pointerId) {
      const sp = eventScreenPoint(e);
      const size = ensureCanvasSize();
      const raw = screenToWorld(cameraRef.current, sp.x, sp.y, size);
      cursorScreenRef.current = sp;
      latestRawWorldRef.current = raw;
      if (!press.startWorld) cursorWorldRef.current = raw;
      if (!press.moved && Math.hypot(sp.x - press.startScreen.x, sp.y - press.startScreen.y) > 8) {
        press.moved = true;
      }
      requestHoverSnap(raw);
      updatePressPreview(press);
      scheduleDraw();
      return;
    }

    const sp = eventScreenPoint(e);
    const size = ensureCanvasSize();
    const raw = screenToWorld(cameraRef.current, sp.x, sp.y, size);
    cursorScreenRef.current = sp;
    latestRawWorldRef.current = raw;
    cursorWorldRef.current = raw;
    if (isMeasureTool(ls.tool)) {
      requestHoverSnap(raw);
    } else {
      snapRef.current = null;
      snapKindRef.current = null;
    }
    scheduleDraw();
  }

  function handlePointerUp(e: ReactPointerEvent<HTMLCanvasElement>): void {
    if (browserOnly) return;
    const ls = latestRef.current;
    if (ls.phase !== 'ready') return;
    const drag = dragRef.current;
    if (drag && drag.pointerId === e.pointerId) {
      dragRef.current = null;
      try {
        e.currentTarget.releasePointerCapture(e.pointerId);
      } catch {
        // already released
      }
      const sp = eventScreenPoint(e);
      const size = ensureCanvasSize();
      if (drag.mode === 'zoom') {
        const zr = zoomRectRef.current;
        zoomRectRef.current = null;
        const dx = Math.abs(sp.x - drag.startScreen.x);
        const dy = Math.abs(sp.y - drag.startScreen.y);
        if (zr && dx > 8 && dy > 8) {
          const cam = cameraRef.current;
          const rw = Math.max(Math.abs(zr.x1 - zr.x0), 1);
          const rh = Math.max(Math.abs(zr.y1 - zr.y0), 1);
          const factor = Math.min(size.width / rw, size.height / rh);
          const center = screenToWorld(
            cam,
            (zr.x0 + zr.x1) / 2,
            (zr.y0 + zr.y1) / 2,
            size,
          );
          const next = clampCameraScale(cam.scale * factor);
          cameraRef.current = { cx: center[0], cy: center[1], scale: next };
          scheduleDraw();
          scheduleViewportFetch(true);
        } else {
          zoomAtScreen(sp.x, sp.y, 1.6);
        }
        return;
      }
      // Pan finished: trigger crisp viewport refresh and restore hover coordinates.
      if (drag.moved) {
        scheduleViewportFetch(true);
      }
      const raw = screenToWorld(cameraRef.current, sp.x, sp.y, size);
      cursorWorldRef.current = raw;
      cursorScreenRef.current = sp;
      latestRawWorldRef.current = raw;
      if (isMeasureTool(ls.tool)) requestHoverSnap(raw);
      scheduleDraw();
      return;
    }

    const press = pressRef.current;
    if (press && press.pointerId === e.pointerId) {
      const sp = eventScreenPoint(e);
      const size = ensureCanvasSize();
      const raw = screenToWorld(cameraRef.current, sp.x, sp.y, size);
      press.released = true;
      press.releaseScreen = sp;
      press.releaseRaw = raw;
      if (Math.hypot(sp.x - press.startScreen.x, sp.y - press.startScreen.y) > 8) {
        press.moved = true;
      }
      cursorScreenRef.current = sp;
      latestRawWorldRef.current = raw;
      try {
        e.currentTarget.releasePointerCapture(e.pointerId);
      } catch {
        // already released
      }
      if (press.resolved) void finishReleasedPress(press);
    }
  }

  function handlePointerCancel(e: ReactPointerEvent<HTMLCanvasElement>): void {
    const drag = dragRef.current;
    const press = pressRef.current;
    const matchesDrag = drag && drag.pointerId === e.pointerId;
    const matchesPress = press && press.pointerId === e.pointerId;
    if (!matchesDrag && !matchesPress) return;
    if (matchesDrag) dragRef.current = null;
    if (matchesPress) pressRef.current = null;
    marqueeRef.current = null;
    zoomRectRef.current = null;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      // already released
    }
    scheduleDraw();
  }

  function handlePointerLeave(): void {
    if (dragRef.current || pressRef.current) return;
    cursorWorldRef.current = null;
    cursorScreenRef.current = null;
    latestRawWorldRef.current = null;
    snapRef.current = null;
    snapKindRef.current = null;
    scheduleDraw();
  }

  function handleDoubleClick(e: ReactMouseEvent<HTMLCanvasElement>): void {
    if (latestRef.current.tool !== 'area') return;
    if (interactionRef.current?.kind !== 'polygon') return;
    e.preventDefault();
    finalizePolygon();
  }

  function handleContextMenu(e: ReactMouseEvent<HTMLCanvasElement>): void {
    e.preventDefault();
    if (interactionRef.current?.kind === 'polygon') {
      finalizePolygon();
    }
  }

  function handleSelectTool(next: CadTool): void {
    clearInteractionRefs(true);
    cursorWorldRef.current = null;
    cursorScreenRef.current = null;
    latestRawWorldRef.current = null;
    setNoteAnchor(null);
    setNoteDraft('');
    setTool(next);
    scheduleDraw();
  }

  function handleSelectSpace(name: string): void {
    if (name === latestRef.current.activeSpace) return;
    clearInteractionRefs(true);
    frameRef.current = null;
    frameCameraRef.current = null;
    sceneSnapRef.current = null;
    cursorWorldRef.current = null;
    cursorScreenRef.current = null;
    latestRawWorldRef.current = null;
    setNoteAnchor(null);
    setNoteDraft('');
    setSelectedMarkupId(null);
    setCropBounds(null);
    skipAutoFitRef.current = false;
    setActiveSpace(name);
  }

  function handleToggleLayer(name: string): void {
    setVisibleLayers((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }

  function handleShowAllLayers(): void {
    const docNow = latestRef.current.doc;
    if (!docNow) return;
    setVisibleLayers(new Set(docNow.layers.map((l) => l.name)));
  }

  function handleHideAllLayers(): void {
    setVisibleLayers(new Set());
  }

  function handleIsolateLayer(name: string): void {
    setVisibleLayers(new Set([name]));
  }

  function toggleLanguage(): void {
    setLang((prev) => (prev === 'ar' ? 'en' : 'ar'));
  }

  function cancelNoteDraft(): void {
    setNoteAnchor(null);
    setNoteDraft('');
    snapRef.current = null;
    snapKindRef.current = null;
    scheduleDraw();
  }

  function handleRetry(): void {
    if (actionBusy || browserOnly) return;
    setActionBusy('reload');
    void loadFromBackend('initial').finally(() => {
      if (mountedRef.current) setActionBusy(null);
    });
  }

  // Render ------------------------------------------------------------------
  const headerName = doc?.name ?? missing?.name ?? fileNameOf(context.path);
  const headerPath = doc?.path ?? missing?.path ?? context.path;
  const anyActionBusy = actionBusy !== null;
  const notePos =
    noteAnchor && sizeRef.current.width >= 1 && sizeRef.current.height >= 1
      ? worldToScreen(cameraRef.current, noteAnchor[0], noteAnchor[1], sizeRef.current)
      : null;
  const prewarmLabel = prewarm
    ? prewarm.running
      ? pick(lang, 'يعمل', 'active')
      : prewarm.prewarmAllowed
        ? pick(lang, 'خامل', 'idle')
        : pick(lang, 'متوقف مؤقتاً', 'paused')
    : pick(lang, 'غير متاح', 'unavailable');

  return (
    <div
      dir={lang === 'ar' ? 'rtl' : 'ltr'}
      className="h-screen w-screen overflow-hidden flex flex-col bg-surface text-on-surface font-body"
      style={{ backgroundColor: 'rgb(var(--color-surface, 11 15 20))' }}
    >
      {/* Header -------------------------------------------------------------- */}
      <header className="shrink-0 bg-surface-container border-b border-outline">
        <div className="px-gutter-md lg:px-gutter-lg py-2 flex flex-wrap items-center gap-x-gutter-lg gap-y-gutter-sm">
          <div className="flex items-center gap-gutter-sm min-w-0 flex-1 basis-[260px]">
            <RasdLogoSvg className="w-16 h-5 shrink-0" title="RASD" />
            <span className="w-px h-6 bg-outline shrink-0" aria-hidden="true" />
            <span className="inline-flex items-center justify-center w-8 h-8 rounded-sm bg-secondary/10 border border-secondary/25 text-secondary shrink-0">
              <Icon name="architecture" className="text-title-lg" />
            </span>
            <div className="min-w-0">
              <div className="flex items-center gap-1.5 min-w-0">
                <h1
                  className="font-title text-title-md text-on-surface truncate"
                  dir="auto"
                  title={headerPath}
                >
                  {headerName}
                </h1>
                {!browserOnly && doc ? (
                  <span
                    className={`shrink-0 inline-flex items-center px-1.5 py-0.5 rounded-sm border font-mono text-mono-sm ${
                      doc.fromCache
                        ? 'border-primary/40 bg-primary/10 text-primary'
                        : 'border-outline bg-surface-container-high text-on-surface-variant'
                    }`}
                    dir="ltr"
                  >
                    {doc.fromCache ? pick(lang, 'ذاكرة', 'cache') : pick(lang, 'مباشر', 'live')}
                  </span>
                ) : null}
                {!browserOnly && doc && markupsDirty ? (
                  <span className="shrink-0 inline-flex items-center gap-1 px-1.5 py-0.5 rounded-sm border border-warning/40 bg-warning/10 text-warning font-label text-label-sm">
                    <span className="w-1.5 h-1.5 rounded-full bg-warning" aria-hidden="true" />
                    {pick(lang, 'غير محفوظ', 'unsaved')}
                  </span>
                ) : null}
              </div>
              <p
                className="font-mono text-mono-sm text-on-surface-variant truncate"
                dir="auto"
                title={headerPath}
              >
                {headerPath}
              </p>
            </div>
          </div>

          <div className="ms-auto flex flex-wrap items-center justify-end gap-1.5">
            {!browserOnly && phase === 'ready' && doc ? (
              <>
                {/* Model / Paper Space Layouts Switcher (supports 21+ / 50+ layouts) */}
                {doc.spaces.length > 0 ? (
                  <CadLayoutsSwitcher
                    lang={lang}
                    spaces={doc.spaces}
                    activeSpace={activeSpace}
                    onSelectSpace={handleSelectSpace}
                  />
                ) : null}

                {/* Background palette */}
                <div
                  className="flex items-center gap-0.5 p-1 rounded-sm bg-surface-container-low border border-outline"
                  role="group"
                  aria-label={pick(lang, 'الخلفية', 'Background')}
                >
                  {BG_OPTIONS.map((opt) => {
                    const active = background === opt.id;
                    return (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setBackground(opt.id)}
                        aria-pressed={active}
                        title={pick(lang, opt.ar, opt.en)}
                        className={`inline-flex items-center gap-1 px-2 py-1 rounded-sm border font-label text-label-sm transition-colors ${
                          active
                            ? 'bg-primary/15 border-primary/40 text-primary'
                            : 'border-transparent text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high'
                        }`}
                      >
                        <Icon name={opt.icon} className="text-label-lg" />
                        <span>{pick(lang, opt.ar, opt.en)}</span>
                      </button>
                    );
                  })}
                </div>

                {/* OSNAP toggle (Stitch parity + F3 shortcut) */}
                <button
                  type="button"
                  onClick={() => {
                    setOsnapEnabled((v) => {
                      const next = !v;
                      if (!next) {
                        snapRef.current = null;
                        snapKindRef.current = null;
                        scheduleDraw();
                      }
                      return next;
                    });
                  }}
                  aria-pressed={osnapEnabled}
                  title={pick(
                    lang,
                    'تبديل الالتقاط التلقائي للنهايات والمنتصفات والمراكز (F3)',
                    'Toggle Object Snap: Endpoint / Midpoint / Center (F3)',
                  )}
                  className={`${BTN_BASE} font-mono text-mono-sm ${
                    osnapEnabled
                      ? 'bg-primary-container border-primary/50 text-on-primary-container'
                      : 'bg-surface-container-high border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
                  }`}
                >
                  <Icon name="gps_fixed" className="text-label-lg" />
                  <span dir="ltr">{osnapEnabled ? 'OSNAP: ON' : 'OSNAP: OFF'}</span>
                </button>

                {/* Render toggles */}
                <button
                  type="button"
                  onClick={() => setMonochrome((v) => !v)}
                  aria-pressed={monochrome}
                  title={pick(lang, 'تبديل العرض أحادي اللون', 'Toggle monochrome rendering')}
                  className={`${BTN_BASE} ${
                    monochrome
                      ? 'bg-secondary/15 border-secondary/60 text-secondary'
                      : 'bg-surface-container-high border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
                  }`}
                >
                  <Icon name="contrast" className="text-label-lg" />
                  <span>{pick(lang, 'أحادي', 'Mono')}</span>
                </button>
                <button
                  type="button"
                  onClick={() => setShowText((v) => !v)}
                  aria-pressed={showText}
                  title={pick(lang, 'إظهار أو إخفاء نصوص الرسم', 'Show or hide drawing text')}
                  className={`${BTN_BASE} ${
                    showText
                      ? 'bg-secondary/15 border-secondary/60 text-secondary'
                      : 'bg-surface-container-high border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
                  }`}
                >
                  <Icon name="text_fields" className="text-label-lg" />
                  <span>{pick(lang, 'النصوص', 'Text')}</span>
                </button>

                {/* Quantity Schedule (Block QS) */}
                <button
                  type="button"
                  className={GHOST_BTN}
                  disabled={anyActionBusy}
                  onClick={() => setQsModalOpen(true)}
                  title={pick(
                    lang,
                    'فتح جدول حصر البلوكات (QS) مع التصدير إلى Excel و PDF و PNG',
                    'Open Block Quantity Schedule (QS) with Excel, PDF & PNG export',
                  )}
                >
                  <Icon name="table_chart" className="text-label-lg text-secondary" />
                  <span>{pick(lang, 'جدول الحصر (QS)', 'Quantity Schedule')}</span>
                </button>

                {/* Export / print / external actions */}
                <button
                  type="button"
                  className={GHOST_BTN}
                  disabled={anyActionBusy}
                  onClick={() => void handleExport('pdf')}
                  title={pick(lang, 'تصدير الرسم إلى PDF متجه', 'Export the drawing to vector PDF')}
                >
                  {actionBusy === 'pdf' ? (
                    <Spinner />
                  ) : (
                    <Icon name="picture_as_pdf" className="text-label-lg" />
                  )}
                  <span>PDF</span>
                </button>
                <button
                  type="button"
                  className={GHOST_BTN}
                  disabled={anyActionBusy}
                  onClick={() => void handleExport('png')}
                  title={pick(
                    lang,
                    'تصدير صورة PNG فائقة الدقة (5200px)',
                    'Export an Ultra-HD PNG image (5200px)',
                  )}
                >
                  {actionBusy === 'png' ? (
                    <Spinner />
                  ) : (
                    <Icon name="image" className="text-label-lg" />
                  )}
                  <span>{pick(lang, 'PNG فائق الدقة', 'Ultra-HD PNG')}</span>
                </button>
                <button
                  type="button"
                  className={GHOST_BTN}
                  disabled={anyActionBusy}
                  onClick={() => void handleExport('print')}
                  title={pick(lang, 'طباعة الرسم', 'Print the drawing')}
                >
                  {actionBusy === 'print' ? (
                    <Spinner />
                  ) : (
                    <Icon name="print" className="text-label-lg" />
                  )}
                  <span>{pick(lang, 'طباعة', 'Print')}</span>
                </button>
                <button
                  type="button"
                  className={GHOST_BTN}
                  disabled={anyActionBusy}
                  onClick={() =>
                    usePhase6Store.getState().openQuickPrint({
                      project: null,
                      paths: [context.path],
                      currentPage: 1,
                    })
                  }
                  title={pick(
                    lang,
                    'فتح مجموعة الطباعة السريعة مع هذا الرسم',
                    'Open the Quick Print Suite with this drawing',
                  )}
                >
                  <Icon name="picture_as_pdf" className="text-label-lg" />
                  <span>{pick(lang, 'طباعة سريعة', 'Quick Print')}</span>
                </button>
                <button
                  type="button"
                  className={GHOST_BTN}
                  disabled={anyActionBusy}
                  onClick={() => void handleOpenInAutoCad()}
                  title={pick(
                    lang,
                    'فتح الملف الأصلي في تطبيق CAD الافتراضي',
                    'Open the original file in the default CAD application',
                  )}
                >
                  {actionBusy === 'autocad' ? (
                    <Spinner />
                  ) : (
                    <Icon name="open_in_new" className="text-label-lg" />
                  )}
                  <span>{pick(lang, 'فتح في AutoCAD', 'Open in AutoCAD')}</span>
                </button>
                <button
                  type="button"
                  className={GHOST_BTN}
                  disabled={anyActionBusy || savingMarkups || clearingMarkups}
                  onClick={() => void handleClearCacheReload()}
                  title={pick(
                    lang,
                    'مسح ذاكرة الملف المؤقتة وإعادة تحميل الرسم من المصدر',
                    'Clear the file cache and reload the drawing from source',
                  )}
                >
                  {actionBusy === 'reload' ? (
                    <Spinner />
                  ) : (
                    <Icon name="restart_alt" className="text-label-lg" />
                  )}
                  <span>{pick(lang, 'مسح الذاكرة وإعادة التحميل', 'Clear Cache & Reload')}</span>
                </button>
              </>
            ) : null}

            <button
              type="button"
              className={GHOST_BTN}
              onClick={toggleLanguage}
              title={pick(lang, 'تبديل اللغة', 'Switch language')}
              aria-label={pick(lang, 'تبديل اللغة', 'Switch language')}
            >
              <Icon name="translate" className="text-label-lg" />
              <span className="font-mono text-mono-sm" dir="ltr">
                {lang === 'ar' ? 'EN' : 'AR'}
              </span>
            </button>
            <button
              type="button"
              className={CLOSE_BTN}
              disabled={!browserOnly && actionBusy === 'close'}
              onClick={() => void handleClose()}
              title={pick(lang, 'إغلاق العارض', 'Close the viewer')}
              aria-label={pick(lang, 'إغلاق العارض', 'Close the viewer')}
            >
              {!browserOnly && actionBusy === 'close' ? (
                <Spinner />
              ) : (
                <Icon name="close" className="text-label-lg" />
              )}
              <span>{pick(lang, 'إغلاق', 'Close')}</span>
            </button>
          </div>
        </div>
      </header>

      {/* Browser preview: honest desktop-only state -------------------------- */}
      {browserOnly ? (
        <main className="relative flex-1 min-h-0 overflow-auto flex items-center justify-center p-gutter-lg bg-surface">
          <div
            className="absolute inset-0 pointer-events-none opacity-50"
            style={{
              backgroundImage:
                'radial-gradient(circle at 1px 1px, rgb(var(--color-outline) / 0.9) 1px, transparent 0)',
              backgroundSize: '22px 22px',
            }}
            aria-hidden="true"
          />
          <section className="relative w-full max-w-[620px] rounded-lg border border-outline bg-surface-container shadow-2xl overflow-hidden animate-surface-enter">
            <div className="flex items-center gap-gutter-sm px-gutter-lg py-gutter-md border-b border-outline bg-warning/5">
              <span className="inline-flex items-center justify-center w-10 h-10 rounded-md bg-warning/15 border border-warning/30 text-warning shrink-0">
                <Icon name="desktop_windows" className="text-title-lg" />
              </span>
              <div className="min-w-0">
                <h2 className="font-title text-headline-md text-on-surface">
                  {pick(lang, 'يتطلب Rasd سطح المكتب', 'Desktop runtime required')}
                </h2>
                <p className="font-mono text-mono-md text-warning" dir="ltr">
                  Requires the Rasd desktop runtime.
                </p>
              </div>
            </div>
            <div className="px-gutter-lg py-gutter-md flex flex-col gap-gutter-md">
              <p className="font-body text-body-md text-on-surface leading-relaxed">
                {pick(
                  lang,
                  'يتطلب عارض CAD المحلي نافذة سطح المكتب من راصد لقراءة ملف الرسم وعرضه. معاينة المتصفح لا تتصل بالمحرك ولا تحاول فتح الملف أو تعديله.',
                  'The interactive CAD viewer runs inside the RASD desktop window with the native Rust CAD engine. Browser preview does not read files or call the engine.',
                )}
              </p>
              <div className="rounded-sm border border-outline bg-surface-container-low px-gutter-md py-gutter-sm flex flex-col gap-1">
                <span className="font-label text-label-sm text-on-surface-variant">
                  {pick(lang, 'الملف المطلوب', 'Requested file')}
                </span>
                <span className="font-mono text-mono-md text-on-surface break-all" dir="ltr">
                  {context.path}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-gutter-sm">
                <button type="button" className={PRIMARY_BTN} onClick={() => void handleClose()}>
                  <Icon name="home" className="text-label-lg" />
                  <span>{pick(lang, 'العودة إلى التطبيق', 'Back to the app')}</span>
                </button>
                <span
                  className="ms-auto font-mono text-mono-sm text-on-surface-variant"
                  dir="ltr"
                >
                  context: {context.label} • engine: not called
                </span>
              </div>
            </div>
          </section>
        </main>
      ) : phase === 'loading' ? (
        <main className="flex-1 min-h-0 flex items-center justify-center p-gutter-lg bg-surface">
          <div className="flex flex-col items-center gap-gutter-md text-center max-w-[480px]">
            <span className="inline-flex items-center justify-center w-14 h-14 rounded-full bg-secondary/10 border border-secondary/30 text-secondary">
              <Spinner className="w-6 h-6" />
            </span>
            <h2 className="font-title text-headline-md text-on-surface">
              {pick(lang, 'جارٍ فتح الرسم...', 'Opening the drawing...')}
            </h2>
            <p
              className="font-mono text-mono-md text-on-surface-variant break-all"
              dir="auto"
            >
              {context.path}
            </p>
            <p className="font-body text-body-md text-on-surface-variant">
              {pick(
                lang,
                'يقرأ محرك CAD في Rust الملف ويجهّز المساحات والطبقات. قد يستغرق تحويل DWG بضع ثوانٍ.',
                'The native Rust CAD engine is parsing the drawing and preparing spaces and layers. A DWG conversion can take a few seconds.',
              )}
            </p>
          </div>
        </main>
      ) : phase === 'error' ? (
        <main className="flex-1 min-h-0 overflow-auto flex items-center justify-center p-gutter-lg bg-surface">
          <section className="w-full max-w-[600px] rounded-lg border border-error/40 bg-surface-container shadow-2xl overflow-hidden animate-surface-enter">
            <div className="flex items-start gap-gutter-sm px-gutter-lg py-gutter-md border-b border-outline bg-error/5">
              <span className="inline-flex items-center justify-center w-10 h-10 rounded-md bg-error/15 border border-error/30 text-error shrink-0">
                <Icon name="error" className="text-title-lg" />
              </span>
              <div className="min-w-0">
                <h2 className="font-title text-headline-md text-on-surface">
                  {pick(lang, 'تعذّر فتح الرسم', 'Could not open the drawing')}
                </h2>
                <p
                  className="font-mono text-mono-sm text-on-surface-variant break-all"
                  dir="auto"
                >
                  {headerPath}
                </p>
              </div>
            </div>
            <div className="px-gutter-lg py-gutter-md flex flex-col gap-gutter-md">
              <p
                className="rounded-sm border border-error/40 bg-error-container/20 px-gutter-md py-gutter-sm font-body text-body-md text-on-error-container break-words"
                dir="auto"
              >
                {loadError ??
                  pick(lang, 'حدث خطأ غير معروف أثناء فتح الرسم.', 'An unknown error occurred while opening the drawing.')}
              </p>
              <div className="flex flex-wrap items-center justify-end gap-gutter-sm">
                {headerPath.toLowerCase().endsWith('.dwg') ? (
                  <button
                    type="button"
                    className={GHOST_BTN}
                    disabled={anyActionBusy}
                    onClick={() => setConverterOpen(true)}
                  >
                    <Icon name="conversion_path" className="text-label-lg" />
                    <span>{pick(lang, 'اختيار محوّل DWG', 'Choose DWG Converter')}</span>
                  </button>
                ) : null}
                <button
                  type="button"
                  className={GHOST_BTN}
                  disabled={anyActionBusy}
                  onClick={() => void handleClose()}
                >
                  <Icon name="close" className="text-label-lg" />
                  <span>{pick(lang, 'إغلاق', 'Close')}</span>
                </button>
                <button
                  type="button"
                  className={PRIMARY_BTN}
                  disabled={anyActionBusy}
                  onClick={handleRetry}
                >
                  {actionBusy === 'reload' ? (
                    <Spinner />
                  ) : (
                    <Icon name="refresh" className="text-label-lg" />
                  )}
                  <span>{pick(lang, 'إعادة المحاولة', 'Retry')}</span>
                </button>
              </div>
            </div>
          </section>
        </main>
      ) : phase === 'converterMissing' && missing ? (
        <main className="flex-1 min-h-0 overflow-auto flex items-center justify-center p-gutter-lg bg-surface">
          <section className="w-full max-w-[760px] rounded-lg border border-warning/40 bg-surface-container shadow-2xl overflow-hidden animate-surface-enter">
            <div className="flex flex-wrap items-start gap-gutter-md px-gutter-lg py-gutter-md border-b border-outline bg-warning/5">
              <div className="w-36 h-28 rounded-sm border border-outline bg-surface-container-low overflow-hidden flex items-center justify-center shrink-0">
                {missing.thumbnailDataUrl ? (
                  <img
                    src={missing.thumbnailDataUrl}
                    alt={pick(lang, 'معاينة الملف', 'File thumbnail')}
                    className="w-full h-full object-contain"
                  />
                ) : (
                  <Icon name="architecture" className="text-display-md text-warning/70" />
                )}
              </div>
              <div className="flex-1 min-w-[220px] min-w-0">
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full border border-warning/50 bg-warning/10 text-warning font-label text-label-sm">
                  <Icon name="conversion_path" className="text-label-md" />
                  {pick(lang, 'محوّل DWG غير متوفر', 'DWG converter missing')}
                </span>
                <h2
                  className="mt-1 font-title text-headline-md text-on-surface break-words"
                  dir="auto"
                >
                  {missing.name}
                </h2>
                <p
                  className="font-mono text-mono-sm text-on-surface-variant break-all"
                  dir="auto"
                >
                  {missing.path}
                </p>
                <p className="mt-1 font-mono text-mono-sm text-on-surface-variant" dir="ltr">
                  {formatBytes(missing.sizeBytes)}
                </p>
              </div>
            </div>
            <div className="px-gutter-lg py-gutter-md flex flex-col gap-gutter-md">
              <p className="font-body text-body-md text-on-surface leading-relaxed">
                {pick(
                  lang,
                  'لا يمكن للمحرك قراءة ملفات DWG مباشرةً. يتطلب الأمر محوّلاً خارجياً مثل ODA File Converter أو accoreconsole.exe أو dwg2dxf لتحويل نسخة مؤقتة إلى DXF — يبقى ملفك الأصلي دون أي تعديل.',
                  'The engine cannot read DWG files directly. It needs an external converter such as ODA File Converter, accoreconsole.exe or dwg2dxf to convert a temporary copy to DXF — your original file is never modified.',
                )}
              </p>
              <div className="grid gap-gutter-sm sm:grid-cols-2">
                <div className="rounded-sm border border-outline bg-surface-container-low px-gutter-md py-gutter-sm min-w-0">
                  <div className="font-label text-label-sm text-on-surface-variant">
                    {pick(lang, 'المسار المهيأ', 'Configured path')}
                  </div>
                  <div
                    className="mt-0.5 font-mono text-mono-sm text-on-surface break-all"
                    dir="ltr"
                  >
                    {missing.configuredPath ?? pick(lang, 'غير مهيأ', 'Not configured')}
                  </div>
                </div>
                <div className="rounded-sm border border-outline bg-surface-container-low px-gutter-md py-gutter-sm min-w-0">
                  <div className="font-label text-label-sm text-on-surface-variant">
                    {pick(lang, 'المسار المكتشف تلقائياً', 'Auto-detected path')}
                  </div>
                  <div
                    className="mt-0.5 font-mono text-mono-sm text-on-surface break-all"
                    dir="ltr"
                  >
                    {missing.detectedPath ?? pick(lang, 'غير مكتشف', 'Not detected')}
                  </div>
                </div>
              </div>
              <div className="flex flex-wrap items-center justify-end gap-gutter-sm">
                <button
                  type="button"
                  className={GHOST_BTN}
                  disabled={anyActionBusy}
                  onClick={() => void handleOpenMissingExternal()}
                  title={pick(
                    lang,
                    'فتح الملف الأصلي في تطبيق CAD الافتراضي',
                    'Open the original file in the default CAD app',
                  )}
                >
                  {actionBusy === 'external' ? (
                    <Spinner />
                  ) : (
                    <Icon name="open_in_new" className="text-label-lg" />
                  )}
                  <span>{pick(lang, 'فتح في تطبيق CAD الافتراضي', 'Open in default CAD app')}</span>
                </button>
                <button
                  type="button"
                  className={GHOST_BTN}
                  disabled={anyActionBusy}
                  onClick={handleRetry}
                  title={pick(
                    lang,
                    'إعادة فحص المحوّلات المثبتة',
                    'Re-scan installed converters',
                  )}
                >
                  {actionBusy === 'reload' ? (
                    <Spinner />
                  ) : (
                    <Icon name="refresh" className="text-label-lg" />
                  )}
                  <span>{pick(lang, 'إعادة الفحص', 'Rescan')}</span>
                </button>
                <button
                  type="button"
                  className={PRIMARY_BTN}
                  disabled={anyActionBusy}
                  onClick={() => setConverterOpen(true)}
                >
                  <Icon name="conversion_path" className="text-label-lg" />
                  <span>{pick(lang, 'اختيار محوّل DWG', 'Choose DWG Converter')}</span>
                </button>
              </div>
            </div>
          </section>
        </main>
      ) : phase === 'ready' && doc ? (
        <div className="flex-1 min-h-0 flex flex-col">
          {/* Telemetry strip */}
          <div className="shrink-0 px-gutter-md lg:px-gutter-lg py-1.5 bg-surface-container-low border-b border-outline flex flex-wrap items-center gap-x-gutter-lg gap-y-1 font-mono text-mono-sm text-on-surface-variant">
            <span className="inline-flex items-center gap-1 whitespace-nowrap">
              <Icon name="category" className="text-label-md text-secondary" />
              {pick(lang, 'العناصر', 'Entities')}:
              <span className="text-on-surface" dir="ltr">
                {formatCount(doc.entityCount)}
              </span>
            </span>
            <span className="inline-flex items-center gap-1 whitespace-nowrap">
              <Icon name="layers" className="text-label-md text-secondary" />
              {pick(lang, 'الطبقات', 'Layers')}:
              <span className="text-on-surface" dir="ltr">
                {formatCount(doc.layers.length)}
              </span>
            </span>
            <span className="inline-flex items-center gap-1 whitespace-nowrap">
              <Icon name="dashboard" className="text-label-md text-secondary" />
              {pick(lang, 'المساحات', 'Spaces')}:
              <span className="text-on-surface" dir="ltr">
                {formatCount(doc.spaces.length)}
              </span>
            </span>
            <span
              className="inline-flex items-center gap-1 whitespace-nowrap"
              title={pick(lang, 'مستوى تفاصيل LOD', 'Level of detail')}
            >
              LOD:
              <span className="text-on-surface" dir="ltr">
                {doc.lodCount}
              </span>
            </span>
            <span
              className="inline-flex items-center gap-1 whitespace-nowrap"
              title={pick(lang, 'عدد نسخ الكتل / تعريفات الكتل', 'Block instances / block definitions')}
            >
              {pick(lang, 'الكتل', 'Blocks')}:
              <span className="text-on-surface" dir="ltr">
                {formatCount(doc.blockInstanceCount)}/{formatCount(doc.blockDefsUsed)}
              </span>
            </span>
            <span className="inline-flex items-center gap-1 whitespace-nowrap">
              {pick(lang, 'الوحدات', 'Units')}:
              <span className="text-on-surface" dir="ltr">
                {doc.unitLabel ? `${doc.unitLabel} (${doc.unitScale} m)` : pick(lang, 'بدون وحدة', 'unitless')}
              </span>
            </span>
            <span className="inline-flex items-center gap-1 whitespace-nowrap" dir="auto">
              {pick(lang, 'المصدر', 'Source')}:
              <span className="text-on-surface">
                {doc.fromCache
                  ? pick(lang, 'ذاكرة مؤقتة', 'cache')
                  : pick(lang, 'تحليل مباشر', 'fresh parse')}
                {doc.converterUsed ? ` • ${doc.converterUsed}` : ''}
              </span>
            </span>
            <span className="inline-flex items-center gap-1 whitespace-nowrap" dir="auto">
              {pick(lang, 'وضع الموارد', 'Resource mode')}:
              <span className="text-on-surface">
                {prewarm ? `${modeName(prewarm.mode, lang)} • ${prewarmLabel}` : prewarmLabel}
              </span>
            </span>
            {markupsDirty ? (
              <span className="inline-flex items-center gap-1 whitespace-nowrap text-warning">
                <span className="w-1.5 h-1.5 rounded-full bg-warning" aria-hidden="true" />
                {pick(lang, 'قياسات غير محفوظة', 'Unsaved markups')}
              </span>
            ) : null}
          </div>

          {/* Workspace */}
          <div className="flex-1 min-h-0 flex">
            <main className="relative flex-1 min-w-0 min-h-0 bg-surface overflow-hidden">
              <canvas
                ref={canvasRef}
                aria-label={pick(lang, 'لوحة الرسم التفاعلية', 'Interactive drawing canvas')}
                className={`absolute inset-0 block w-full h-full touch-none select-none outline-none ${
                  tool === 'pan'
                    ? 'cursor-grab active:cursor-grabbing'
                    : tool === 'zoom'
                      ? 'cursor-zoom-in'
                      : tool === 'note'
                        ? 'cursor-text'
                        : 'cursor-crosshair'
                }`}
                onPointerDown={handlePointerDown}
                onPointerMove={handlePointerMove}
                onPointerUp={handlePointerUp}
                onPointerCancel={handlePointerCancel}
                onPointerLeave={handlePointerLeave}
                onDoubleClick={handleDoubleClick}
                onContextMenu={handleContextMenu}
                onDragStart={(e) => e.preventDefault()}
              />

              {/* Tool hint + snap readout */}
              <div className="absolute top-3 start-3 z-10 pointer-events-none inline-flex items-start gap-gutter-xs max-w-[calc(100%-1.5rem)] px-3 py-1.5 rounded-md bg-surface-container/90 backdrop-blur-sm border border-outline shadow-lg">
                <Icon name="info" className="text-label-lg text-secondary mt-0.5 shrink-0" />
                <div
                  ref={hintRef}
                  className="font-body text-body-md text-on-surface-variant leading-snug"
                />
              </div>

              {/* Live measurement readout */}
              <div
                ref={liveRef}
                hidden
                className="absolute top-[58px] start-3 z-10 px-3 py-1.5 rounded-md bg-surface-container/95 border border-secondary/50 font-mono text-mono-md text-secondary shadow-lg pointer-events-none whitespace-pre"
                dir="ltr"
              />

              {/* Bottom HUD stack: Window-Crop bar (when active) + non-overlapping Coordinates / Tool Dock / Zoom row */}
              <div className="absolute bottom-3 inset-x-3 z-20 pointer-events-none flex flex-col items-center gap-2">
                {cropBounds ? (
                  <div className="pointer-events-auto max-w-full flex flex-wrap items-center justify-center gap-1.5 px-3 py-2 rounded-lg bg-surface-container/95 backdrop-blur-md border border-primary/70 shadow-2xl animate-surface-enter">
                    <span className="inline-flex items-center gap-1.5 font-mono text-mono-sm text-primary pe-1" dir="ltr">
                      <Icon name="crop" className="text-label-lg" />
                      {formatLength(Math.abs(cropBounds.maxX - cropBounds.minX), doc.unitLabel, doc.unitScale)}
                      {' × '}
                      {formatLength(Math.abs(cropBounds.maxY - cropBounds.minY), doc.unitLabel, doc.unitScale)}
                    </span>
                    <span className="w-px h-5 bg-outline" aria-hidden="true" />
                    <button
                      type="button"
                      disabled={Boolean(actionBusy)}
                      onClick={() => void handleExport('pdf', cropBounds)}
                      className={PRIMARY_BTN}
                    >
                      {actionBusy === 'pdf' ? <Spinner /> : <Icon name="picture_as_pdf" className="text-label-lg" />}
                      <span>{pick(lang, 'تصدير النافذة PDF متجهي', 'Export Window PDF')}</span>
                    </button>
                    <button
                      type="button"
                      disabled={Boolean(actionBusy)}
                      onClick={() => void handleExport('png', cropBounds)}
                      className={GHOST_BTN}
                    >
                      {actionBusy === 'png' ? <Spinner /> : <Icon name="image" className="text-label-lg" />}
                      <span>{pick(lang, 'تصدير النافذة PNG', 'Export Window PNG')}</span>
                    </button>
                    <button
                      type="button"
                      disabled={Boolean(actionBusy)}
                      onClick={() => void handleExport('print', cropBounds)}
                      className={GHOST_BTN}
                    >
                      {actionBusy === 'print' ? <Spinner /> : <Icon name="print" className="text-label-lg" />}
                      <span>{pick(lang, 'طباعة النافذة', 'Print Window')}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setCropBounds(null);
                        scheduleDraw();
                      }}
                      title={pick(lang, 'إلغاء تحديد النافذة (Esc)', 'Clear crop window (Esc)')}
                      aria-label={pick(lang, 'إلغاء تحديد النافذة', 'Clear crop window')}
                      className={ICON_BTN}
                    >
                      <Icon name="close" className="text-label-lg" />
                    </button>
                  </div>
                ) : null}

                {/* Floating Select Similar / Block QS action pill */}
                {pickedBlock || selectedBlocks.length > 0 ? (
                  <div className="pointer-events-auto self-center flex flex-wrap items-center gap-1.5 px-3 py-1.5 rounded-lg bg-surface-container/95 backdrop-blur-md border border-secondary/50 shadow-2xl">
                    <Icon name="category" className="text-title-sm text-secondary shrink-0" />
                    <span className="font-mono text-label-md text-on-surface font-semibold max-w-[180px] truncate">
                      {pickedBlock?.blockName ?? ''}
                    </span>
                    <span className="px-2 py-0.5 rounded-full bg-secondary/20 text-secondary font-mono text-label-sm font-bold tnum">
                      {selectedBlocks.length > 1
                        ? `${focusedBlockIdx + 1} / ${selectedBlocks.length}`
                        : `${selectedBlocks.length || 1}`}
                    </span>
                    <span className="w-px h-4 bg-outline mx-0.5" aria-hidden="true" />
                    {pickedBlock ? (
                      <>
                        <button
                          type="button"
                          onClick={() => void runSelectSimilar(pickedBlock.blockName, null)}
                          className={GHOST_BTN}
                        >
                          <Icon name="select_all" className="text-label-lg" />
                          <span>{pick(lang, 'تحديد المشابه (البلوك)', 'Select Similar (Block)')}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            void runSelectSimilar(pickedBlock.blockName, pickedBlock.layer)
                          }
                          className={GHOST_BTN}
                        >
                          <Icon name="layers" className="text-label-lg" />
                          <span>
                            {pick(lang, 'المشابه (البلوك + الطبقة)', 'Similar (Block + Layer)')}
                          </span>
                        </button>
                      </>
                    ) : null}
                    <button
                      type="button"
                      onClick={() => setQsModalOpen(true)}
                      className={PRIMARY_BTN}
                    >
                      <Icon name="table_chart" className="text-label-lg" />
                      <span>{pick(lang, 'جدول الحصر', 'Open Schedule')}</span>
                    </button>
                    {selectedBlocks.length > 1 ? (
                      <>
                        <button
                          type="button"
                          onClick={() => stepFocusedBlock(-1)}
                          className={ICON_BTN}
                          title={pick(lang, 'النسخة السابقة', 'Previous instance')}
                        >
                          <Icon name="chevron_left" className="text-title-md" />
                        </button>
                        <button
                          type="button"
                          onClick={() => stepFocusedBlock(1)}
                          className={ICON_BTN}
                          title={pick(lang, 'النسخة التالية', 'Next instance')}
                        >
                          <Icon name="chevron_right" className="text-title-md" />
                        </button>
                      </>
                    ) : null}
                    <button
                      type="button"
                      onClick={() => {
                        setPickedBlock(null);
                        setSelectedBlocks([]);
                        setFocusedBlockIdx(0);
                        scheduleDraw();
                      }}
                      className={ICON_BTN}
                      title={pick(lang, 'مسح التحديد', 'Clear selection')}
                    >
                      <Icon name="close" className="text-label-lg" />
                    </button>
                  </div>
                ) : null}

                <div className="w-full flex flex-wrap items-end justify-between gap-2">
                  {/* Coordinates readout */}
                  <div className="pointer-events-auto shrink-0 px-3 py-1.5 rounded-md bg-surface-container/90 backdrop-blur-sm border border-outline shadow-lg flex items-center gap-2">
                    <Icon name="map" className="text-label-lg text-secondary shrink-0" />
                    <span
                      ref={coordsRef}
                      className="font-mono text-mono-md text-on-surface"
                      dir="ltr"
                    >
                      X 0  Y 0
                    </span>
                  </div>

                  {/* Tool dock */}
                  <div
                    className="pointer-events-auto min-w-0 max-w-full flex items-center gap-1 p-1.5 rounded-lg bg-surface-container/95 backdrop-blur-md border border-outline shadow-2xl overflow-x-auto"
                    role="toolbar"
                    aria-label={pick(lang, 'أدوات التنقل والقياس', 'Navigation and measuring tools')}
                  >
                    {TOOL_DEFS.map((t) => {
                      const active = tool === t.id;
                      return (
                        <button
                          key={t.id}
                          type="button"
                          onClick={() => handleSelectTool(t.id)}
                          aria-pressed={active}
                          title={pick(lang, t.ar, t.en)}
                          className={`inline-flex items-center gap-1.5 px-2.5 py-2 rounded-sm font-label text-label-md whitespace-nowrap transition-colors ${
                            active
                              ? 'bg-secondary text-on-secondary shadow-sm'
                              : 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high'
                          }`}
                        >
                          <Icon name={t.icon} className="text-title-md" />
                          <span>{pick(lang, t.ar, t.en)}</span>
                        </button>
                      );
                    })}
                    <span className="w-px h-5 bg-outline mx-1 shrink-0" aria-hidden="true" />
                    <button
                      type="button"
                      disabled={markups.length === 0 || clearingMarkups}
                      onClick={() => setClearConfirmOpen(true)}
                      title={pick(lang, 'مسح كل القياسات والملاحظات', 'Clear all measurements & markups')}
                      className="inline-flex items-center gap-1.5 px-2.5 py-2 rounded-sm font-label text-label-md whitespace-nowrap text-error hover:bg-surface-container-high transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
                    >
                      <Icon name="layers_clear" className="text-title-md" />
                      <span>{pick(lang, 'مسح القياسات', 'Clear markups')}</span>
                    </button>
                  </div>

                  {/* Zoom controls */}
                  <div className="pointer-events-auto shrink-0 flex items-center gap-1 p-1 rounded-md bg-surface-container/90 backdrop-blur-sm border border-outline shadow-lg">
                    <button
                      type="button"
                      onClick={() =>
                        zoomAtScreen(sizeRef.current.width / 2, sizeRef.current.height / 2, 1 / 1.25)
                      }
                      className={ICON_BTN}
                      title={pick(lang, 'تصغير', 'Zoom out')}
                      aria-label={pick(lang, 'تصغير', 'Zoom out')}
                    >
                      <Icon name="zoom_out" className="text-title-md" />
                    </button>
                    <span
                      ref={zoomRef}
                      className="min-w-[52px] text-center font-mono text-mono-md text-on-surface select-none"
                      dir="ltr"
                    >
                      100%
                    </span>
                    <button
                      type="button"
                      onClick={() =>
                        zoomAtScreen(sizeRef.current.width / 2, sizeRef.current.height / 2, 1.25)
                      }
                      className={ICON_BTN}
                      title={pick(lang, 'تكبير', 'Zoom in')}
                      aria-label={pick(lang, 'تكبير', 'Zoom in')}
                    >
                      <Icon name="zoom_in" className="text-title-md" />
                    </button>
                    <span className="w-px h-5 bg-outline mx-0.5" aria-hidden="true" />
                    <button
                      type="button"
                      onClick={fitCurrentSpace}
                      className={ICON_BTN}
                      title={pick(lang, 'ملاءمة الرسم للنافذة', 'Fit drawing to window')}
                      aria-label={pick(lang, 'ملاءمة الرسم للنافذة', 'Fit drawing to window')}
                    >
                      <Icon name="fit_screen" className="text-title-md" />
                    </button>
                  </div>
                </div>
              </div>

              {/* Note draft popover anchored to the world point */}
              {notePos && noteAnchor ? (
                <div
                  className="absolute z-30 w-[300px] max-w-[calc(100%-1rem)] rounded-lg border border-primary/50 bg-surface-container shadow-2xl overflow-hidden"
                  style={{
                    left: Math.max(
                      8,
                      Math.min(notePos.x + 14, Math.max(8, sizeRef.current.width - 308)),
                    ),
                    top: Math.max(
                      8,
                      Math.min(notePos.y - 44, Math.max(8, sizeRef.current.height - 140)),
                    ),
                  }}
                >
                  <div className="flex items-center gap-1.5 px-gutter-sm py-1.5 bg-surface-container-low border-b border-outline">
                    <Icon name="sticky_note_2" className="text-label-lg text-primary shrink-0" />
                    <span className="font-label text-label-sm text-on-surface-variant flex-1">
                      {pick(lang, 'ملاحظة جديدة', 'New note')}
                    </span>
                    <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
                      X {formatCoordinate(noteAnchor[0])} · Y {formatCoordinate(noteAnchor[1])}
                    </span>
                  </div>
                  <div className="p-gutter-sm flex flex-col gap-gutter-sm">
                    <input
                      autoFocus
                      type="text"
                      value={noteDraft}
                      onChange={(e) => setNoteDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.preventDefault();
                          saveNoteDraft();
                        } else if (e.key === 'Escape') {
                          e.preventDefault();
                          cancelNoteDraft();
                        }
                      }}
                      placeholder={pick(lang, 'اكتب نص الملاحظة...', 'Type the note...')}
                      maxLength={2000}
                      className="w-full px-2.5 py-1.5 rounded-sm bg-surface border border-outline text-on-surface font-body text-body-md outline-none focus:border-primary placeholder:text-on-surface-variant/60"
                      dir="auto"
                    />
                    <div className="flex items-center justify-end gap-gutter-xs">
                      <button
                        type="button"
                        onClick={cancelNoteDraft}
                        className="px-2.5 py-1 rounded-sm bg-surface-container-high border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-sm transition-colors"
                      >
                        {pick(lang, 'إلغاء', 'Cancel')}
                      </button>
                      <button
                        type="button"
                        onClick={saveNoteDraft}
                        disabled={!noteDraft.trim()}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-sm transition-colors disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-primary disabled:hover:text-on-primary"
                      >
                        <Icon name="check" className="text-label-lg" />
                        <span>{pick(lang, 'حفظ الملاحظة', 'Save note')}</span>
                      </button>
                    </div>
                  </div>
                </div>
              ) : null}

              {/* First frame loading overlay */}
              {!frameReady && !frameError ? (
                <div className="absolute inset-0 z-10 flex items-center justify-center bg-surface/40 backdrop-blur-[1px] pointer-events-none">
                  <div className="inline-flex items-center gap-gutter-sm px-gutter-md py-gutter-sm rounded-md bg-surface-container/95 border border-outline shadow-lg text-on-surface font-label text-label-lg">
                    <Spinner className="w-4 h-4 text-secondary" />
                    <span>{pick(lang, 'جارٍ عرض الرسم...', 'Rendering the drawing...')}</span>
                  </div>
                </div>
              ) : null}

              {/* Frame fetch error banner with retry */}
              {frameError ? (
                <div className="absolute top-3 inset-x-3 mx-auto z-30 w-[min(560px,calc(100%-1.5rem))] rounded-md border border-error/50 bg-surface-container/95 backdrop-blur-sm shadow-2xl px-gutter-md py-gutter-sm flex items-start gap-gutter-sm">
                  <Icon name="error" className="text-title-md text-error shrink-0 mt-0.5" />
                  <div className="flex-1 min-w-0">
                    <p className="font-label text-label-md text-error">
                      {pick(lang, 'تعذّر تحديث إطار العرض', 'Could not refresh the viewport frame')}
                    </p>
                    <p
                      className="font-mono text-mono-sm text-on-surface-variant break-words"
                      dir="auto"
                    >
                      {frameError}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setFrameError(null);
                      scheduleViewportFetch(true);
                    }}
                    className="px-2.5 py-1 rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-secondary font-label text-label-sm transition-colors shrink-0"
                  >
                    {pick(lang, 'إعادة المحاولة', 'Retry')}
                  </button>
                  <button
                    type="button"
                    onClick={() => setFrameError(null)}
                    className={ICON_BTN}
                    title={pick(lang, 'إخفاء الخطأ', 'Dismiss error')}
                    aria-label={pick(lang, 'إخفاء الخطأ', 'Dismiss error')}
                  >
                    <Icon name="close" className="text-label-lg" />
                  </button>
                </div>
              ) : null}
            </main>

            <CadLayersSidebar
              lang={lang}
              layers={doc.layers}
              visibleLayers={visibleLayers}
              onToggleLayer={handleToggleLayer}
              onShowAll={handleShowAllLayers}
              onHideAll={handleHideAllLayers}
              onIsolateLayer={handleIsolateLayer}
              markups={markups}
              selectedMarkupId={selectedMarkupId}
              onFocusMarkup={focusMarkup}
              onDeleteMarkup={(id) => deleteMarkupById(id)}
              onClearMarkups={() => setClearConfirmOpen(true)}
              clearingMarkups={clearingMarkups}
              unitLabel={doc.unitLabel}
              unitScale={doc.unitScale}
              dirty={markupsDirty}
              saving={savingMarkups}
              onSave={() => void handleSaveMarkups()}
              prewarm={prewarm}
              modeBusy={modeBusy}
              onModeChange={(mode) => void handleModeChange(mode)}
            />
          </div>
        </div>
      ) : null}

      {/* Converter picker modal ---------------------------------------------- */}
      {converterOpen && !browserOnly ? (
        <ConverterPickerModal
          lang={lang}
          filePath={missing?.path ?? doc?.path ?? context.path}
          onClose={() => setConverterOpen(false)}
          onApplied={handleConverterApplied}
        />
      ) : null}

      {/* Clear markups confirmation ------------------------------------------- */}
      {clearConfirmOpen ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-[2px] p-gutter-lg"
          role="dialog"
          aria-modal="true"
          aria-labelledby="cad-clear-markups-title"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget && !clearingMarkups) setClearConfirmOpen(false);
          }}
        >
          <div className="w-full max-w-[460px] rounded-lg border border-outline bg-surface-container shadow-2xl overflow-hidden animate-surface-enter">
            <div className="flex items-start gap-gutter-sm px-gutter-lg py-gutter-md border-b border-outline">
              <span className="inline-flex items-center justify-center w-9 h-9 rounded-sm bg-error/15 text-error shrink-0">
                <Icon name="delete_sweep" className="text-title-lg" />
              </span>
              <div className="min-w-0">
                <h2
                  id="cad-clear-markups-title"
                  className="font-title text-title-md text-on-surface"
                >
                  {pick(
                    lang,
                    'مسح كل القياسات والملاحظات؟',
                    'Clear all measurements and notes?',
                  )}
                </h2>
                <p className="mt-0.5 font-body text-body-md text-on-surface-variant">
                  {pick(
                    lang,
                    `سيتم حذف ${formatCount(markups.length)} من القياسات والملاحظات المحفوظة لهذا الرسم نهائياً.`,
                    `This permanently deletes all ${formatCount(markups.length)} saved measurements and notes for this drawing.`,
                  )}
                </p>
              </div>
            </div>
            <div className="px-gutter-lg py-gutter-md flex items-center justify-end gap-gutter-sm">
              <button
                type="button"
                className={GHOST_BTN}
                disabled={clearingMarkups}
                onClick={() => setClearConfirmOpen(false)}
              >
                {pick(lang, 'إلغاء', 'Cancel')}
              </button>
              <button
                type="button"
                disabled={clearingMarkups}
                onClick={() => void performClearMarkups()}
                className="inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-sm bg-error text-on-error hover:bg-error/85 font-label text-label-md transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
              >
                {clearingMarkups ? (
                  <Spinner />
                ) : (
                  <Icon name="delete_forever" className="text-label-lg" />
                )}
                <span>
                  {clearingMarkups
                    ? pick(lang, 'جارٍ المسح...', 'Clearing...')
                    : pick(lang, 'مسح الكل', 'Clear all')}
                </span>
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* Block Quantity Schedule modal --------------------------------------- */}
      {doc ? (
        <CadQuantityScheduleModal
          open={qsModalOpen}
          sha1={doc.sha1}
          docName={doc.name}
          activeSpace={activeSpace}
          visibleLayers={Array.from(visibleLayers)}
          cropBounds={cropBounds}
          lang={lang}
          onClose={() => setQsModalOpen(false)}
          onHighlightBlock={(blockName, layerFilter) => {
            void runSelectSimilar(blockName, layerFilter);
          }}
          onToast={pushToast}
        />
      ) : null}

      {/* Quick Print Suite modal (standalone window mount) ------------------- */}
      {quickPrint ? (
        <QuickPrintModal request={quickPrint} onClose={closeQuickPrint} />
      ) : null}

      {/* Local + shared toasts ------------------------------------------------ */}
      <div
        className="fixed bottom-4 end-4 z-[90] flex flex-col gap-2 w-[min(380px,calc(100vw-2rem))] pointer-events-none"
        aria-live="polite"
      >
        {[
          ...toasts.map((t) => ({ ...t, source: 'local' as const })),
          ...appToasts.map((t) => ({ ...t, source: 'app' as const })),
        ].map((t) => {
          const tone =
            t.kind === 'success'
              ? 'border-success/50 text-success'
              : t.kind === 'error'
                ? 'border-error/50 text-error'
                : t.kind === 'warning'
                  ? 'border-warning/50 text-warning'
                  : 'border-secondary/50 text-secondary';
          const icon =
            t.kind === 'success'
              ? 'check_circle'
              : t.kind === 'error'
                ? 'error'
                : t.kind === 'warning'
                  ? 'warning'
                  : 'info';
          return (
            <div
              key={`${t.source}-${t.id}`}
              role={t.kind === 'error' ? 'alert' : 'status'}
              className={`pointer-events-auto flex items-start gap-gutter-sm px-gutter-md py-gutter-sm rounded-md border bg-surface-container/95 backdrop-blur-md shadow-2xl animate-surface-enter ${tone}`}
            >
              <Icon name={icon} className="text-title-md shrink-0 mt-0.5" />
              <p
                className="flex-1 min-w-0 font-body text-body-md text-on-surface break-words"
                dir="auto"
              >
                {t.message}
              </p>
              <button
                type="button"
                onClick={() => (t.source === 'local' ? dismissToast(t.id) : dismissAppToast(t.id))}
                className="inline-flex items-center justify-center w-5 h-5 rounded-sm text-on-surface-variant hover:text-on-surface shrink-0"
                aria-label={pick(lang, 'إغلاق التنبيه', 'Dismiss notification')}
              >
                <Icon name="close" className="text-label-lg" />
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
}
