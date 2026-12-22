// Interactive Block Quantity Schedule (QS / جدول حصر البلوكات) modal for the CAD viewer.
// Supports inline editable block descriptions, Auto-Match Drawing Legend, Scope/Grouping
// toggles, Search, live Highlight/Zoom on canvas, and native Excel (.xlsx) / PDF / PNG export.

import { useCallback, useEffect, useMemo, useState } from 'react';
import { Icon } from '../../components/Icon';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import type { Lang } from '../../lib/types';
import type {
  CadBlockScheduleRowDto,
  CadWorldBoundsInput,
} from './cadQsTypes';

export interface CadQuantityScheduleModalProps {
  open: boolean;
  sha1: string;
  docName: string;
  activeSpace: string;
  visibleLayers: string[];
  cropBounds: CadWorldBoundsInput | null;
  lang: Lang;
  onClose: () => void;
  onHighlightBlock: (blockName: string, layerFilter: string | null) => void;
  onToast: (kind: 'success' | 'info' | 'warning' | 'error', message: string) => void;
}

interface EditableRow extends CadBlockScheduleRowDto {
  include: boolean;
}

type ScopeMode = 'visible' | 'all' | 'crop';

export function CadQuantityScheduleModal({
  open,
  sha1,
  docName,
  activeSpace,
  visibleLayers,
  cropBounds,
  lang,
  onClose,
  onHighlightBlock,
  onToast,
}: CadQuantityScheduleModalProps) {
  const [rows, setRows] = useState<EditableRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [matching, setMatching] = useState(false);
  const [exporting, setExporting] = useState<'xlsx' | 'pdf' | 'png' | null>(null);
  const [groupByLayer, setGroupByLayer] = useState(true);
  const [scope, setScope] = useState<ScopeMode>('visible');
  const [search, setSearch] = useState('');
  const [matchedBadge, setMatchedBadge] = useState<number | null>(null);
  const [customNames, setCustomNames] = useState<Record<string, string>>({});

  const loadSchedule = useCallback(async () => {
    if (!open || !sha1) return;
    setLoading(true);
    try {
      const useVisible = scope === 'all' ? null : visibleLayers;
      const useBounds = scope === 'crop' && cropBounds ? cropBounds : null;
      const res = await bridge.cad.blockSchedule(sha1, {
        space: activeSpace,
        groupByLayer,
        bounds: useBounds,
        visibleLayers: useVisible,
      });
      setRows(
        res.rows.map((r) => ({
          ...r,
          customName: customNames[r.blockName.toLowerCase()] ?? r.customName,
          include: true,
        })),
      );
    } catch (err) {
      onToast(
        'error',
        pick(lang, 'تعذر بناء جدول الحصر: ', 'Failed to build quantity schedule: ') +
          String(err),
      );
    } finally {
      setLoading(false);
    }
  }, [open, sha1, activeSpace, groupByLayer, scope, cropBounds, visibleLayers, customNames, lang, onToast]);

  useEffect(() => {
    if (open) {
      void loadSchedule();
    }
  }, [open, loadSchedule]);

  const handleAutoMatchLegend = useCallback(async () => {
    if (!sha1) return;
    setMatching(true);
    try {
      const res = await bridge.cad.matchLegend(sha1, scope === 'all' ? null : visibleLayers);
      const map: Record<string, string> = {};
      for (const m of res.matches) {
        map[m.blockName.toLowerCase()] = m.description;
      }
      setCustomNames((prev) => ({ ...prev, ...map }));
      setRows((prev) =>
        prev.map((r) => {
          const hit = map[r.blockName.toLowerCase()];
          return hit ? { ...r, customName: hit, legendMatched: true } : r;
        }),
      );
      setMatchedBadge(res.matchedCount);
      onToast(
        res.matchedCount > 0 ? 'success' : 'info',
        res.matchedCount > 0
          ? pick(
              lang,
              `تمت مطابقة ${res.matchedCount} بلوك من جدول الليجند تلقائياً`,
              `Auto-matched ${res.matchedCount} blocks from drawing legend`,
            )
          : pick(
              lang,
              'لم يتم العثور على رموز بلوكات مطابقة في جدول الليجند',
              'No matching block symbols detected in drawing legend',
            ),
      );
    } catch (err) {
      onToast(
        'error',
        pick(lang, 'فشلت مطابقة الليجند: ', 'Legend matching failed: ') + String(err),
      );
    } finally {
      setMatching(false);
    }
  }, [sha1, scope, visibleLayers, lang, onToast]);

  const filteredRows = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return rows;
    return rows.filter(
      (r) =>
        r.blockName.toLowerCase().includes(q) ||
        r.customName.toLowerCase().includes(q) ||
        r.layer.toLowerCase().includes(q),
    );
  }, [rows, search]);

  const selectedTotal = useMemo(
    () => rows.reduce((sum, r) => (r.include ? sum + r.qty : sum), 0),
    [rows],
  );
  const selectedRowCount = useMemo(
    () => rows.filter((r) => r.include).length,
    [rows],
  );

  const handleExport = useCallback(
    async (format: 'xlsx' | 'pdf' | 'png') => {
      if (selectedRowCount === 0) {
        onToast(
          'warning',
          pick(lang, 'اختر صفاً واحداً على الأقل للتصدير', 'Select at least one row to export'),
        );
        return;
      }
      setExporting(format);
      try {
        const res = await bridge.cad.exportQsSchedule(sha1, {
          format,
          title: pick(
            lang,
            `جدول حصر البلوكات — ${docName}`,
            `Block Quantity Schedule — ${docName}`,
          ),
          lang,
          rows: rows.map((r) => ({
            blockName: r.blockName,
            customName: r.customName,
            layer: r.layer,
            qty: r.qty,
            include: r.include,
            thumbnailDataUrl: r.thumbnailDataUrl,
          })),
        });
        onToast(
          'success',
          pick(lang, `تم التصدير بنجاح: ${res.path}`, `Exported successfully: ${res.path}`),
        );
        try {
          await bridge.platform.revealInFileManager(res.path);
        } catch {
          // non-fatal
        }
      } catch (err) {
        onToast(
          'error',
          pick(lang, 'فشل التصدير: ', 'Export failed: ') + String(err),
        );
      } finally {
        setExporting(null);
      }
    },
    [sha1, docName, lang, rows, selectedRowCount, onToast],
  );

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-xs p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-5xl max-h-[86vh] flex flex-col rounded-md border border-outline bg-surface-container shadow-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between gap-3 px-4 py-3 border-b border-outline bg-surface-container-high">
          <div className="flex items-center gap-2.5 min-w-0">
            <span className="inline-flex items-center justify-center w-8 h-8 rounded-sm bg-primary/15 text-primary border border-primary/30 shrink-0">
              <Icon name="table_chart" className="text-[18px]" />
            </span>
            <div className="min-w-0">
              <h2 className="font-title text-title-sm text-on-surface truncate">
                {pick(lang, 'جدول حصر البلوكات (QS)', 'Block Quantity Schedule (QS)')}
              </h2>
              <p className="text-body-xs text-on-surface-variant truncate">
                {docName} • {activeSpace}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={handleAutoMatchLegend}
              disabled={matching || loading}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-sm border border-secondary/50 bg-secondary/15 text-secondary hover:bg-secondary/25 font-label text-label-md transition-colors disabled:opacity-40"
            >
              <Icon name="auto_awesome" className="text-[15px]" />
              <span>
                {matching
                  ? pick(lang, 'جارٍ المطابقة...', 'Matching...')
                  : pick(lang, 'مطابقة جدول الليجند تلقائياً', 'Auto-Match Drawing Legend')}
              </span>
              {matchedBadge != null && matchedBadge > 0 && (
                <span className="ms-1 px-1.5 py-0.5 rounded-full bg-secondary text-on-secondary text-[11px] font-bold tnum">
                  {matchedBadge}
                </span>
              )}
            </button>
            <button
              type="button"
              onClick={onClose}
              className="inline-flex items-center justify-center w-8 h-8 rounded-sm border border-outline text-on-surface-variant hover:text-error hover:border-error transition-colors"
              title={pick(lang, 'إغلاق', 'Close')}
            >
              <Icon name="close" className="text-[18px]" />
            </button>
          </div>
        </div>

        {/* Controls toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 border-b border-outline bg-surface-container">
          <div className="flex flex-wrap items-center gap-2">
            {/* Scope selector */}
            <div className="inline-flex rounded-sm border border-outline overflow-hidden text-label-sm">
              {(
                [
                  ['visible', pick(lang, 'الطبقات الظاهرة', 'Visible Layers')],
                  ['all', pick(lang, 'كل الرسم', 'Whole Drawing')],
                  ['crop', pick(lang, 'منطقة القص', 'Crop Zone')],
                ] as Array<[ScopeMode, string]>
              ).map(([id, label]) => {
                const disabled = id === 'crop' && !cropBounds;
                const active = scope === id;
                return (
                  <button
                    key={id}
                    type="button"
                    disabled={disabled}
                    onClick={() => setScope(id)}
                    className={`px-2.5 py-1 transition-colors disabled:opacity-35 ${
                      active
                        ? 'bg-primary text-on-primary font-semibold'
                        : 'bg-surface-container-high text-on-surface-variant hover:text-on-surface'
                    }`}
                  >
                    {label}
                  </button>
                );
              })}
            </div>

            {/* Grouping toggle */}
            <button
              type="button"
              onClick={() => setGroupByLayer((v) => !v)}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-sm border text-label-sm transition-colors ${
                groupByLayer
                  ? 'border-secondary/60 bg-secondary/15 text-secondary'
                  : 'border-outline bg-surface-container-high text-on-surface-variant'
              }`}
            >
              <Icon name="layers" className="text-[14px]" />
              <span>
                {groupByLayer
                  ? pick(lang, 'تجميع بالبلوك + الطبقة', 'Group: Block + Layer')
                  : pick(lang, 'تجميع بالبلوك فقط', 'Group: Block Only')}
              </span>
            </button>
          </div>

          {/* Search */}
          <div className="relative min-w-[210px] flex-1 max-w-xs">
            <Icon
              name="search"
              className="absolute start-2.5 top-1/2 -translate-y-1/2 text-[15px] text-on-surface-variant pointer-events-none"
            />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={pick(lang, 'بحث باسم البلوك أو الطبقة...', 'Filter by block or layer...')}
              className="w-full ps-8 pe-3 py-1 rounded-sm border border-outline bg-surface-container-high text-body-sm text-on-surface placeholder:text-on-surface-variant focus:outline-none focus:border-secondary"
            />
          </div>
        </div>

        {/* Schedule table */}
        <div className="flex-1 overflow-auto">
          {loading ? (
            <div className="flex items-center justify-center py-16 text-on-surface-variant gap-2">
              <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
              <span className="text-body-sm">
                {pick(lang, 'جارٍ حصر البلوكات وتوليد الرموز...', 'Counting blocks & rendering symbols...')}
              </span>
            </div>
          ) : filteredRows.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-16 text-on-surface-variant gap-2">
              <Icon name="inventory_2" className="text-[32px] opacity-50" />
              <p className="text-body-sm">
                {pick(
                  lang,
                  'لا توجد بلوكات مطابقة في هذا النطاق',
                  'No matching blocks found in this scope',
                )}
              </p>
            </div>
          ) : (
            <table className="w-full border-collapse text-body-sm">
              <thead className="sticky top-0 z-10 bg-surface-container-high border-b border-outline text-label-sm text-on-surface-variant">
                <tr>
                  <th className="py-2 px-3 w-10 text-center">
                    <input
                      type="checkbox"
                      checked={rows.length > 0 && rows.every((r) => r.include)}
                      onChange={(e) => {
                        const checked = e.target.checked;
                        setRows((prev) => prev.map((r) => ({ ...r, include: checked })));
                      }}
                    />
                  </th>
                  <th className="py-2 px-2 w-16 text-center">
                    {pick(lang, 'الرمز', 'Symbol')}
                  </th>
                  <th className="py-2 px-3 text-start">
                    {pick(lang, 'اسم البلوك / الوصف (قابل للتعديل)', 'Block Name / Description (Editable)')}
                  </th>
                  <th className="py-2 px-3 text-start w-48">
                    {pick(lang, 'الطبقة', 'Layer')}
                  </th>
                  <th className="py-2 px-3 text-center w-24">
                    {pick(lang, 'الكمية', 'Qty')}
                  </th>
                  <th className="py-2 px-3 text-center w-28">
                    {pick(lang, 'إجراء', 'Actions')}
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-outline/40">
                {filteredRows.map((row) => (
                  <tr
                    key={row.key}
                    className={`hover:bg-surface-container-high/60 transition-colors ${
                      row.include ? '' : 'opacity-45'
                    }`}
                  >
                    <td className="py-2 px-3 text-center">
                      <input
                        type="checkbox"
                        checked={row.include}
                        onChange={(e) => {
                          const checked = e.target.checked;
                          setRows((prev) =>
                            prev.map((r) => (r.key === row.key ? { ...r, include: checked } : r)),
                          );
                        }}
                      />
                    </td>
                    <td className="py-1.5 px-2 text-center">
                      {row.thumbnailDataUrl ? (
                        <img
                          src={row.thumbnailDataUrl}
                          alt={row.blockName}
                          className="w-10 h-10 mx-auto rounded-sm border border-outline/60 bg-[#0F1724] object-contain"
                        />
                      ) : (
                        <div className="w-10 h-10 mx-auto rounded-sm border border-outline/40 bg-surface-container-high flex items-center justify-center text-on-surface-variant">
                          <Icon name="category" className="text-[16px]" />
                        </div>
                      )}
                    </td>
                    <td className="py-1.5 px-3">
                      <div className="flex flex-col gap-0.5">
                        <div className="flex items-center gap-1.5">
                          <input
                            type="text"
                            value={row.customName}
                            onChange={(e) => {
                              const val = e.target.value;
                              setCustomNames((prev) => ({
                                ...prev,
                                [row.blockName.toLowerCase()]: val,
                              }));
                              setRows((prev) =>
                                prev.map((r) =>
                                  r.key === row.key ? { ...r, customName: val } : r,
                                ),
                              );
                            }}
                            className="w-full px-2 py-1 rounded-sm border border-transparent hover:border-outline focus:border-secondary focus:bg-surface-container-high bg-transparent text-on-surface focus:outline-none"
                          />
                          {row.legendMatched && (
                            <span
                              className="px-1.5 py-0.5 rounded-sm bg-secondary/20 text-secondary text-[10px] font-semibold shrink-0"
                              title={pick(lang, 'مطابق من الليجند', 'Matched from Legend')}
                            >
                              {pick(lang, 'ليجند', 'Legend')}
                            </span>
                          )}
                        </div>
                        {row.customName !== row.blockName && (
                          <span className="ps-2 text-[11px] text-on-surface-variant font-mono">
                            {row.blockName}
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="py-1.5 px-3">
                      <span className="inline-flex items-center gap-1.5 max-w-[180px]">
                        <span
                          className="w-2.5 h-2.5 rounded-full shrink-0 border border-white/20"
                          style={{ backgroundColor: row.layerColor }}
                        />
                        <span className="truncate text-on-surface-variant">{row.layer}</span>
                      </span>
                    </td>
                    <td className="py-1.5 px-3 text-center font-mono font-semibold text-secondary tnum">
                      {row.qty.toLocaleString('en-US')}
                    </td>
                    <td className="py-1.5 px-3 text-center">
                      <button
                        type="button"
                        onClick={() => {
                          onHighlightBlock(row.blockName, groupByLayer ? row.layer : null);
                          onClose();
                        }}
                        className="inline-flex items-center gap-1 px-2 py-1 rounded-sm border border-outline bg-surface-container-high text-on-surface-variant hover:border-secondary hover:text-secondary text-label-sm transition-colors"
                        title={pick(lang, 'تحديد وتكبير على الرسم', 'Highlight & zoom on canvas')}
                      >
                        <Icon name="my_location" className="text-[14px]" />
                        <span>{pick(lang, 'تحديد', 'Locate')}</span>
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        {/* Footer summary + export buttons */}
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 border-t border-outline bg-surface-container-high">
          <div className="flex items-center gap-4 text-label-md">
            <span className="text-on-surface-variant">
              {pick(lang, 'الصفوف المحددة:', 'Selected rows:')}{' '}
              <strong className="text-on-surface tnum">{selectedRowCount}</strong> / {rows.length}
            </span>
            <span className="text-on-surface-variant">
              {pick(lang, 'إجمالي الكمية:', 'Total quantity:')}{' '}
              <strong className="text-secondary font-mono tnum">
                {selectedTotal.toLocaleString('en-US')}
              </strong>
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={exporting !== null || selectedRowCount === 0}
              onClick={() => void handleExport('xlsx')}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-sm bg-emerald-600 hover:bg-emerald-500 text-white font-label text-label-md transition-colors disabled:opacity-40"
            >
              <Icon name="grid_on" className="text-[15px]" />
              <span>
                {exporting === 'xlsx'
                  ? pick(lang, 'جارٍ التصدير...', 'Exporting...')
                  : pick(lang, 'تصدير Excel (.xlsx)', 'Export Excel (.xlsx)')}
              </span>
            </button>
            <button
              type="button"
              disabled={exporting !== null || selectedRowCount === 0}
              onClick={() => void handleExport('pdf')}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-sm border border-outline bg-surface-container text-on-surface hover:border-secondary hover:text-secondary font-label text-label-md transition-colors disabled:opacity-40"
            >
              <Icon name="picture_as_pdf" className="text-[15px]" />
              <span>{exporting === 'pdf' ? '...' : 'PDF'}</span>
            </button>
            <button
              type="button"
              disabled={exporting !== null || selectedRowCount === 0}
              onClick={() => void handleExport('png')}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-sm border border-outline bg-surface-container text-on-surface hover:border-secondary hover:text-secondary font-label text-label-md transition-colors disabled:opacity-40"
            >
              <Icon name="image" className="text-[15px]" />
              <span>{exporting === 'png' ? '...' : 'PNG'}</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
