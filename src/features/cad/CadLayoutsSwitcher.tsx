// AutoCAD-grade Spaces & Layouts Switcher for Model Space + 21+ (50+) Paper
// Space layouts: compact Prev/Next sheet stepping, active space pill with
// position badge, and a searchable dark-themed popover with keyboard navigation.

import { useEffect, useMemo, useRef, useState } from 'react';
import { Icon } from '../../components/Icon';
import { pick } from '../../lib/i18n';
import type { CadSpaceDto, Lang } from '../../lib/types';

export interface CadLayoutsSwitcherProps {
  lang: Lang;
  spaces: CadSpaceDto[];
  activeSpace: string;
  onSelectSpace: (name: string) => void;
}

function formatCount(n: number): string {
  try {
    return new Intl.NumberFormat('en-US').format(Number.isFinite(n) ? n : 0);
  } catch {
    return String(n);
  }
}

function viewportCountOf(sp: CadSpaceDto): number {
  const maybe = (sp as CadSpaceDto & { viewportCount?: number }).viewportCount;
  if (typeof maybe === 'number' && Number.isFinite(maybe)) return maybe;
  return sp.viewports?.length ?? 0;
}

export function CadLayoutsSwitcher({
  lang,
  spaces,
  activeSpace,
  onSelectSpace,
}: CadLayoutsSwitcherProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [highlightIdx, setHighlightIdx] = useState(0);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);

  const activeIdx = useMemo(() => {
    const idx = spaces.findIndex((s) => s.name === activeSpace);
    return idx >= 0 ? idx : 0;
  }, [spaces, activeSpace]);

  const currentSpace = spaces[activeIdx] ?? null;

  const modelSpaces = useMemo(() => spaces.filter((s) => !s.paper), [spaces]);
  const paperSpaces = useMemo(() => spaces.filter((s) => s.paper), [spaces]);

  const trimmedQuery = query.trim().toLowerCase();

  const filteredModels = useMemo(() => {
    if (!trimmedQuery) return modelSpaces;
    return modelSpaces.filter((s) => s.name.toLowerCase().includes(trimmedQuery));
  }, [modelSpaces, trimmedQuery]);

  const filteredPapers = useMemo(() => {
    if (!trimmedQuery) return paperSpaces;
    return paperSpaces.filter((s) => s.name.toLowerCase().includes(trimmedQuery));
  }, [paperSpaces, trimmedQuery]);

  // Flat ordered list for ArrowUp/ArrowDown/Enter keyboard navigation.
  const flatVisible = useMemo(
    () => [...filteredModels, ...filteredPapers],
    [filteredModels, filteredPapers],
  );

  // Sheet index lookup (1-based among all paper spaces).
  const paperIndexMap = useMemo(() => {
    const map = new Map<string, number>();
    paperSpaces.forEach((s, idx) => map.set(s.name, idx + 1));
    return map;
  }, [paperSpaces]);

  // Reset search & highlight when popover opens; auto-focus search when > 6 spaces.
  useEffect(() => {
    if (!open) return;
    setQuery('');
    const initialIdx = spaces.findIndex((s) => s.name === activeSpace);
    setHighlightIdx(initialIdx >= 0 ? initialIdx : 0);
    if (spaces.length > 6) {
      const id = window.setTimeout(() => searchInputRef.current?.focus(), 10);
      return () => window.clearTimeout(id);
    }
    return undefined;
  }, [open, spaces, activeSpace]);

  // Keep highlight index in bounds as the user types.
  useEffect(() => {
    setHighlightIdx((prev) => {
      if (flatVisible.length === 0) return 0;
      return Math.min(prev, flatVisible.length - 1);
    });
  }, [flatVisible.length]);

  // Scroll highlighted row into view during keyboard navigation.
  useEffect(() => {
    if (!open || !listRef.current) return;
    const item = listRef.current.querySelector<HTMLElement>(`[data-space-idx="${highlightIdx}"]`);
    item?.scrollIntoView({ block: 'nearest' });
  }, [open, highlightIdx]);

  // Click-outside and Escape handling.
  useEffect(() => {
    if (!open) return;
    const onMouseDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        setOpen(false);
        return;
      }
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        e.stopPropagation();
        setHighlightIdx((prev) =>
          flatVisible.length > 0 ? (prev + 1) % flatVisible.length : 0,
        );
        return;
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        e.stopPropagation();
        setHighlightIdx((prev) =>
          flatVisible.length > 0 ? (prev - 1 + flatVisible.length) % flatVisible.length : 0,
        );
        return;
      }
      if (e.key === 'Enter' && flatVisible.length > 0) {
        const picked = flatVisible[highlightIdx];
        if (picked) {
          e.preventDefault();
          e.stopPropagation();
          onSelectSpace(picked.name);
          setOpen(false);
        }
      }
    };
    window.addEventListener('mousedown', onMouseDown, true);
    window.addEventListener('keydown', onKeyDown, true);
    return () => {
      window.removeEventListener('mousedown', onMouseDown, true);
      window.removeEventListener('keydown', onKeyDown, true);
    };
  }, [open, flatVisible, highlightIdx, onSelectSpace]);

  if (spaces.length === 0) return null;

  const stepSpace = (delta: number) => {
    if (spaces.length <= 1) return;
    const nextIdx = (activeIdx + delta + spaces.length) % spaces.length;
    onSelectSpace(spaces[nextIdx].name);
  };

  const selectAndClose = (name: string) => {
    onSelectSpace(name);
    setOpen(false);
  };

  const positionBadge =
    spaces.length > 1 ? `${activeIdx + 1}/${spaces.length}` : '1';

  return (
    <div
      ref={containerRef}
      className="relative flex items-center gap-0.5 p-0.5 rounded-sm bg-surface-container-low border border-outline shrink-0"
      role="group"
      aria-label={pick(lang, 'المساحات والليأوتس', 'Spaces and layouts')}
    >
      {spaces.length > 1 ? (
        <button
          type="button"
          onClick={() => stepSpace(-1)}
          title={pick(lang, 'المساحة / الليأوت السابق', 'Previous space / layout')}
          aria-label={pick(lang, 'المساحة / الليأوت السابق', 'Previous space / layout')}
          className="inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:text-secondary hover:bg-surface-container-high transition-colors"
        >
          <Icon name="chevron_left" className="text-title-md rtl:rotate-180" />
        </button>
      ) : null}

      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-haspopup="listbox"
        title={
          currentSpace
            ? `${currentSpace.name} • ${formatCount(currentSpace.entityCount)} ${pick(lang, 'عنصر', 'entities')}`
            : pick(lang, 'اختيار المساحة أو الليأوت', 'Select space or layout')
        }
        className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-sm font-label text-label-md transition-colors ${
          open
            ? 'bg-secondary text-on-secondary'
            : 'bg-secondary/15 text-secondary hover:bg-secondary/25'
        }`}
      >
        <Icon
          name={currentSpace?.paper ? 'description' : 'view_in_ar'}
          className="text-label-lg shrink-0"
        />
        <span className="max-w-[140px] truncate" dir="auto">
          {currentSpace?.name ?? activeSpace}
        </span>
        <span
          className={`font-mono text-[11px] px-1.5 py-0.5 rounded-sm tnum shrink-0 ${
            open
              ? 'bg-on-secondary/15 text-on-secondary'
              : 'bg-surface-container text-on-surface-variant border border-outline/60'
          }`}
          dir="ltr"
        >
          {positionBadge}
        </span>
        <Icon
          name="expand_more"
          className={`text-label-lg shrink-0 transition-transform ${open ? 'rotate-180' : ''}`}
        />
      </button>

      {spaces.length > 1 ? (
        <button
          type="button"
          onClick={() => stepSpace(1)}
          title={pick(lang, 'المساحة / الليأوت التالي', 'Next space / layout')}
          aria-label={pick(lang, 'المساحة / الليأوت التالي', 'Next space / layout')}
          className="inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:text-secondary hover:bg-surface-container-high transition-colors"
        >
          <Icon name="chevron_right" className="text-title-md rtl:rotate-180" />
        </button>
      ) : null}

      {open ? (
        <div
          role="listbox"
          aria-label={pick(lang, 'قائمة المساحات والليأوتس', 'Spaces and layouts list')}
          className="absolute top-full mt-1.5 start-0 z-50 w-[340px] max-w-[calc(100vw-2rem)] rounded-md bg-surface-container border border-secondary/60 shadow-2xl overflow-hidden flex flex-col animate-surface-enter"
        >
          {/* Search / filter bar */}
          <div className="p-2 bg-surface-container-low border-b border-outline shrink-0">
            <label className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-sm bg-surface border border-outline focus-within:border-secondary">
              <Icon name="search" className="text-label-lg text-on-surface-variant shrink-0" />
              <input
                ref={searchInputRef}
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={pick(lang, 'ابحث في الليأوتس…', 'Filter layouts…')}
                aria-label={pick(lang, 'تصفية الليأوتس', 'Filter layouts')}
                className="w-full min-w-0 bg-transparent outline-none font-body text-body-md text-on-surface placeholder:text-on-surface-variant/60"
                dir="auto"
              />
              {query ? (
                <button
                  type="button"
                  onClick={() => setQuery('')}
                  aria-label={pick(lang, 'مسح التصفية', 'Clear filter')}
                  className="text-on-surface-variant hover:text-on-surface shrink-0"
                >
                  <Icon name="close" className="text-label-lg" />
                </button>
              ) : null}
            </label>
          </div>

          {/* Scrollable spaces & layouts list */}
          <div
            ref={listRef}
            className="max-h-[380px] overflow-y-auto p-1.5 flex flex-col gap-1"
          >
            {/* Model Space section */}
            {filteredModels.length > 0 ? (
              <div className="flex flex-col gap-0.5">
                <div className="px-2 py-1 flex items-center justify-between text-on-surface-variant">
                  <span className="font-label text-label-sm">
                    {pick(lang, 'مساحة النموذج', 'Model Space')}
                  </span>
                </div>
                {filteredModels.map((sp, i) => {
                  const flatIndex = i;
                  const active = sp.name === activeSpace;
                  const highlighted = flatIndex === highlightIdx;
                  return (
                    <button
                      key={sp.name}
                      type="button"
                      role="option"
                      aria-selected={active}
                      data-space-idx={flatIndex}
                      onMouseEnter={() => setHighlightIdx(flatIndex)}
                      onClick={() => selectAndClose(sp.name)}
                      title={sp.name}
                      className={`w-full flex items-center justify-between gap-2 px-2.5 py-2 rounded-sm border text-start transition-colors ${
                        active
                          ? 'bg-secondary-container/60 border-secondary text-on-surface'
                          : highlighted
                            ? 'bg-surface-container-high border-outline text-on-surface'
                            : 'bg-transparent border-transparent text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface'
                      }`}
                    >
                      <span className="flex items-center gap-2 min-w-0">
                        <Icon
                          name="view_in_ar"
                          className={`text-title-md shrink-0 ${active ? 'text-secondary' : 'text-primary'}`}
                        />
                        <span className="font-label text-label-md truncate" dir="auto">
                          {sp.name}
                        </span>
                        <span
                          className="font-mono text-[10px] px-1.5 py-0.5 rounded-sm bg-primary/15 text-primary shrink-0"
                          dir="ltr"
                        >
                          MODEL
                        </span>
                      </span>
                      <span className="flex items-center gap-1.5 shrink-0">
                        <span className="font-mono text-mono-sm text-on-surface-variant tnum" dir="ltr">
                          {formatCount(sp.entityCount)}
                        </span>
                        {active ? (
                          <Icon name="check" className="text-label-lg text-secondary shrink-0" />
                        ) : null}
                      </span>
                    </button>
                  );
                })}
              </div>
            ) : null}

            {/* Divider */}
            {filteredModels.length > 0 ? (
              <div className="h-px bg-outline/70 my-0.5 shrink-0" aria-hidden="true" />
            ) : null}

            {/* Paper Space Layouts section */}
            <div className="flex flex-col gap-0.5">
              <div className="px-2 py-1 flex items-center justify-between text-on-surface-variant">
                <span className="font-label text-label-sm">
                  {pick(
                    lang,
                    `الليأوتس · ${paperSpaces.length}`,
                    `Layouts · ${paperSpaces.length}`,
                  )}
                </span>
                {trimmedQuery && paperSpaces.length > 0 ? (
                  <span className="font-mono text-[11px] tnum" dir="ltr">
                    {filteredPapers.length}/{paperSpaces.length}
                  </span>
                ) : null}
              </div>

              {paperSpaces.length === 0 ? (
                <div className="px-3 py-3 rounded-sm bg-surface-container-low border border-dashed border-outline text-center font-body text-body-sm text-on-surface-variant">
                  {pick(
                    lang,
                    'لا توجد مخططات ورقية (ليأوتس) في هذه اللوحة',
                    'No paper-space layouts in this drawing',
                  )}
                </div>
              ) : filteredPapers.length === 0 ? (
                <div className="px-3 py-3 text-center font-body text-body-sm text-on-surface-variant">
                  {pick(lang, 'لا توجد ليأوتس مطابقة للبحث.', 'No layouts match your filter.')}
                </div>
              ) : (
                filteredPapers.map((sp, i) => {
                  const flatIndex = filteredModels.length + i;
                  const active = sp.name === activeSpace;
                  const highlighted = flatIndex === highlightIdx;
                  const sheetNum = String(paperIndexMap.get(sp.name) ?? i + 1).padStart(2, '0');
                  const vpCount = viewportCountOf(sp);
                  return (
                    <button
                      key={sp.name}
                      type="button"
                      role="option"
                      aria-selected={active}
                      data-space-idx={flatIndex}
                      onMouseEnter={() => setHighlightIdx(flatIndex)}
                      onClick={() => selectAndClose(sp.name)}
                      title={sp.name}
                      className={`w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-sm border text-start transition-colors ${
                        active
                          ? 'bg-secondary-container/60 border-secondary text-on-surface'
                          : highlighted
                            ? 'bg-surface-container-high border-outline text-on-surface'
                            : 'bg-transparent border-transparent text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface'
                      }`}
                    >
                      <span className="flex items-center gap-2 min-w-0">
                        <span
                          className="font-mono text-[11px] text-on-surface-variant/80 w-5 text-center shrink-0 tnum"
                          dir="ltr"
                        >
                          {sheetNum}
                        </span>
                        <Icon
                          name="description"
                          className={`text-label-lg shrink-0 ${active ? 'text-secondary' : 'text-on-surface-variant'}`}
                        />
                        <span className="font-label text-label-md truncate" dir="auto">
                          {sp.name}
                        </span>
                      </span>
                      <span className="flex items-center gap-1.5 shrink-0">
                        {vpCount > 0 ? (
                          <span
                            className="font-mono text-[10px] px-1 py-0.5 rounded-sm bg-surface-container-low border border-outline text-secondary tnum"
                            dir="ltr"
                            title={pick(lang, `${vpCount} نافذة عرض`, `${vpCount} viewport(s)`)}
                          >
                            {vpCount} VP
                          </span>
                        ) : null}
                        <span className="font-mono text-mono-sm text-on-surface-variant tnum" dir="ltr">
                          {formatCount(sp.entityCount)}
                        </span>
                        {active ? (
                          <Icon name="check" className="text-label-lg text-secondary shrink-0" />
                        ) : null}
                      </span>
                    </button>
                  );
                })
              )}
            </div>
          </div>

          {/* Footer hint */}
          <div className="px-2.5 py-1.5 bg-surface-container-low border-t border-outline flex items-center justify-between gap-2 text-on-surface-variant shrink-0">
            <span className="font-label text-label-sm">
              {pick(
                lang,
                `إجمالي المساحات: ${spaces.length}`,
                `Total spaces: ${spaces.length}`,
              )}
            </span>
            <span className="font-mono text-[11px]" dir="ltr">
              ↑↓ Enter · Esc
            </span>
          </div>
        </div>
      ) : null}
    </div>
  );
}
