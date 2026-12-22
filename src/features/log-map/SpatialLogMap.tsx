// Phase 6 — Spatial Log Map (Spatial City-of-Files).
// Matches `stitch_refs/rasd_log_map_view/code.html`: Omarchy top bar with map
// scope toggle + live search + live LOD zoom indicator + Reset View, full-bleed
// 60fps canvas (LOD 1..4, frustum culling, clipped building labels), floating
// legend + LOD pills + zoom controls + clickable mini-map HUD, right-hand
// 4-level building inspector, and bottom telemetry bar.
// Data comes from the Rust `log_map_*` commands (cached-first paint + async
// refresh; `rasd://log-map-changed` watcher refreshes while visible).

import { useEffect, useRef, useState } from 'react';
import { bridge, isTauri } from '../../lib/bridge';
import { formatBytes, formatInt } from '../../lib/format';
import { dirFor, pick } from '../../lib/i18n';
import {
  WORKSPACE_IDS,
  type MapBuilding,
  type MapLayout,
  type MapScope,
} from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { usePhase6Store } from '../../stores/phase6Store';
import { Icon } from '../../components/Icon';
import { RasdLogoSvg } from '../../components/RasdLogoSvg';
import { ArchiveBrowserModal } from '../archive/ArchiveBrowserModal';
import {
  LogMapEngine,
  LOD_LABELS,
  cameraForScope,
  type MapHud,
} from './logMapEngine';

const CAD_EXT = new Set(['dwg', 'dxf', 'dgn']);
const ARCHIVE_EXT = new Set(['zip', 'rar', '7z', 'tar', 'gz', 'tgz', 'bz2', 'xz']);

const KIND_ICON: Record<string, string> = {
  CAD: 'design_services',
  Excel: 'table_chart',
  PDF: 'picture_as_pdf',
  Word: 'description',
  Image: 'image',
  Other: 'insert_drive_file',
};

function extOf(name: string): string {
  const i = name.lastIndexOf('.');
  return i >= 0 ? name.slice(i + 1).toLowerCase() : '';
}

function iconForKind(kind: string): string {
  return KIND_ICON[kind] ?? 'insert_drive_file';
}

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function kindBadgeStyle(color: string): React.CSSProperties {
  return {
    color,
    backgroundColor: `${color}1f`,
    borderColor: `${color}55`,
  };
}

interface HudState extends MapHud {
  total: number;
}

export function SpatialLogMap() {
  const lang = useAppStore((s) => s.lang);
  const pushToast = useAppStore((s) => s.pushToast);
  const activeWs = useAppStore((s) => s.activeWs);
  const setActiveWs = useAppStore((s) => s.setActiveWs);
  const request = usePhase6Store((s) => s.logMap);
  const closeLogMap = usePhase6Store((s) => s.closeLogMap);
  const desktopOnly = !isTauri();

  const project = request?.project ?? null;
  const initialPath = request?.initialPath ?? null;
  const [scope, setScope] = useState<MapScope>(request?.scope ?? 'global');
  const [layout, setLayout] = useState<MapLayout | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [live, setLive] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const [query, setQuery] = useState('');
  const [matches, setMatches] = useState<number | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [hud, setHud] = useState<HudState>({ zoomPct: 24, lod: 1, visible: 0, total: 0 });
  const [archive, setArchive] = useState<{ path: string; name: string } | null>(null);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const miniRef = useRef<HTMLCanvasElement | null>(null);
  const engineRef = useRef<LogMapEngine | null>(null);
  const initialAppliedRef = useRef(false);
  const layoutRef = useRef<MapLayout | null>(null);

  useEffect(() => {
    layoutRef.current = layout;
  }, [layout]);

  // Sync scope / project when the overlay is re-opened from another entry point.
  useEffect(() => {
    if (!request) return;
    initialAppliedRef.current = false;
    setScope(request.scope);
    setQuery('');
    setMatches(null);
    setSelectedId(null);
    setHud({ zoomPct: Math.round(cameraForScope(request.scope).zoom * 100), lod: 1, visible: 0, total: 0 });
    // Only react to a newly issued request object.
  }, [request]);

  // Engine lifecycle. Only `canvasRef` is mounted immediately; `miniRef` mounts
  // once `layout` arrives and is attached dynamically via `setMiniCanvas`.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || desktopOnly) return;
    let engine: LogMapEngine | null = null;
    try {
      engine = new LogMapEngine(canvas, miniRef.current, {
        onHud: (next) => setHud(next),
        onSelect: (id) => setSelectedId(id),
      });
      engineRef.current = engine;
    } catch {
      engineRef.current = null;
    }
    return () => {
      engineRef.current = null;
      engine?.destroy();
    };
  }, [desktopOnly]);

  // Load cached layout first (instant paint), then compute fresh layout, start
  // the Rust watcher and subscribe to `rasd://log-map-changed` while visible.
  useEffect(() => {
    if (desktopOnly) {
      setLoading(false);
      setError('Requires the Rasd desktop runtime.');
      return;
    }
    const eng = engineRef.current;
    if (!eng) return;
    const projArg = scope === 'project' ? project : null;

    let disposed = false;
    let debounceTimer: number | undefined;
    let unwatchTimer: number | undefined;
    let inFlight = false;
    let queued = false;
    let unlisten: (() => void) | null = null;

    setError(null);
    setLive(false);
    setQuery('');
    setMatches(null);
    setSelectedId(null);
    setLayout(null);
    setLoading(true);
    eng.setQuery('');
    eng.setLayout(null, scope);
    eng.setCamera(cameraForScope(scope, 5200, 3600), false);

    let positioned = false;
    const applyLayout = (next: MapLayout) => {
      setLayout(next);
      eng.setLayout(next, scope);
      let flew = false;
      if (!initialAppliedRef.current && initialPath) {
        initialAppliedRef.current = true;
        const norm = initialPath.replace(/\\/g, '/').toLowerCase();
        const hit = next.buildings.find((b) => {
          const p = (b.path || '').replace(/\\/g, '/').toLowerCase();
          const r = (b.relPath || '').replace(/\\/g, '/').toLowerCase();
          return p === norm || r === norm || p.endsWith(norm) || norm.endsWith(r);
        });
        if (hit) {
          setSelectedId(hit.id);
          eng.flyToBuilding(hit, 1.85);
          flew = true;
        }
      }
      if (!positioned && !flew) {
        positioned = true;
        eng.resetCamera(false);
      }
    };

    const loadFresh = async () => {
      try {
        const fresh = await bridge.logMap.layout(scope, projArg);
        if (disposed) return;
        applyLayout(fresh);
        setLoading(false);
        setError(null);
        setLive(true);
      } catch (e) {
        if (disposed) return;
        setLoading(false);
        setError(errorText(e));
      }
    };

    const doRefresh = async () => {
      if (disposed) return;
      if (typeof document !== 'undefined' && document.hidden) return;
      if (inFlight) {
        queued = true;
        return;
      }
      inFlight = true;
      setRefreshing(true);
      try {
        const fresh = await bridge.logMap.layout(scope, projArg);
        if (!disposed) {
          applyLayout(fresh);
          setError(null);
        }
      } catch {
        // Keep the last good layout on a background refresh failure.
      } finally {
        inFlight = false;
        if (!disposed) {
          setRefreshing(false);
          if (queued) {
            queued = false;
            void doRefresh();
          }
        }
      }
    };

    const scheduleRefresh = () => {
      if (disposed) return;
      if (typeof document !== 'undefined' && document.hidden) return;
      if (debounceTimer !== undefined) window.clearTimeout(debounceTimer);
      debounceTimer = window.setTimeout(() => void doRefresh(), 250);
    };

    // 1) Cached-first paint.
    void (async () => {
      try {
        const cached = await bridge.logMap.cached(scope, projArg);
        if (!disposed && cached) {
          applyLayout(cached);
          setLoading(false);
        }
      } catch {
        // No cache (or desktop-only) — the fresh layout call reports real errors.
      }
      if (disposed) return;
      // 2) Fresh async layout.
      void loadFresh();
      // 3) Watcher + event subscription.
      void bridge.onLogMapChanged((payload) => {
        if (disposed) return;
        if (payload.scope !== scope) return;
        if (scope === 'project') {
          if ((payload.project ?? '').toLowerCase() !== (project ?? '').toLowerCase()) return;
        }
        scheduleRefresh();
      }).then((fn) => {
        if (disposed) fn();
        else unlisten = fn;
      });
      // Debounce watch start slightly so React StrictMode double-mount does not
      // start and immediately drop a watcher thread.
      unwatchTimer = window.setTimeout(() => {
        if (disposed) return;
        void bridge.logMap
          .watch(scope, projArg)
          .then(() => {
            if (!disposed) setLive(true);
          })
          .catch(() => {
            if (!disposed) setLive(false);
          });
      }, 120);
    })();

    return () => {
      disposed = true;
      if (unwatchTimer !== undefined) window.clearTimeout(unwatchTimer);
      if (debounceTimer !== undefined) window.clearTimeout(debounceTimer);
      if (unlisten) unlisten();
      void bridge.logMap.unwatch(scope, projArg).catch(() => undefined);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope, project, reloadTick, desktopOnly, initialPath]);

  // Keep engine selection in sync with React state.
  useEffect(() => {
    engineRef.current?.setSelected(selectedId);
  }, [selectedId]);

  const selected: MapBuilding | null = layout
    ? layout.buildings.find((b) => b.id === selectedId) ?? null
    : null;

  const toggleScope = (next: MapScope) => {
    if (next === scope) return;
    if (next === 'project' && !project) {
      pushToast(
        'info',
        pick(lang, 'لا يوجد مشروع نشط لخريطة المشروع.', 'No active project for the project map.'),
      );
      return;
    }
    try {
      localStorage.setItem('rasd_map_scope', next);
    } catch {
      // storage unavailable — scope still switches for this session
    }
    setScope(next);
  };

  const onQueryChange = (value: string) => {
    setQuery(value);
    const eng = engineRef.current;
    if (!eng) return;
    const q = value.trim();
    if (!q) {
      eng.setQuery('');
      setMatches(null);
      return;
    }
    setMatches(eng.search(q));
  };

  const resetView = () => {
    setQuery('');
    setMatches(null);
    const eng = engineRef.current;
    if (!eng) return;
    eng.setQuery('');
    eng.resetCamera(true);
  };

  const openBuilding = (b: MapBuilding) => {
    if (!b.path) {
      pushToast(
        'warning',
        pick(lang, 'مسار الملف غير متاح.', 'The file path is unavailable.'),
      );
      return;
    }
    const ext = (b.ext || extOf(b.name)).toLowerCase();
    if (CAD_EXT.has(ext) || b.kind === 'CAD') {
      void bridge.cad
        .openViewer(b.path)
        .then(() => {
          pushToast(
            'success',
            pick(lang, `فُتح «${b.name}» في عارض CAD.`, `"${b.name}" opened in the CAD viewer.`),
          );
        })
        .catch((e) => {
          pushToast(
            'error',
            `${pick(lang, 'تعذّر فتح عارض CAD', 'Could not open the CAD viewer')}: ${errorText(e)}`,
          );
        });
      return;
    }
    if (ARCHIVE_EXT.has(ext)) {
      setArchive({ path: b.path, name: b.name });
      return;
    }
    void bridge.platform
      .openExternal(b.path)
      .then(() => {
        pushToast(
          'info',
          pick(lang, `فُتح «${b.name}» في التطبيق الافتراضي.`, `"${b.name}" opened in the default app.`),
        );
      })
      .catch((e) => {
        pushToast(
          'error',
          `${pick(lang, 'تعذّر فتح الملف', 'Could not open the file')}: ${errorText(e)}`,
        );
      });
  };

  const revealBuilding = (b: MapBuilding) => {
    if (!b.path) return;
    void bridge.platform
      .revealInFileManager(b.path)
      .then(() => {
        pushToast(
          'info',
          pick(lang, `أُظهر «${b.name}» في مستكشف الملفات.`, `Revealed "${b.name}" in the file manager.`),
        );
      })
      .catch((e) => {
        pushToast(
          'error',
          `${pick(lang, 'تعذّر إظهار الملف', 'Could not reveal the file')}: ${errorText(e)}`,
        );
      });
  };

  const handleExtracted = (file: { fullPath: string; name: string }) => {
    setArchive(null);
    if (CAD_EXT.has(extOf(file.name)) || CAD_EXT.has(extOf(file.fullPath))) {
      void bridge.cad.openViewer(file.fullPath).catch((e) => {
        pushToast(
          'error',
          `${pick(lang, 'تعذّر فتح عارض CAD', 'Could not open the CAD viewer')}: ${errorText(e)}`,
        );
      });
      return;
    }
    void bridge.platform.openExternal(file.fullPath).catch((e) => {
      pushToast('error', `${pick(lang, 'تعذّر فتح الملف', 'Could not open the file')}: ${errorText(e)}`);
    });
  };

  const counts = layout?.counts ?? null;
  const lodLabel = LOD_LABELS[hud.lod] ?? LOD_LABELS[1];
  const zoomText = `Zoom: ${pick(lang, lodLabel.ar, lodLabel.en)} (LOD ${hud.lod} · ${hud.zoomPct}%)`;

  const countsText = counts
    ? scope === 'project'
      ? `${pick(lang, 'مشروع', 'Project')}${project ? ` (${project})` : ''} · ${formatInt(counts.sectors)} ${pick(lang, 'قطاع', 'Sectors')} · ${formatInt(counts.blocks)} ${pick(lang, 'كتلة', 'Blocks')} · ${formatInt(counts.subBlocks)} ${pick(lang, 'مجموعة', 'Sub-Blocks')} · ${formatInt(counts.files)} ${pick(lang, 'ملف', 'Files')}`
      : `${formatInt(counts.districts)} ${pick(lang, 'حي', 'Districts')} · ${formatInt(counts.sectors)} ${pick(lang, 'قطاع', 'Sectors')} · ${formatInt(counts.blocks)} ${pick(lang, 'كتلة', 'Blocks')} · ${formatInt(counts.subBlocks)} ${pick(lang, 'مجموعة', 'Sub-Blocks')} · ${formatInt(counts.files)} ${pick(lang, 'ملف', 'Files')}`
    : pick(lang, 'جارٍ التحميل…', 'Loading…');

  const totalFiles = layout?.counts.files ?? 0;
  const showHud = !desktopOnly && Boolean(layout);

  // Attach/detach the mini-map canvas whenever the HUD mounts or unmounts.
  useEffect(() => {
    engineRef.current?.setMiniCanvas(showHud ? miniRef.current : null);
  }, [showHud]);

  return (
    <div
      dir={dirFor(lang)}
      className="fixed inset-0 z-[80] flex flex-col bg-surface omarchy-grid-bg p-gutter-md gap-gutter-md overflow-hidden"
      role="dialog"
      aria-modal="true"
      aria-label={pick(lang, 'خريطة السجل المكاني', 'Spatial Log Map')}
    >
      {/* 1. Top bar */}
      <header className="shrink-0 rounded-md bg-surface-container border border-outline px-gutter-lg py-gutter-sm flex flex-wrap items-center justify-between gap-gutter-md">
        <div className="flex items-center gap-gutter-md flex-wrap">
          <div className="flex items-center gap-gutter-sm px-gutter-sm py-gutter-xs rounded-sm bg-surface-container-low border border-outline" dir="ltr">
            <RasdLogoSvg className="w-14 h-4 shrink-0" title="RASD" />
            <span className="font-mono text-mono-sm text-secondary">SYSTEM://LOG_MAP_VIEW</span>
          </div>

          <div
            role="group"
            aria-label="Workspaces"
            className="flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm bg-surface-container-low border border-outline"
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

          <div
            role="group"
            aria-label="Map Scope"
            className="inline-flex items-center gap-gutter-xs p-0.5 rounded bg-surface-container-low border border-outline"
          >
            <button
              type="button"
              aria-pressed={scope === 'global'}
              onClick={() => toggleScope('global')}
              className={
                scope === 'global'
                  ? 'inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm bg-primary-container text-on-primary-container font-label text-label-sm transition-colors duration-state-change cursor-pointer'
                  : 'inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm bg-transparent text-on-surface-variant hover:text-on-surface font-label text-label-sm transition-colors duration-state-change cursor-pointer'
              }
            >
              <Icon name="public" className="text-label-lg" />
              <span>{pick(lang, 'خريطة عالم المشاريع (All)', 'World Map (All)')}</span>
            </button>
            <button
              type="button"
              aria-pressed={scope === 'project'}
              disabled={!project}
              onClick={() => toggleScope('project')}
              title={project ?? pick(lang, 'لا يوجد مشروع نشط', 'No active project')}
              className={
                scope === 'project'
                  ? 'inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm bg-primary-container text-on-primary-container font-label text-label-sm transition-colors duration-state-change cursor-pointer'
                  : `inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm bg-transparent font-label text-label-sm transition-colors duration-state-change ${
                      project
                        ? 'text-on-surface-variant hover:text-on-surface cursor-pointer'
                        : 'text-on-surface-variant/40 cursor-not-allowed'
                    }`
              }
            >
              <Icon name="apartment" className="text-label-lg" />
              <span className="max-w-[14rem] truncate">
                {pick(lang, 'خريطة المشروع', 'Project Map')}
                {project ? ` (${project})` : ''}
              </span>
            </button>
          </div>
        </div>

        <div className="flex items-center gap-gutter-md flex-wrap">
          <label className="relative flex items-center w-64 sm:w-72 rounded bg-surface border border-outline px-gutter-md py-gutter-xs gap-gutter-sm focus-within:border-secondary focus-within:ring-1 focus-within:ring-secondary transition-colors duration-state-change">
            <Icon name="search" className="text-label-lg text-secondary shrink-0" />
            <input
              type="search"
              value={query}
              onChange={(e) => onQueryChange(e.target.value)}
              disabled={desktopOnly}
              placeholder={pick(lang, 'ابحث بين الملفات أو القطاعات…', 'Search files or sectors...')}
              className="w-full min-w-0 bg-transparent border-0 p-0 font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:ring-0 focus:outline-none"
              aria-label={pick(lang, 'بحث في الخريطة', 'Search the map')}
            />
            {query.trim() && matches !== null ? (
              <span className="font-mono text-mono-sm text-secondary shrink-0 whitespace-nowrap">
                {matches} {pick(lang, 'نتيجة', 'found')}
              </span>
            ) : null}
          </label>

          <div className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline">
            <Icon name="layers" className="text-label-lg text-secondary" />
            <span className="font-mono text-mono-sm text-on-surface tabular-nums whitespace-nowrap">
              {zoomText}
            </span>
          </div>

          <button
            type="button"
            onClick={resetView}
            disabled={desktopOnly}
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline text-on-surface hover:bg-surface-container-high hover:border-outline-variant font-label text-label-md transition-colors duration-state-change disabled:opacity-50"
          >
            <Icon name="center_focus_strong" className="text-label-lg text-primary" />
            <span>{pick(lang, 'إعادة ضبط العرض', 'Reset View')}</span>
          </button>

          <button
            type="button"
            onClick={closeLogMap}
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high hover:border-outline-variant font-label text-label-md transition-colors duration-state-change"
            aria-label={pick(lang, 'إغلاق الخريطة', 'Close the map')}
          >
            <Icon name="close" className="text-label-lg" />
            <span>{pick(lang, 'إغلاق', 'Close')}</span>
          </button>
        </div>
      </header>

      {/* 2. Tiled workspace: map viewport + inspector */}
      <main className="flex-1 min-h-0 min-w-0 grid grid-cols-1 lg:grid-cols-12 gap-gutter-md items-stretch">
        <section
          aria-label={pick(lang, 'خريطة عالم الملفات', 'Spatial city-of-files map')}
          className="lg:col-span-9 min-w-0 min-h-0 rounded-md bg-surface-container border border-secondary overflow-hidden flex flex-col"
        >
          <div className="shrink-0 px-gutter-lg py-gutter-xs bg-surface-container-low border-b border-outline flex flex-wrap items-center justify-between gap-gutter-sm">
            <div className="flex items-center gap-gutter-sm">
              <span className="w-2.5 h-2.5 rounded-full bg-primary" aria-hidden="true" />
              <span className="font-mono text-mono-sm text-secondary">root@rasd:~/Log$</span>
              <span className="font-mono text-mono-sm text-on-surface">
                map --lod={hud.lod} --nested
              </span>
            </div>
          </div>

          <div className="relative flex-1 min-h-0 bg-surface overflow-hidden">
            <canvas
              ref={canvasRef}
              className="absolute inset-0 w-full h-full block touch-none"
              style={{ cursor: desktopOnly ? 'default' : 'grab' }}
            />

            {/* Top-start telemetry pill */}
            {showHud ? (
              <div className="absolute top-0 start-0 z-10 p-gutter-md pointer-events-none">
                <div className="inline-flex max-w-full flex-wrap items-center gap-gutter-md px-gutter-md py-gutter-xs rounded bg-surface-container/90 border border-outline pointer-events-auto">
                  <span className="font-mono text-mono-sm text-on-surface-variant tabular-nums">
                    {countsText}
                  </span>
                  <span className="w-1 h-1 rounded-full bg-outline-variant" aria-hidden="true" />
                  <span className="font-mono text-mono-sm text-secondary tabular-nums whitespace-nowrap">
                    In View: {formatInt(hud.visible)} / {formatInt(hud.total)}
                  </span>
                </div>
              </div>
            ) : null}

            {/* Floating bottom HUD: legend + LOD pills + zoom + mini-map */}
            {showHud ? (
              <div className="absolute bottom-0 inset-x-0 z-10 p-gutter-md flex flex-wrap items-end justify-between gap-gutter-md pointer-events-none">
                <div className="flex flex-wrap items-center gap-gutter-sm pointer-events-auto">
                  <div className="inline-flex items-center gap-gutter-md px-gutter-md py-gutter-sm rounded-md bg-surface-container/95 border border-outline">
                    <div className="inline-flex items-center gap-gutter-xs">
                      <span className="w-2.5 h-2.5 rounded-sm bg-secondary" aria-hidden="true" />
                      <span className="font-mono text-mono-sm text-on-surface">CAD = Cyan</span>
                    </div>
                    <div className="inline-flex items-center gap-gutter-xs">
                      <span className="w-2.5 h-2.5 rounded-sm bg-primary" aria-hidden="true" />
                      <span className="font-mono text-mono-sm text-on-surface">Excel = Green</span>
                    </div>
                    <div className="inline-flex items-center gap-gutter-xs">
                      <span className="w-2.5 h-2.5 rounded-sm bg-warning" aria-hidden="true" />
                      <span className="font-mono text-mono-sm text-on-surface">PDF = Amber</span>
                    </div>
                  </div>

                  <div
                    role="group"
                    aria-label="LOD Level"
                    className="inline-flex items-center gap-gutter-xs p-gutter-xs rounded-md bg-surface-container/95 border border-outline"
                  >
                    {[
                      { n: 1, ar: 'LOD 1: الأحياء', en: 'LOD 1: Districts' },
                      { n: 2, ar: 'LOD 2: القطاعات', en: 'LOD 2: Sectors' },
                      { n: 3, ar: 'LOD 3: الكتل', en: 'LOD 3: Blocks' },
                      { n: 4, ar: 'LOD 4: الملفات', en: 'LOD 4: Files' },
                    ].map((p) => (
                      <button
                        key={p.n}
                        type="button"
                        onClick={() => engineRef.current?.focusLod(p.n)}
                        className={
                          hud.lod === p.n
                            ? 'px-gutter-sm py-1 rounded-sm bg-secondary-container text-on-secondary-container font-mono text-mono-sm'
                            : 'px-gutter-sm py-1 rounded-sm font-mono text-mono-sm text-on-surface-variant hover:text-on-surface'
                        }
                      >
                        {pick(lang, p.ar, p.en)}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="flex items-end gap-gutter-sm pointer-events-auto">
                  <div className="flex flex-col rounded-md bg-surface-container/95 border border-outline overflow-hidden">
                    <button
                      type="button"
                      aria-label={pick(lang, 'تكبير', 'Zoom in')}
                      onClick={() => engineRef.current?.zoomIn()}
                      className="w-9 h-9 flex items-center justify-center text-on-surface hover:bg-surface-container-high border-b border-outline transition-colors"
                    >
                      <Icon name="add" className="text-title-md" />
                    </button>
                    <button
                      type="button"
                      aria-label={pick(lang, 'تصغير', 'Zoom out')}
                      onClick={() => engineRef.current?.zoomOut()}
                      className="w-9 h-9 flex items-center justify-center text-on-surface hover:bg-surface-container-high transition-colors"
                    >
                      <Icon name="remove" className="text-title-md" />
                    </button>
                  </div>

                  <div className="w-52 rounded-md bg-surface-container/95 border border-outline-variant p-gutter-sm flex flex-col gap-gutter-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-mono-sm text-on-surface-variant">MINI-MAP</span>
                      <span className="font-mono text-mono-sm text-secondary">4-LVL NESTED</span>
                    </div>
                    <canvas
                      ref={miniRef}
                      width={192}
                      height={108}
                      className="w-full h-24 rounded-sm bg-surface border border-outline cursor-pointer block"
                    />
                  </div>
                </div>
              </div>
            ) : null}

            {/* Desktop-only / loading / error overlays */}
            {desktopOnly ? (
              <div className="absolute inset-0 z-20 flex items-center justify-center p-gutter-lg bg-surface/80">
                <div className="max-w-lg rounded-md bg-surface-container border border-outline p-gutter-lg flex flex-col items-center text-center gap-gutter-md">
                  <div className="w-14 h-14 rounded-md bg-secondary-container text-on-secondary-container flex items-center justify-center">
                    <Icon name="desktop_windows" className="text-display-md" />
                  </div>
                  <h2 className="font-headline text-headline-sm text-on-surface">
                    {pick(lang, 'خريطة السجل المكاني تتطلب تطبيق راصد المكتبي', 'Spatial Log Map requires the Rasd desktop runtime')}
                  </h2>
                  <p className="font-body text-body-md text-on-surface-variant">
                    {pick(
                      lang,
                      'تُبنى الخريطة رباعية المستويات من ملفات سجل المشاريع الفعلية عبر نواة Rust. افتح التطبيق المكتبي لرؤية خريطتك الحقيقية — لا تُعرض بيانات وهمية هنا.',
                      'The 4-tier map is built from your real project LOG files by the Rust core. Open the desktop app to see your real map — no fabricated data is shown here.',
                    )}
                  </p>
                  <span className="font-mono text-mono-sm text-warning">DESKTOP_ONLY</span>
                </div>
              </div>
            ) : loading && !layout ? (
              <div className="absolute inset-0 z-20 flex items-center justify-center p-gutter-lg">
                <div className="rounded-md bg-surface-container border border-outline px-gutter-lg py-gutter-md flex items-center gap-gutter-md">
                  <Icon name="progress_activity" className="text-title-lg text-secondary animate-spin" />
                  <span className="font-mono text-mono-sm text-on-surface">
                    {pick(lang, 'جارٍ بناء خريطة السجل المكاني…', 'Building the spatial log map…')}
                  </span>
                </div>
              </div>
            ) : error && !layout ? (
              <div className="absolute inset-0 z-20 flex items-center justify-center p-gutter-lg">
                <div className="max-w-lg rounded-md bg-surface-container border border-error/60 p-gutter-lg flex flex-col items-center text-center gap-gutter-md">
                  <Icon name="error" className="text-display-md text-error" />
                  <h2 className="font-headline text-headline-sm text-on-surface">
                    {pick(lang, 'تعذّر بناء خريطة السجل', 'Could not build the log map')}
                  </h2>
                  <p className="font-mono text-mono-sm text-on-surface-variant break-all">{error}</p>
                  <button
                    type="button"
                    onClick={() => setReloadTick((t) => t + 1)}
                    className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors"
                  >
                    <Icon name="refresh" className="text-title-md" />
                    <span>{pick(lang, 'إعادة المحاولة', 'Retry')}</span>
                  </button>
                </div>
              </div>
            ) : null}

            {/* Non-fatal background refresh error notice */}
            {!desktopOnly && error && layout ? (
              <div className="absolute top-0 end-0 z-10 p-gutter-md">
                <div className="inline-flex items-center gap-gutter-xs rounded bg-surface-container/95 border border-error/50 px-gutter-md py-gutter-xs font-mono text-mono-sm text-error">
                  <Icon name="warning" className="text-label-lg" />
                  <span className="max-w-[18rem] truncate">{error}</span>
                  <button
                    type="button"
                    onClick={() => setReloadTick((t) => t + 1)}
                    className="underline hover:text-on-surface"
                  >
                    {pick(lang, 'تحديث', 'Refresh')}
                  </button>
                </div>
              </div>
            ) : null}
          </div>
        </section>

        {/* Inspector */}
        <aside
          aria-label={pick(lang, 'فاحص الملف', 'Building inspector')}
          className="lg:col-span-3 min-w-0 min-h-0 rounded-md bg-surface-container border border-outline overflow-hidden flex flex-col"
        >
          <div className="shrink-0 px-gutter-lg py-gutter-xs bg-surface-container-low border-b border-outline flex items-center justify-between gap-gutter-sm">
            <div className="flex items-center gap-gutter-xs">
              <span className="w-2 h-2 rounded-full bg-secondary" aria-hidden="true" />
              <span className="font-mono text-mono-sm text-secondary">inspect --building</span>
            </div>
            <span
              className="font-mono text-mono-sm px-gutter-sm py-0.5 rounded-sm border"
              style={
                selected
                  ? kindBadgeStyle(selected.color || '#94A3B8')
                  : { color: 'rgb(var(--color-on-surface-variant))', borderColor: 'rgb(var(--color-outline))' }
              }
            >
              {selected ? selected.kind : '—'}
            </span>
          </div>

          {selected ? (
            <div className="flex-1 min-h-0 overflow-y-auto p-gutter-lg flex flex-col justify-between gap-gutter-lg">
              <div className="flex flex-col gap-gutter-lg">
                <div className="flex items-center justify-between border-b border-outline pb-gutter-md">
                  <div className="flex items-center gap-gutter-xs">
                    <Icon name="apartment" className="text-title-md text-secondary" />
                    <span className="font-label text-label-md text-on-surface">
                      {pick(lang, 'فاحص المبنى', 'BUILDING INSPECTOR')}
                    </span>
                  </div>
                </div>

                <div className="rounded-md bg-surface-container-low border border-outline p-gutter-lg flex flex-col items-center text-center gap-gutter-sm">
                  <div
                    className="w-14 h-14 rounded-md flex items-center justify-center"
                    style={{ backgroundColor: `${selected.color || '#94A3B8'}26`, color: selected.color || '#94A3B8' }}
                  >
                    <Icon name={iconForKind(selected.kind)} className="text-display-md" />
                  </div>
                  <h2 className="font-mono text-mono-md text-on-surface break-all" dir="ltr">
                    {selected.name}
                  </h2>
                  <span className="font-mono text-mono-sm text-on-surface-variant">
                    {selected.kind} · {selected.ext ? selected.ext.toUpperCase() : pick(lang, 'ملف', 'File')}
                  </span>
                </div>

                <div className="flex flex-col gap-gutter-md">
                  <div className="flex flex-col gap-gutter-xs">
                    <span className="font-label text-label-sm text-on-surface-variant">
                      {pick(lang, 'التسلسل الهرمي (4 مستويات)', 'Nested Hierarchy (4 Levels)')}
                    </span>
                    <span className="font-mono text-mono-sm text-on-surface break-words">
                      {[selected.districtName, selected.sectorName, selected.blockName, selected.subBlockName]
                        .filter(Boolean)
                        .join(' > ')}
                    </span>
                  </div>

                  <div className="flex flex-col gap-gutter-xs">
                    <span className="font-label text-label-sm text-on-surface-variant">
                      {pick(lang, 'مسار الملف', 'File Path')}
                    </span>
                    <div className="p-gutter-sm rounded-sm bg-surface border border-outline">
                      <span
                        className="font-mono text-mono-sm text-secondary break-all block text-start"
                        dir="ltr"
                      >
                        {selected.path || selected.relPath || '—'}
                      </span>
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-gutter-md">
                    <div className="flex flex-col gap-gutter-xs min-w-0">
                      <span className="font-label text-label-sm text-on-surface-variant">
                        {pick(lang, 'آخر تعديل', 'Last Modified')}
                      </span>
                      <span
                        className="font-mono text-mono-sm text-on-surface tabular-nums break-words"
                        dir="ltr"
                      >
                        {selected.modified || '—'}
                      </span>
                    </div>
                    <div className="flex flex-col gap-gutter-xs min-w-0">
                      <span className="font-label text-label-sm text-on-surface-variant">
                        {pick(lang, 'حجم الملف', 'File Size')}
                      </span>
                      <span className="font-mono text-mono-sm text-primary tabular-nums" dir="ltr">
                        {formatBytes(selected.size)}
                      </span>
                    </div>
                  </div>
                </div>
              </div>

              <div className="flex flex-col gap-gutter-sm pt-gutter-md border-t border-outline">
                <button
                  type="button"
                  onClick={() => openBuilding(selected)}
                  className="w-full inline-flex items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-lg hover:bg-primary-container hover:text-on-primary-container transition-colors duration-state-change"
                >
                  <Icon name="open_in_new" className="text-title-md" />
                  <span>{pick(lang, 'فتح الملف', 'Open File')}</span>
                </button>
                <button
                  type="button"
                  onClick={() => revealBuilding(selected)}
                  className="w-full inline-flex items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-sm rounded bg-surface-container-low border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors duration-state-change"
                >
                  <Icon name="folder_open" className="text-title-md text-secondary" />
                  <span>{pick(lang, 'إظهار في المستكشف', 'Reveal in Explorer')}</span>
                </button>
              </div>
            </div>
          ) : (
            <div className="flex-1 min-h-0 overflow-y-auto p-gutter-lg flex flex-col gap-gutter-md">
              <div className="flex items-center justify-between border-b border-outline pb-gutter-md">
                <div className="flex items-center gap-gutter-xs">
                  <Icon name="apartment" className="text-title-md text-secondary" />
                  <span className="font-label text-label-md text-on-surface">
                    {pick(lang, 'فاحص المبنى', 'BUILDING INSPECTOR')}
                  </span>
                </div>
              </div>
              <div className="rounded-md bg-surface-container-low border border-dashed border-outline p-gutter-lg flex flex-col items-center text-center gap-gutter-sm">
                <Icon name="ads_click" className="text-display-md text-on-surface-variant" />
                <span className="font-label text-label-md text-on-surface">
                  {pick(lang, 'لا يوجد ملف محدد', 'No file selected')}
                </span>
                <span className="font-body text-body-sm text-on-surface-variant">
                  {pick(
                    lang,
                    'قرّب الخريطة إلى LOD 3 أو 4 ثم انقر على أحد المباني لفحص مساره وحجمه وتاريخ تعديله، أو ابحث عن ملف بالاسم.',
                    'Zoom into LOD 3 or 4 and click a building to inspect its path, size and modified date, or search for a file by name.',
                  )}
                </span>
              </div>
              {counts ? (
                <div className="grid grid-cols-2 gap-gutter-sm">
                  {[
                    { ar: 'أحياء', en: 'Districts', v: counts.districts },
                    { ar: 'قطاعات', en: 'Sectors', v: counts.sectors },
                    { ar: 'كتل', en: 'Blocks', v: counts.blocks },
                    { ar: 'مجموعات', en: 'Sub-Blocks', v: counts.subBlocks },
                  ].map((c) => (
                    <div
                      key={c.en}
                      className="rounded-sm bg-surface-container-low border border-outline px-gutter-md py-gutter-sm flex items-center justify-between gap-gutter-sm"
                    >
                      <span className="font-label text-label-sm text-on-surface-variant">
                        {pick(lang, c.ar, c.en)}
                      </span>
                      <span className="font-mono text-mono-sm text-on-surface tabular-nums">
                        {formatInt(c.v)}
                      </span>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          )}
        </aside>
      </main>

      {/* 3. Bottom telemetry bar */}
      <footer className="shrink-0 w-full px-gutter-md py-gutter-xs rounded-md bg-surface-container border border-outline flex flex-wrap items-center justify-between gap-gutter-md">
        <span className="font-mono text-mono-sm text-on-surface-variant">
          {pick(
            lang,
            `راصد // خريطة السجل المكاني · ${formatInt(totalFiles)} ملف`,
            `RASD // SPATIAL LOG MAP · ${formatInt(totalFiles)} FILES`,
          )}
        </span>
        <div className="flex items-center gap-gutter-md flex-wrap">
          {!desktopOnly && layout ? (
            <span className="inline-flex items-center gap-gutter-xs font-mono text-mono-sm text-on-surface-variant">
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  refreshing ? 'bg-warning animate-pulse' : live ? 'bg-primary' : 'bg-outline-variant'
                }`}
                aria-hidden="true"
              />
              {refreshing
                ? pick(lang, 'تحديث مباشر…', 'Refreshing…')
                : live
                  ? pick(lang, 'مراقبة مباشرة', 'Live watch')
                  : pick(lang, 'غير متصل', 'Offline')}
            </span>
          ) : null}
          <span className="font-mono text-mono-sm text-primary">
            {pick(lang, 'مرّر للتكبير LOD 1–4 · اسحب للتحريك', 'SCROLL TO ZOOM LOD 1–4 · DRAG TO PAN')}
          </span>
        </div>
      </footer>

      {archive ? (
        <ArchiveBrowserModal
          project={selected?.project}
          archivePath={archive.path}
          archiveName={archive.name}
          onClose={() => setArchive(null)}
          onOpenExtracted={handleExtracted}
        />
      ) : null}
    </div>
  );
}
