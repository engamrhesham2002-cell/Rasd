// Global modal: create or edit a bookmark (title, kind, target, icon, color, scope).
// When editing, also exposes Delete. Scope can be global (`__GLOBAL__`) or any project.

import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import type { BookmarkKind } from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { GLOBAL_SCOPE, useBookmarksStore } from '../../stores/bookmarksStore';
import { useProjectsStore } from '../../stores/projectsStore';
import { useTabsStore } from '../../stores/tabsStore';
import { Icon } from '../../components/Icon';
import { Modal } from '../../components/Modal';

const KIND_OPTIONS: ReadonlyArray<{ id: BookmarkKind; ar: string; en: string; icon: string }> = [
  { id: 'url', ar: 'رابط ويب', en: 'URL', icon: 'public' },
  { id: 'app', ar: 'تطبيق', en: 'Application', icon: 'apps' },
  { id: 'folder', ar: 'مجلد', en: 'Folder', icon: 'folder' },
];

const COLOR_OPTIONS: ReadonlyArray<{ id: string; ar: string; en: string; className: string }> = [
  { id: 'secondary', ar: 'سماوي', en: 'Cyan', className: 'text-secondary' },
  { id: 'primary', ar: 'أخضر', en: 'Emerald', className: 'text-primary' },
  { id: 'warning', ar: 'كهرماني', en: 'Amber', className: 'text-warning' },
  { id: 'error', ar: 'أحمر', en: 'Red', className: 'text-error' },
];

const ICON_PRESETS = [
  'bookmark',
  'public',
  'calendar_today',
  'lightbulb',
  'auto_awesome',
  'chat',
  'design_services',
  'mail',
  'folder',
  'terminal',
  'apps',
  'cloud',
] as const;

function deriveTitleFromPath(rawPath: string, kind: BookmarkKind): string {
  const trimmed = rawPath.trim().replace(/[\\/]+$/, '');
  if (!trimmed) return '';
  const base = trimmed.split(/[\\/]/).pop() ?? trimmed;
  if (kind === 'app') {
    const stem = base.replace(/\.(exe|lnk|bat|cmd|msi)$/i, '');
    return stem || base;
  }
  return base;
}

export function BookmarkEditorModal() {
  const lang = useAppStore((s) => s.lang);
  const bookmarkEditId = useAppStore((s) => s.bookmarkEditId);
  const closeBookmarkEditor = useAppStore((s) => s.closeBookmarkEditor);

  const bookmarks = useBookmarksStore((s) => s.bookmarks);
  const createBookmark = useBookmarksStore((s) => s.create);
  const updateBookmark = useBookmarksStore((s) => s.update);
  const removeBookmark = useBookmarksStore((s) => s.remove);
  const projects = useProjectsStore((s) => s.projects);

  const existing = bookmarkEditId ? bookmarks.find((b) => b.id === bookmarkEditId) ?? null : null;
  const isEdit = Boolean(existing);

  const defaultScope = useMemo(() => {
    const tabsState = useTabsStore.getState();
    const ws = useAppStore.getState().activeWs;
    const list = tabsState.tabs[ws];
    const active = list.find((t) => t.id === tabsState.activeTabs[ws]);
    return active?.kind === 'project' && active.project ? active.project : GLOBAL_SCOPE;
  }, []);

  const [title, setTitle] = useState(existing?.title ?? '');
  const [kind, setKind] = useState<BookmarkKind>((existing?.kind as BookmarkKind) ?? 'url');
  const [target, setTarget] = useState(existing?.target ?? '');
  const [icon, setIcon] = useState(existing?.icon ?? 'bookmark');
  const [color, setColor] = useState(existing?.color ?? 'secondary');
  const [scope, setScope] = useState(existing?.scope ?? defaultScope);
  const [busy, setBusy] = useState(false);
  const [picking, setPicking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Reset fields whenever the modal switches target (e.g. new -> edit).
  useEffect(() => {
    setTitle(existing?.title ?? '');
    setKind((existing?.kind as BookmarkKind) ?? 'url');
    setTarget(existing?.target ?? '');
    setIcon(existing?.icon ?? 'bookmark');
    setColor(existing?.color ?? 'secondary');
    setScope(existing?.scope ?? defaultScope);
    setError(null);
  }, [existing, defaultScope]);

  const scopeOptions = useMemo(() => {
    const opts: Array<{ value: string; label: string }> = [
      { value: GLOBAL_SCOPE, label: pick(lang, 'عام (كل المشاريع)', 'Global (all projects)') },
    ];
    for (const p of projects) opts.push({ value: p.project, label: `${pick(lang, 'مشروع', 'Project')}: ${p.project}` });
    if (scope !== GLOBAL_SCOPE && !opts.some((o) => o.value === scope)) {
      opts.push({ value: scope, label: `${pick(lang, 'مشروع', 'Project')}: ${scope}` });
    }
    return opts;
  }, [lang, projects, scope]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const t = title.trim();
    const tg = target.trim();
    if (!t) {
      setError(pick(lang, 'أدخل عنوان الإشارة', 'Enter a bookmark title'));
      return;
    }
    if (!tg) {
      setError(pick(lang, 'أدخل الرابط أو المسار الهدف', 'Enter the target URL or path'));
      return;
    }
    setBusy(true);
    setError(null);
    if (existing) {
      const updated = await updateBookmark(existing.id, {
        title: t,
        kind,
        target: tg,
        icon: icon.trim() || null,
        color,
        scope,
      });
      setBusy(false);
      if (!updated) {
        setError(pick(lang, 'تعذّر تحديث الإشارة', 'Could not update the bookmark'));
        return;
      }
    } else {
      const created = await createBookmark({
        title: t,
        kind,
        target: tg,
        icon: icon.trim() || null,
        color,
        scope,
      });
      setBusy(false);
      if (!created) {
        setError(pick(lang, 'تعذّر إضافة الإشارة', 'Could not create the bookmark'));
        return;
      }
    }
    closeBookmarkEditor();
  };

  const handleDelete = async () => {
    if (!existing || busy) return;
    setBusy(true);
    const ok = await removeBookmark(existing.id);
    setBusy(false);
    if (ok) closeBookmarkEditor();
    else setError(pick(lang, 'تعذّر حذف الإشارة', 'Could not delete the bookmark'));
  };

  const browseTarget = async () => {
    if (busy || picking || kind === 'url') return;
    setPicking(true);
    setError(null);
    try {
      const picked =
        kind === 'app'
          ? await bridge.platform.pickFile(
              pick(lang, 'اختر التطبيق', 'Select Application'),
              pick(lang, 'التطبيقات', 'Applications'),
              'exe;lnk;bat;cmd;msi',
            )
          : await bridge.platform.pickFolder(
              pick(lang, 'اختر المجلد', 'Select Folder'),
              target.trim() || null,
            );
      if (picked) {
        setTarget(picked);
        if (!title.trim()) {
          const suggested = deriveTitleFromPath(picked, kind);
          if (suggested) setTitle(suggested);
        }
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setPicking(false);
    }
  };

  const targetPlaceholder =
    kind === 'url'
      ? 'https://example.com'
      : kind === 'folder'
        ? pick(lang, 'C:\\Projects\\Drawings أو مسار مجلد', 'C:\\Projects\\Drawings or a folder path')
        : pick(lang, 'acad.exe أو C:\\Program Files\\App\\app.exe', 'acad.exe or C:\\Program Files\\App\\app.exe');

  return (
    <Modal
      title={isEdit ? pick(lang, 'تعديل الإشارة', 'Edit Bookmark') : pick(lang, '+ إضافة إشارة', '+ Add Bookmark')}
      subtitle={isEdit ? `bookmark --edit ${existing?.id ?? ''}` : 'bookmark --create'}
      icon="bookmark"
      iconClass="text-warning"
      onClose={closeBookmarkEditor}
      maxWidthClass="max-w-xl"
      footer={
        <>
          {isEdit ? (
            <button
              type="button"
              onClick={() => void handleDelete()}
              disabled={busy}
              className="me-auto inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm border border-error text-error hover:bg-error-container hover:text-on-error-container font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
            >
              <Icon name="delete" className="text-label-lg" />
              <span>{pick(lang, 'حذف الإشارة', 'Delete bookmark')}</span>
            </button>
          ) : null}
          <button
            type="button"
            onClick={closeBookmarkEditor}
            disabled={busy}
            className="px-gutter-md py-gutter-xs rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-outline-variant font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
          >
            {pick(lang, 'إلغاء', 'Cancel')}
          </button>
          <button
            type="submit"
            form="bookmark-editor-form"
            disabled={busy}
            className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-xs rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
          >
            <Icon name={busy ? 'hourglass_top' : 'save'} className="text-label-lg" />
            <span>{busy ? pick(lang, 'جارٍ الحفظ...', 'Saving...') : pick(lang, 'حفظ', 'Save')}</span>
          </button>
        </>
      }
    >
      <form id="bookmark-editor-form" onSubmit={(e) => void submit(e)} className="flex flex-col gap-gutter-md">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-gutter-md">
          <div className="flex flex-col gap-gutter-xs sm:col-span-2">
            <label htmlFor="bm-title" className="font-label text-label-md text-on-surface">
              {pick(lang, 'العنوان', 'Title')}
            </label>
            <input
              id="bm-title"
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder={pick(lang, 'Google Calendar', 'Google Calendar')}
              dir="auto"
              autoComplete="off"
              className="w-full rounded bg-surface border border-outline px-gutter-md py-gutter-xs font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none"
            />
          </div>

          <div className="flex flex-col gap-gutter-xs sm:col-span-2">
            <label htmlFor="bm-target" className="font-label text-label-md text-on-surface">
              {pick(lang, 'الهدف (رابط / مسار)', 'Target (URL / path)')}
            </label>
            <div className="flex items-stretch gap-gutter-sm">
              <input
                id="bm-target"
                type="text"
                value={target}
                onChange={(e) => setTarget(e.target.value)}
                placeholder={targetPlaceholder}
                dir="ltr"
                autoComplete="off"
                spellCheck={false}
                disabled={busy || picking}
                className="flex-1 min-w-0 rounded bg-surface border border-outline px-gutter-md py-gutter-xs font-mono text-mono-md text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none disabled:opacity-60"
              />
              {kind === 'app' || kind === 'folder' ? (
                <button
                  type="button"
                  onClick={() => void browseTarget()}
                  disabled={busy || picking}
                  title={
                    kind === 'app'
                      ? pick(lang, 'استعراض لاختيار تطبيق', 'Browse for an application')
                      : pick(lang, 'استعراض لاختيار مجلد', 'Browse for a folder')
                  }
                  className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-surface-container-high border border-outline text-on-surface hover:border-secondary font-label text-label-md transition-colors duration-state-change shrink-0 cursor-pointer disabled:opacity-50"
                >
                  <Icon
                    name={picking ? 'hourglass_top' : kind === 'app' ? 'apps' : 'folder_open'}
                    className="text-label-lg text-secondary"
                  />
                  <span>{pick(lang, 'استعراض', 'Browse')}</span>
                </button>
              ) : null}
            </div>
          </div>

          <div className="flex flex-col gap-gutter-xs">
            <span className="font-label text-label-md text-on-surface">{pick(lang, 'النوع', 'Kind')}</span>
            <div className="flex items-center gap-gutter-xs">
              {KIND_OPTIONS.map((k) => {
                const active = kind === k.id;
                return (
                  <button
                    key={k.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setKind(k.id)}
                    className={`flex-1 inline-flex items-center justify-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm border font-label text-label-sm transition-colors duration-state-change cursor-pointer ${
                      active
                        ? 'bg-primary text-on-primary border-primary'
                        : 'bg-surface border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
                    }`}
                  >
                    <Icon name={k.icon} className="text-label-md" />
                    <span>{pick(lang, k.ar, k.en)}</span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex flex-col gap-gutter-xs">
            <label htmlFor="bm-scope" className="font-label text-label-md text-on-surface">
              {pick(lang, 'النطاق', 'Scope')}
            </label>
            <select
              id="bm-scope"
              value={scope}
              onChange={(e) => setScope(e.target.value)}
              className="w-full rounded bg-surface border border-outline px-gutter-md py-gutter-xs font-body text-body-md text-on-surface focus:border-secondary focus:outline-none"
            >
              {scopeOptions.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-col gap-gutter-xs">
            <span className="font-label text-label-md text-on-surface">{pick(lang, 'اللون', 'Color')}</span>
            <div className="flex items-center gap-gutter-xs">
              {COLOR_OPTIONS.map((c) => {
                const active = color === c.id;
                return (
                  <button
                    key={c.id}
                    type="button"
                    aria-pressed={active}
                    title={pick(lang, c.ar, c.en)}
                    onClick={() => setColor(c.id)}
                    className={`flex-1 inline-flex items-center justify-center py-gutter-xs rounded-sm border transition-colors duration-state-change cursor-pointer ${
                      active ? 'border-secondary bg-surface-container-high' : 'border-outline bg-surface hover:border-outline-variant'
                    }`}
                  >
                    <Icon name="circle" filled className={`text-title-md ${c.className}`} />
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex flex-col gap-gutter-xs sm:col-span-2">
            <label htmlFor="bm-icon" className="font-label text-label-md text-on-surface">
              {pick(lang, 'أيقونة احتياطية (Material Symbols)', 'Fallback icon (Material Symbols)')}
            </label>
            <div className="flex flex-wrap items-center gap-gutter-xs">
              {ICON_PRESETS.map((name) => {
                const active = icon === name;
                return (
                  <button
                    key={name}
                    type="button"
                    title={name}
                    aria-pressed={active}
                    onClick={() => setIcon(name)}
                    className={`inline-flex items-center justify-center w-8 h-8 rounded-sm border transition-colors duration-state-change cursor-pointer ${
                      active
                        ? 'bg-primary text-on-primary border-primary'
                        : 'bg-surface border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
                    }`}
                  >
                    <Icon name={name} className="text-title-md" />
                  </button>
                );
              })}
              <input
                id="bm-icon"
                type="text"
                value={icon}
                onChange={(e) => setIcon(e.target.value)}
                dir="ltr"
                spellCheck={false}
                className="w-36 rounded bg-surface border border-outline px-gutter-sm py-gutter-xs font-mono text-mono-sm text-on-surface focus:border-secondary focus:outline-none"
              />
            </div>
          </div>
        </div>

        <p className="font-label text-label-sm text-on-surface-variant">
          {pick(
            lang,
            'الروابط والتطبيقات تحصل تلقائيًا على أيقونتها الأصلية المستخرجة من النظام أو الموقع (favicon) وتُخزَّن محليًا.',
            'URLs and apps automatically receive their native extracted icon or cached website favicon, stored locally.',
          )}
        </p>

        {error ? (
          <div className="p-gutter-sm rounded bg-error-container/40 border border-error text-on-error-container font-label text-label-sm flex items-start gap-gutter-sm" role="alert">
            <Icon name="error" className="text-title-md text-error shrink-0" />
            <span>{error}</span>
          </div>
        ) : null}
      </form>
    </Modal>
  );
}
