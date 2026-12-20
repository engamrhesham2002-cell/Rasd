// Right-hand CAD sidebar: layer visibility, measurement log, adaptive
// prewarm status/mode and the explicit Save Measurements & Notes action.

import { useMemo, useState } from 'react';
import { Icon } from '../../components/Icon';
import { pick } from '../../lib/i18n';
import type {
  CadLayerDto,
  CadMarkup,
  CadPrewarmStatus,
  CadResourceMode,
  Lang,
} from '../../lib/types';
import {
  formatArea,
  formatClockTime,
  formatLength,
  measureDistance,
  measurePolygonArea,
  measurePolygonPerimeter,
} from './cadFormat';

export interface CadLayersSidebarProps {
  lang: Lang;
  layers: CadLayerDto[];
  visibleLayers: Set<string>;
  onToggleLayer: (name: string) => void;
  onShowAll: () => void;
  onHideAll: () => void;
  onIsolateLayer: (name: string) => void;
  markups: CadMarkup[];
  selectedMarkupId: string | null;
  onFocusMarkup: (markup: CadMarkup) => void;
  onDeleteMarkup: (id: string) => void;
  onClearMarkups: () => void;
  clearingMarkups: boolean;
  unitLabel: string;
  unitScale: number;
  dirty: boolean;
  saving: boolean;
  onSave: () => void;
  prewarm: CadPrewarmStatus | null;
  modeBusy: boolean;
  onModeChange: (mode: CadResourceMode) => void;
}

const RESOURCE_MODES: CadResourceMode[] = ['auto', 'eco', 'balanced', 'performance'];

function modeLabel(mode: string, lang: Lang): string {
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

function pauseReasonLabel(reason: string, lang: Lang): string {
  switch (reason) {
    case 'viewer_open':
      return pick(lang, 'نافذة العارض مفتوحة', 'CAD viewer is open');
    case 'user_active':
      return pick(lang, 'المستخدم نشط الآن', 'User is actively interacting');
    case 'ram_available':
      return pick(lang, 'ذاكرة المتاحة منخفضة', 'Available RAM is below 2.2 GB');
    case 'ram_percent':
      return pick(lang, 'حمل الذاكرة مرتفع', 'RAM load is high');
    case 'cpu_percent':
      return pick(lang, 'حمل المعالج مرتفع', 'CPU load is high');
    case 'battery_saver':
      return pick(lang, 'موفر البطارية مفعّل', 'Battery saver is active');
    case 'battery_low':
      return pick(lang, 'شحن البطارية منخفض', 'Battery is at or below 20%');
    case 'disabled':
      return pick(lang, 'التسخين الخلفي معطّل', 'Background prewarm is disabled');
    case 'starting':
      return pick(lang, 'جارٍ جمع بيانات النظام', 'Collecting system telemetry');
    default:
      return reason.replace(/_/g, ' ');
  }
}

function markupIcon(kind: string): string {
  switch (kind) {
    case 'distance':
      return 'straighten';
    case 'area':
    case 'polygon':
      return 'square_foot';
    case 'cloud':
    case 'revision_cloud':
      return 'cloud';
    default:
      return 'sticky_note_2';
  }
}

function markupKindLabel(kind: string, lang: Lang): string {
  switch (kind) {
    case 'distance':
      return pick(lang, 'مسافة', 'Distance');
    case 'area':
      return pick(lang, 'مساحة مستطيل', 'Area');
    case 'polygon':
      return pick(lang, 'مساحة مضلع', 'Polygon area');
    case 'cloud':
    case 'revision_cloud':
      return pick(lang, 'سحابة مراجعة', 'Revision cloud');
    default:
      return pick(lang, 'ملاحظة', 'Note');
  }
}

function markupValueText(
  markup: CadMarkup,
  unitLabel: string,
  unitScale: number,
  lang: Lang,
): string {
  switch (markup.kind) {
    case 'distance': {
      const pts = markup.points ?? [];
      const len =
        markup.value ?? (pts.length >= 2 ? measureDistance(pts[0], pts[1]).length : 0);
      return formatLength(len, unitLabel, unitScale);
    }
    case 'area':
    case 'polygon': {
      const pts = markup.points ?? [];
      const area = markup.value ?? measurePolygonArea(pts);
      const perim = measurePolygonPerimeter(pts, true);
      return perim > 0
        ? `${formatArea(area, unitLabel, unitScale)} · P ${formatLength(perim, unitLabel, unitScale)}`
        : formatArea(area, unitLabel, unitScale);
    }
    case 'cloud':
    case 'revision_cloud':
      return markup.label?.trim() || pick(lang, 'سحابة مراجعة', 'Revision cloud');
    default:
      return markup.label?.trim() || pick(lang, 'ملاحظة', 'Note');
  }
}

export function CadLayersSidebar({
  lang,
  layers,
  visibleLayers,
  onToggleLayer,
  onShowAll,
  onHideAll,
  onIsolateLayer,
  markups,
  selectedMarkupId,
  onFocusMarkup,
  onDeleteMarkup,
  onClearMarkups,
  clearingMarkups,
  unitLabel,
  unitScale,
  dirty,
  saving,
  onSave,
  prewarm,
  modeBusy,
  onModeChange,
}: CadLayersSidebarProps) {
  const [layerQuery, setLayerQuery] = useState('');
  const filteredLayers = useMemo(() => {
    const q = layerQuery.trim().toLowerCase();
    if (!q) return layers;
    return layers.filter((l) => l.name.toLowerCase().includes(q));
  }, [layers, layerQuery]);
  const visibleCount = layers.reduce(
    (acc, l) => acc + (visibleLayers.has(l.name) ? 1 : 0),
    0,
  );
  const overrideMode = prewarm?.modeOverride ?? 'auto';
  const modeSelectValue = RESOURCE_MODES.includes(overrideMode as CadResourceMode)
    ? overrideMode
    : 'auto';

  return (
    <aside className="w-[330px] shrink-0 min-h-0 flex flex-col bg-surface-container border-s border-outline">
      {/* Layers ------------------------------------------------------------ */}
      <section className="flex flex-col min-h-0 flex-[1.15] border-b border-outline">
        <div className="px-gutter-md pt-gutter-md pb-gutter-sm shrink-0">
          <div className="flex items-center justify-between gap-gutter-sm mb-gutter-sm">
            <h2 className="font-title text-title-md text-on-surface flex items-center gap-gutter-xs">
              <Icon name="layers" className="text-title-md text-secondary" />
              {pick(lang, 'الطبقات', 'Layers')}
              <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
                {visibleCount}/{layers.length}
              </span>
            </h2>
            <div className="flex items-center gap-1">
              <button
                type="button"
                className="px-2 py-1 rounded-sm bg-surface-container-high border border-outline text-on-surface-variant hover:text-secondary hover:border-secondary font-label text-label-sm transition-colors"
                onClick={onShowAll}
                disabled={layers.length === 0}
                title={pick(lang, 'إظهار كل الطبقات', 'Show all layers')}
              >
                {pick(lang, 'إظهار الكل', 'Show all')}
              </button>
              <button
                type="button"
                className="px-2 py-1 rounded-sm bg-surface-container-high border border-outline text-on-surface-variant hover:text-error hover:border-error font-label text-label-sm transition-colors disabled:opacity-40"
                onClick={onHideAll}
                disabled={layers.length === 0}
                title={pick(lang, 'إخفاء كل الطبقات', 'Hide all layers')}
              >
                {pick(lang, 'إخفاء الكل', 'Hide all')}
              </button>
            </div>
          </div>
          <label className="flex items-center gap-gutter-xs px-gutter-sm py-1.5 rounded-sm bg-surface border border-outline focus-within:border-secondary">
            <Icon name="search" className="text-label-lg text-on-surface-variant shrink-0" />
            <input
              type="text"
              value={layerQuery}
              onChange={(e) => setLayerQuery(e.target.value)}
              placeholder={pick(lang, 'تصفية الطبقات...', 'Filter layers...')}
              className="w-full bg-transparent outline-none font-body text-body-md text-on-surface placeholder:text-on-surface-variant/60"
              dir="auto"
            />
            {layerQuery ? (
              <button
                type="button"
                className="text-on-surface-variant hover:text-on-surface shrink-0"
                onClick={() => setLayerQuery('')}
                aria-label={pick(lang, 'مسح التصفية', 'Clear filter')}
              >
                <Icon name="close" className="text-label-lg" />
              </button>
            ) : null}
          </label>
        </div>
        <div className="flex-1 min-h-0 overflow-y-auto px-gutter-sm pb-gutter-sm">
          {filteredLayers.length === 0 ? (
            <p className="px-gutter-sm py-gutter-md text-center font-body text-body-md text-on-surface-variant">
              {layers.length === 0
                ? pick(lang, 'لا توجد طبقات في هذا الرسم.', 'This drawing has no layers.')
                : pick(lang, 'لا توجد طبقات مطابقة للتصفية.', 'No layers match the filter.')}
            </p>
          ) : (
            <ul className="flex flex-col gap-0.5">
              {filteredLayers.map((layer) => {
                const visible = visibleLayers.has(layer.name);
                return (
                  <li key={layer.name}>
                    <div
                      role="button"
                      tabIndex={0}
                      className={`group flex items-center gap-gutter-xs px-gutter-sm py-1.5 rounded-sm border cursor-pointer transition-colors ${
                        visible
                          ? 'bg-surface-container-low border-outline hover:border-secondary'
                          : 'bg-transparent border-transparent opacity-55 hover:opacity-80'
                      }`}
                      onClick={() => onToggleLayer(layer.name)}
                      onDoubleClick={(e) => {
                        e.preventDefault();
                        onIsolateLayer(layer.name);
                      }}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          onToggleLayer(layer.name);
                        }
                      }}
                      title={pick(
                        lang,
                        'انقر للتبديل، انقر مرتين لعزل الطبقة',
                        'Click to toggle, double-click to isolate',
                      )}
                    >
                      <span
                        className="w-3 h-3 rounded-[3px] border border-outline shrink-0"
                        style={{ backgroundColor: layer.hex || '#94A3B8' }}
                        aria-hidden="true"
                      />
                      <span
                        className={`flex-1 min-w-0 truncate font-body text-body-md ${
                          visible
                            ? 'text-on-surface'
                            : 'text-on-surface-variant line-through decoration-outline-variant'
                        }`}
                        dir="auto"
                        title={layer.name}
                      >
                        {layer.name}
                      </span>
                      <span
                        className="font-mono text-mono-sm text-on-surface-variant shrink-0 tnum"
                        dir="ltr"
                        title={pick(lang, 'عدد العناصر', 'Entity count')}
                      >
                        {layer.entityCount}
                      </span>
                      <button
                        type="button"
                        className="inline-flex items-center justify-center w-6 h-6 rounded-sm text-on-surface-variant hover:text-secondary hover:bg-surface-container-high shrink-0 transition-colors"
                        onClick={(e) => {
                          e.stopPropagation();
                          onIsolateLayer(layer.name);
                        }}
                        title={pick(lang, 'عزل هذه الطبقة فقط', 'Isolate this layer')}
                        aria-label={pick(lang, `عزل الطبقة ${layer.name}`, `Isolate layer ${layer.name}`)}
                      >
                        <Icon name="filter_center_focus" className="text-label-lg" />
                      </button>
                      <Icon
                        name={visible ? 'visibility' : 'visibility_off'}
                        className={`text-label-lg shrink-0 ${
                          visible ? 'text-secondary' : 'text-on-surface-variant/70'
                        }`}
                      />
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </section>

      {/* Markup log -------------------------------------------------------- */}
      <section className="flex flex-col min-h-0 flex-1 border-b border-outline">
        <div className="px-gutter-md pt-gutter-md pb-gutter-sm flex items-center justify-between gap-gutter-sm shrink-0">
          <h2 className="font-title text-title-md text-on-surface flex items-center gap-gutter-xs">
            <Icon name="edit_note" className="text-title-md text-secondary" />
            {pick(lang, 'سجل القياسات', 'Markups')}
            <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
              {markups.length}
            </span>
          </h2>
          <button
            type="button"
            className="inline-flex items-center gap-1 px-2 py-1 rounded-sm bg-surface-container-high border border-outline text-on-surface-variant hover:text-error hover:border-error font-label text-label-sm transition-colors disabled:opacity-40 disabled:hover:text-on-surface-variant disabled:hover:border-outline"
            onClick={onClearMarkups}
            disabled={markups.length === 0 || clearingMarkups}
            title={pick(lang, 'مسح كل القياسات والملاحظات', 'Clear all markups')}
          >
            {clearingMarkups ? (
              <span className="w-3 h-3 rounded-full border-2 border-error border-t-transparent animate-spin" />
            ) : (
              <Icon name="delete_sweep" className="text-label-lg" />
            )}
            {pick(lang, 'مسح', 'Clear')}
          </button>
        </div>
        <div className="flex-1 min-h-0 overflow-y-auto px-gutter-sm pb-gutter-sm">
          {markups.length === 0 ? (
            <div className="mx-gutter-sm my-gutter-xs px-gutter-md py-gutter-md rounded-sm border border-dashed border-outline text-center">
              <Icon name="straighten" className="text-title-lg text-on-surface-variant/60" />
              <p className="mt-1 font-body text-body-md text-on-surface-variant">
                {pick(
                  lang,
                  'لا توجد قياسات بعد. اختر أداة مسافة أو مساحة أو سحابة مراجعة أو ملاحظة من الشريط السفلي.',
                  'No markups yet. Pick distance, area, revision cloud or note from the dock below.',
                )}
              </p>
            </div>
          ) : (
            <ul className="flex flex-col gap-1">
              {markups.map((markup) => {
                const selected = markup.id === selectedMarkupId;
                const valueText = markupValueText(markup, unitLabel, unitScale, lang);
                return (
                  <li key={markup.id}>
                    <div
                      role="button"
                      tabIndex={0}
                      className={`group flex items-center gap-gutter-xs px-gutter-sm py-1.5 rounded-sm border cursor-pointer transition-colors ${
                        selected
                          ? 'bg-secondary-container/50 border-secondary'
                          : 'bg-surface-container-low border-outline hover:border-secondary/70'
                      }`}
                      onClick={() => onFocusMarkup(markup)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault();
                          onFocusMarkup(markup);
                        }
                      }}
                      title={pick(lang, 'الانتقال إلى هذا القياس', 'Jump to this markup')}
                    >
                      <span
                        className={`inline-flex items-center justify-center w-7 h-7 rounded-sm shrink-0 ${
                          markup.kind === 'distance'
                            ? 'bg-secondary/15 text-secondary'
                            : markup.kind === 'cloud' || markup.kind === 'revision_cloud'
                              ? 'bg-warning/15 text-warning'
                              : markup.kind === 'note'
                                ? 'bg-primary/15 text-primary'
                                : 'bg-primary/15 text-primary'
                        }`}
                      >
                        <Icon name={markupIcon(markup.kind)} className="text-label-lg" />
                      </span>
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center justify-between gap-gutter-xs">
                          <span className="font-label text-label-md text-on-surface truncate">
                            {markupKindLabel(markup.kind, lang)}
                          </span>
                          <span className="font-mono text-mono-sm text-on-surface-variant shrink-0">
                            {formatClockTime(markup.createdAt, lang)}
                          </span>
                        </div>
                        <div
                          className="font-mono text-mono-sm text-secondary truncate"
                          dir="auto"
                          title={valueText}
                        >
                          {valueText}
                        </div>
                      </div>
                      <button
                        type="button"
                        className="inline-flex items-center justify-center w-6 h-6 rounded-sm text-on-surface-variant hover:text-error hover:bg-error-container/40 shrink-0 transition-colors"
                        onClick={(e) => {
                          e.stopPropagation();
                          onDeleteMarkup(markup.id);
                        }}
                        aria-label={pick(lang, 'حذف القياس', 'Delete markup')}
                        title={pick(lang, 'حذف القياس', 'Delete markup')}
                      >
                        <Icon name="delete" className="text-label-lg" />
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </section>

      {/* Adaptive prewarm + resource mode ---------------------------------- */}
      <section className="px-gutter-md py-gutter-md shrink-0 flex flex-col gap-gutter-sm">
        <div className="flex items-center justify-between gap-gutter-sm">
          <h2 className="font-title text-title-md text-on-surface flex items-center gap-gutter-xs">
            <Icon name="memory" className="text-title-md text-secondary" />
            {pick(lang, 'التسخين الخلفي', 'Background prewarm')}
          </h2>
          <span
            className={`font-mono text-mono-sm px-2 py-0.5 rounded-full border ${
              prewarm?.running
                ? 'text-primary border-primary/50 bg-primary/10'
                : 'text-on-surface-variant border-outline bg-surface-container-high'
            }`}
            dir="ltr"
          >
            {prewarm
              ? prewarm.running
                ? pick(lang, 'يعمل', 'active')
                : prewarm.prewarmAllowed
                  ? pick(lang, 'خامل', 'idle')
                  : pick(lang, 'متوقف مؤقتاً', 'paused')
              : pick(lang, 'جارٍ التحميل', 'loading')}
          </span>
        </div>
        {prewarm ? (
          <>
            <div className="grid grid-cols-2 gap-gutter-xs">
              <label className="flex flex-col gap-1">
                <span className="font-label text-label-sm text-on-surface-variant">
                  {pick(lang, 'وضع الموارد', 'Resource mode')}
                </span>
                <select
                  value={modeSelectValue}
                  disabled={modeBusy}
                  onChange={(e) => onModeChange(e.target.value as CadResourceMode)}
                  className="w-full px-2 py-1.5 rounded-sm bg-surface border border-outline text-on-surface font-label text-label-md outline-none focus:border-secondary disabled:opacity-50"
                >
                  {RESOURCE_MODES.map((mode) => (
                    <option key={mode} value={mode}>
                      {modeLabel(mode, lang)}
                    </option>
                  ))}
                </select>
              </label>
              <div className="flex flex-col gap-1">
                <span className="font-label text-label-sm text-on-surface-variant">
                  {pick(lang, 'الوضع الفعّال', 'Effective mode')}
                </span>
                <div className="px-2 py-1.5 rounded-sm bg-surface-container-low border border-outline font-label text-label-md text-on-surface flex items-center justify-between gap-1">
                  <span>{modeLabel(prewarm.mode, lang)}</span>
                  {prewarm.lowImpact ? (
                    <span className="font-mono text-mono-sm text-primary" dir="ltr">
                      low-impact
                    </span>
                  ) : null}
                </div>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-x-gutter-md gap-y-1 font-mono text-mono-sm text-on-surface-variant" dir="ltr">
              <span>
                warmed {prewarm.warmedCount}/{prewarm.candidateCount}
              </span>
              <span>failed {prewarm.failedCount}</span>
              <span>interval {Math.round(prewarm.intervalMs / 1000)}s</span>
              <span>batch {prewarm.batchSize}</span>
            </div>
            {prewarm.pauseReasons.length > 0 ? (
              <div className="rounded-sm border border-warning/30 bg-warning/5 px-2 py-1.5">
                <div className="font-label text-label-sm text-warning mb-0.5">
                  {pick(lang, 'أسباب الإيقاف المؤقت', 'Auto-pause reasons')}
                </div>
                <ul className="list-disc list-inside font-body text-body-md text-on-surface-variant">
                  {prewarm.pauseReasons.slice(0, 4).map((reason) => (
                    <li key={reason}>{pauseReasonLabel(reason, lang)}</li>
                  ))}
                </ul>
              </div>
            ) : null}
            {prewarm.lastError ? (
              <p
                className="font-body text-body-md text-error truncate"
                dir="auto"
                title={prewarm.lastError}
              >
                {prewarm.lastError}
              </p>
            ) : null}
          </>
        ) : (
          <p className="font-body text-body-md text-on-surface-variant">
            {pick(lang, 'جارٍ قراءة حالة التسخين من المحرك...', 'Reading prewarm status from the engine...')}
          </p>
        )}

        <div className="pt-gutter-xs border-t border-outline flex flex-col gap-gutter-xs">
          <div className="flex items-center gap-gutter-xs font-label text-label-sm">
            <span
              className={`w-2 h-2 rounded-full shrink-0 ${
                dirty ? 'bg-warning' : 'bg-primary'
              }`}
              aria-hidden="true"
            />
            <span className={dirty ? 'text-warning' : 'text-on-surface-variant'}>
              {dirty
                ? pick(lang, 'تغييرات غير محفوظة على القياسات', 'Unsaved markup changes')
                : pick(lang, 'كل التغييرات محفوظة', 'All changes saved')}
            </span>
          </div>
          <button
            type="button"
            className="w-full inline-flex items-center justify-center gap-gutter-sm px-gutter-lg py-2.5 rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-lg transition-colors disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-primary disabled:hover:text-on-primary"
            onClick={onSave}
            disabled={!dirty || saving}
          >
            {saving ? (
              <span className="w-4 h-4 rounded-full border-2 border-on-primary border-t-transparent animate-spin" />
            ) : (
              <Icon name="save" className="text-title-md" />
            )}
            <span>
              {saving
                ? pick(lang, 'جارٍ الحفظ...', 'Saving...')
                : pick(lang, 'حفظ القياسات والملاحظات', 'Save Measurements & Notes')}
            </span>
          </button>
        </div>
      </section>
    </aside>
  );
}
