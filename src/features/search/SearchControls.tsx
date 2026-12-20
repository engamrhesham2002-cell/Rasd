// Instant Search control panel (Stitch Omarchy tiled look): title strip with
// Saved Searches / History / Save, 100ms-debounced query input with live
// spinner, 5 Search-By pills, unified file-type pills + "أخرى ▾" dropdown with
// a custom extension field, and a live metadata strip.

import { useState, type RefObject } from 'react';
import { Icon } from '../../components/Icon';
import { formatInt, formatStampDate, formatStampDateTime } from '../../lib/format';
import { pick } from '../../lib/i18n';
import type {
  Lang,
  SavedSearch,
  SearchHistoryItem,
  SearchMode,
  SearchResponse,
} from '../../lib/types';
import {
  FILE_TYPE_PILLS,
  OTHER_EXT_PRESETS,
  SEARCH_MODES,
  type FileTypePill,
} from './searchMeta';

export interface SearchControlsProps {
  lang: Lang;
  project: string;
  query: string;
  mode: SearchMode;
  fileType: FileTypePill;
  otherExt: string | null;
  res: SearchResponse | null;
  loading: boolean;
  saved: SavedSearch[];
  historyItems: SearchHistoryItem[];
  savedOpen: boolean;
  histOpen: boolean;
  otherOpen: boolean;
  inputRef: RefObject<HTMLInputElement | null>;
  onQueryChange: (v: string) => void;
  onModeChange: (m: SearchMode) => void;
  onFileType: (t: FileTypePill) => void;
  onPickExt: (ext: string) => void;
  onImmediateSearch: () => void;
  onToggleSaved: () => void;
  onToggleHist: () => void;
  onToggleOther: (open: boolean) => void;
  onLoadSaved: (s: SavedSearch) => void;
  onDeleteSaved: (s: SavedSearch) => void;
  onSaveCurrent: () => void;
  onLoadHistory: (h: SearchHistoryItem) => void;
  onClearHistory: () => void;
}

function modeLabel(mode: string, lang: Lang): string {
  const found = SEARCH_MODES.find((m) => m.id === mode);
  if (!found) return mode;
  return pick(lang, found.ar, found.en);
}

export function SearchControls({
  lang,
  project,
  query,
  mode,
  fileType,
  otherExt,
  res,
  loading,
  saved,
  historyItems,
  savedOpen,
  histOpen,
  otherOpen,
  inputRef,
  onQueryChange,
  onModeChange,
  onFileType,
  onPickExt,
  onImmediateSearch,
  onToggleSaved,
  onToggleHist,
  onToggleOther,
  onLoadSaved,
  onDeleteSaved,
  onSaveCurrent,
  onLoadHistory,
  onClearHistory,
}: SearchControlsProps) {
  const [customExt, setCustomExt] = useState('');
  const activeMode = SEARCH_MODES.find((m) => m.id === mode) ?? SEARCH_MODES[0];

  const menuBtn =
    'inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high hover:border-secondary font-label text-label-sm transition-colors whitespace-nowrap disabled:opacity-40 disabled:cursor-not-allowed';

  const modePill = (active: boolean): string =>
    `inline-flex items-center gap-1 px-2.5 py-1.5 rounded-full border font-label text-label-md transition-colors whitespace-nowrap ${
      active
        ? 'bg-primary-container text-on-primary-container border-primary'
        : 'bg-surface-container border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
    }`;

  const typePill = (active: boolean): string =>
    `inline-flex items-center gap-1 px-2 py-0.5 rounded-full border font-label text-label-sm transition-colors whitespace-nowrap ${
      active
        ? 'bg-secondary-container text-on-secondary-container border-secondary'
        : 'bg-surface-container border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
    }`;

  const modeHints: Record<SearchMode, { ar: string; en: string }> = {
    all: { ar: activeMode.hintAr, en: activeMode.hintEn },
    name: { ar: activeMode.hintAr, en: activeMode.hintEn },
    path: { ar: activeMode.hintAr, en: activeMode.hintEn },
    ext: { ar: activeMode.hintAr, en: activeMode.hintEn },
    tag: { ar: activeMode.hintAr, en: activeMode.hintEn },
  };

  const metaLeft = res
    ? `${formatInt(res.total)} ${pick(lang, 'نتيجة', 'results')} · ${res.elapsedMs.toFixed(1)} ms · ${modeLabel(res.mode, lang)}${
        res.truncated ? ` · ${pick(lang, 'مقتطعة', 'truncated')}` : ''
      }${res.tokens.length > 0 ? ` · ${res.tokens.map((t) => `“${t}”`).join(' + ')}` : ''}`
    : loading
      ? pick(lang, 'جارٍ البحث…', 'Searching…')
      : pick(lang, 'جاهز للبحث الفوري', 'Ready for instant search');

  return (
    <section className="rounded-md bg-surface-container border border-secondary overflow-hidden shrink-0 flex flex-col">
      {/* Title strip */}
      <div className="px-gutter-md py-gutter-xs bg-surface-container-low border-b border-outline flex flex-wrap items-center justify-between gap-gutter-sm">
        <div className="flex items-center gap-gutter-xs min-w-0">
          <span className="w-2.5 h-2.5 rounded-full bg-secondary shrink-0" aria-hidden="true" />
          <span className="font-mono text-mono-sm text-secondary shrink-0" dir="ltr">
            search --instant
          </span>
          <span className="font-headline text-headline-md text-on-surface whitespace-nowrap">
            {pick(lang, 'البحث الفوري', 'Instant Search')}
          </span>
          <span
            className="font-mono text-mono-sm px-2 py-0.5 rounded-sm bg-secondary-container text-on-secondary-container truncate max-w-[16rem]"
            dir="ltr"
            title={project}
          >
            {project}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {/* Saved searches */}
          <div className="relative">
            <button
              type="button"
              className={menuBtn}
              aria-expanded={savedOpen}
              title={pick(lang, 'عمليات البحث المحفوظة', 'Saved searches')}
              onClick={onToggleSaved}
            >
              <Icon name="bookmarks" className="text-label-lg text-secondary" />
              <span>{pick(lang, 'المحفوظة', 'Saved')}</span>
              {saved.length > 0 ? (
                <span className="font-mono text-[10px] px-1 rounded-full bg-secondary-container text-on-secondary-container" dir="ltr">
                  {saved.length}
                </span>
              ) : null}
            </button>
            {savedOpen ? (
              <>
                <div className="fixed inset-0 z-10" onClick={onToggleSaved} />
                <div className="absolute end-0 top-full mt-1 z-20 w-80 max-h-80 overflow-auto rounded-md bg-surface-container border border-secondary shadow-2xl p-1 flex flex-col gap-0.5">
                  <div className="px-gutter-sm py-1 font-label text-label-sm text-on-surface-variant">
                    {pick(lang, 'عمليات البحث المحفوظة', 'Saved searches')}
                  </div>
                  {saved.length === 0 ? (
                    <div className="px-gutter-sm py-gutter-md font-body text-body-md text-on-surface-variant text-center">
                      {pick(lang, 'لا توجد عمليات بحث محفوظة بعد.', 'No saved searches yet.')}
                    </div>
                  ) : (
                    saved.map((s) => (
                      <div
                        key={`${s.mode}:${s.query}`}
                        className="flex items-center gap-1 rounded-sm hover:bg-surface-container-high transition-colors"
                      >
                        <button
                          type="button"
                          className="flex-1 min-w-0 flex flex-col items-start px-2 py-1 text-start"
                          onClick={() => onLoadSaved(s)}
                        >
                          <span className="font-body text-body-md text-on-surface truncate w-full" dir="auto">
                            {s.query}
                          </span>
                          <span className="font-mono text-[10px] text-on-surface-variant" dir="ltr">
                            {modeLabel(s.mode, lang)} · {formatStampDate(s.created)}
                          </span>
                        </button>
                        <button
                          type="button"
                          aria-label={pick(lang, `حذف «${s.query}»`, `Delete "${s.query}"`)}
                          title={pick(lang, 'حذف', 'Delete')}
                          className="inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:text-error shrink-0"
                          onClick={() => onDeleteSaved(s)}
                        >
                          <Icon name="delete" className="text-label-lg" />
                        </button>
                      </div>
                    ))
                  )}
                </div>
              </>
            ) : null}
          </div>

          {/* History */}
          <div className="relative">
            <button
              type="button"
              className={menuBtn}
              aria-expanded={histOpen}
              title={pick(lang, 'سجل البحث (آخر 20)', 'Search history (last 20)')}
              onClick={onToggleHist}
            >
              <Icon name="history" className="text-label-lg text-secondary" />
              <span>{pick(lang, 'السجل', 'History')}</span>
            </button>
            {histOpen ? (
              <>
                <div className="fixed inset-0 z-10" onClick={onToggleHist} />
                <div className="absolute end-0 top-full mt-1 z-20 w-80 max-h-80 overflow-auto rounded-md bg-surface-container border border-secondary shadow-2xl p-1 flex flex-col gap-0.5">
                  <div className="flex items-center justify-between px-gutter-sm py-1">
                    <span className="font-label text-label-sm text-on-surface-variant">
                      {pick(lang, 'آخر عمليات البحث', 'Recent searches')}
                    </span>
                    {historyItems.length > 0 ? (
                      <button
                        type="button"
                        className="font-label text-label-sm text-error hover:underline"
                        onClick={onClearHistory}
                      >
                        {pick(lang, 'مسح الكل', 'Clear all')}
                      </button>
                    ) : null}
                  </div>
                  {historyItems.length === 0 ? (
                    <div className="px-gutter-sm py-gutter-md font-body text-body-md text-on-surface-variant text-center">
                      {pick(lang, 'سجل البحث فارغ.', 'Search history is empty.')}
                    </div>
                  ) : (
                    historyItems.map((h, i) => (
                      <button
                        key={`${h.mode}:${h.query}:${i}`}
                        type="button"
                        className="flex items-center justify-between gap-gutter-sm px-2 py-1 rounded-sm hover:bg-surface-container-high text-start transition-colors"
                        onClick={() => onLoadHistory(h)}
                      >
                        <span className="font-body text-body-md text-on-surface truncate min-w-0" dir="auto">
                          {h.query}
                        </span>
                        <span className="font-mono text-[10px] text-on-surface-variant shrink-0" dir="ltr">
                          {modeLabel(h.mode, lang)} · {formatStampDateTime(h.searchedAt)}
                        </span>
                      </button>
                    ))
                  )}
                </div>
              </>
            ) : null}
          </div>

          {/* Save current */}
          <button
            type="button"
            className={`${menuBtn} !bg-primary !text-on-primary !border-primary hover:!bg-primary-container hover:!text-on-primary-container`}
            disabled={!query.trim()}
            title={pick(lang, 'حفظ البحث الحالي', 'Save current search')}
            onClick={onSaveCurrent}
          >
            <Icon name="bookmark_add" className="text-label-lg" />
            <span>{pick(lang, 'حفظ البحث', 'Save Search')}</span>
          </button>
        </div>
      </div>

      {/* Search row */}
      <div className="p-gutter-md flex flex-col gap-gutter-sm">
        <div className="flex flex-wrap items-center gap-gutter-sm">
          <div className="relative flex-1 min-w-[240px] flex items-center">
            <Icon
              name="search"
              className="absolute start-3 text-title-md text-secondary pointer-events-none"
            />
            <input
              ref={inputRef}
              type="text"
              value={query}
              onChange={(e) => onQueryChange(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  e.stopPropagation();
                  onImmediateSearch();
                }
              }}
              placeholder={pick(lang, modeHints[mode].ar, modeHints[mode].en)}
              aria-label={pick(lang, 'البحث الفوري', 'Instant search')}
              spellCheck={false}
              autoComplete="off"
              className="w-full h-11 ps-10 pe-10 rounded-md bg-surface border border-outline focus:border-secondary text-on-surface font-body text-title-md placeholder:text-on-surface-variant/55 focus:outline-none"
            />
            {loading ? (
              <span className="absolute end-9 w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin pointer-events-none" />
            ) : null}
            {query ? (
              <button
                type="button"
                aria-label={pick(lang, 'مسح البحث', 'Clear search')}
                title={pick(lang, 'مسح (Esc)', 'Clear (Esc)')}
                className="absolute end-2.5 inline-flex items-center justify-center w-6 h-6 rounded-full text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high transition-colors"
                onClick={() => onQueryChange('')}
              >
                <Icon name="close" className="text-label-lg" />
              </button>
            ) : null}
          </div>

          {/* Search-By pills (5 modes) */}
          <div
            className="flex flex-wrap items-center gap-1.5"
            role="group"
            aria-label={pick(lang, 'البحث حسب', 'Search by')}
          >
            <span className="font-label text-label-sm text-on-surface-variant me-0.5">
              {pick(lang, 'ابحث حسب:', 'Search by:')}
            </span>
            {SEARCH_MODES.map((m) => (
              <button
                key={m.id}
                type="button"
                aria-pressed={mode === m.id}
                title={pick(lang, m.hintAr, m.hintEn)}
                className={modePill(mode === m.id)}
                onClick={() => onModeChange(m.id)}
              >
                <Icon name={m.icon} className="text-[16px]" />
                <span>{pick(lang, m.ar, m.en)}</span>
              </button>
            ))}
          </div>
        </div>

        {/* Unified file-type pills + أخرى ▾ */}
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="font-label text-label-sm text-on-surface-variant me-0.5">
            {pick(lang, 'نوع الملف:', 'File type:')}
          </span>
          {FILE_TYPE_PILLS.map((p) => (
            <button
              key={p.id}
              type="button"
              aria-pressed={fileType === p.id}
              className={typePill(fileType === p.id)}
              onClick={() => {
                onFileType(p.id);
                onToggleOther(false);
              }}
            >
              <Icon name={p.icon} className="text-[14px]" />
              <span>{pick(lang, p.ar, p.en)}</span>
            </button>
          ))}

          <div className="relative">
            <button
              type="button"
              aria-pressed={fileType === 'other'}
              aria-expanded={otherOpen}
              className={typePill(fileType === 'other')}
              title={pick(lang, 'امتدادات أخرى — اختر امتدادًا محددًا', 'Other extensions — pick a specific extension')}
              onClick={() => {
                onFileType('other');
                onToggleOther(!otherOpen);
              }}
            >
              <Icon name="more_horiz" className="text-[14px]" />
              <span>
                {pick(lang, 'أخرى', 'Other')}
                {otherExt ? `: ${otherExt}` : ''} ▾
              </span>
            </button>
            {otherOpen ? (
              <>
                <div className="fixed inset-0 z-10" onClick={() => onToggleOther(false)} />
                <div className="absolute start-0 top-full mt-1 z-20 w-72 rounded-md bg-surface-container border border-secondary shadow-2xl p-2 flex flex-col gap-gutter-sm">
                  <span className="font-label text-label-sm text-on-surface-variant">
                    {pick(lang, 'اختر امتدادًا من «أخرى»', 'Pick an extension in “Other”')}
                  </span>
                  <div className="flex flex-wrap gap-1">
                    {OTHER_EXT_PRESETS.map((ext) => (
                      <button
                        key={ext}
                        type="button"
                        className={`px-2 py-0.5 rounded-sm border font-mono text-mono-sm uppercase transition-colors ${
                          otherExt === ext
                            ? 'bg-primary-container text-on-primary-container border-primary'
                            : 'bg-surface border-outline text-on-surface-variant hover:text-on-surface hover:border-secondary'
                        }`}
                        dir="ltr"
                        onClick={() => onPickExt(ext)}
                      >
                        {ext}
                      </button>
                    ))}
                  </div>
                  <form
                    className="flex items-center gap-1"
                    onSubmit={(e) => {
                      e.preventDefault();
                      onPickExt(customExt);
                      setCustomExt('');
                    }}
                  >
                    <input
                      type="text"
                      value={customExt}
                      onChange={(e) => setCustomExt(e.target.value)}
                      placeholder={pick(lang, 'امتداد مخصص (مثال: edb)', 'Custom ext (e.g. edb)')}
                      aria-label={pick(lang, 'امتداد مخصص', 'Custom extension')}
                      spellCheck={false}
                      dir="ltr"
                      className="flex-1 min-w-0 h-7 px-2 rounded-sm bg-surface border border-outline text-on-surface font-mono text-mono-sm focus:border-secondary focus:outline-none"
                    />
                    <button
                      type="submit"
                      disabled={!customExt.trim()}
                      className="px-2 h-7 rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary font-label text-label-sm transition-colors disabled:opacity-40"
                    >
                      {pick(lang, 'تطبيق', 'Apply')}
                    </button>
                  </form>
                </div>
              </>
            ) : null}
          </div>
        </div>
      </div>

      {/* Live meta strip */}
      <div className="px-gutter-md py-1 bg-surface-container-low border-t border-outline flex flex-wrap items-center justify-between gap-gutter-sm font-mono text-mono-sm text-on-surface-variant shrink-0">
        <span className="truncate" dir="auto" title={metaLeft}>
          {metaLeft}
        </span>
        <span className="hidden lg:inline shrink-0" dir="ltr">
          CTRL+F FOCUS · ↑/↓ MOVE · ENTER OPEN · ESC BACK
        </span>
      </div>
    </section>
  );
}
