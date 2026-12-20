// Dialogs for the Related Files Dependency Tree: project-file picker (add
// node / add linked file / relocate missing), Edit Relation modal, new tree,
// Import JSON, and a generic confirm dialog. All visuals follow the Stitch
// reload modal language (surface-container cards, secondary borders).

import { useEffect, useMemo, useRef, useState } from 'react';
import { bridge } from '../../lib/bridge';
import { formatBytes } from '../../lib/format';
import { pick } from '../../lib/i18n';
import type { Lang, ProjectFileEntry } from '../../lib/types';
import { Icon } from '../../components/Icon';
import { Modal } from '../../components/Modal';
import { kindColor, kindIcon, normalizeSlashes } from './relationsLayout';

function errText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

// ---------------------------------------------------------------------------
// Project file picker
// ---------------------------------------------------------------------------

export interface FilePickerDialogProps {
  open: boolean;
  lang: Lang;
  title: string;
  subtitle?: string;
  icon?: string;
  files: ProjectFileEntry[];
  loading: boolean;
  busy?: boolean;
  /** Normalized rel paths already present in the tree (marked "in tree"). */
  existingRels?: string[];
  /** Hide files already present in the tree. */
  hideExisting?: boolean;
  emptyHint?: string;
  onPick: (file: ProjectFileEntry) => void;
  onClose: () => void;
}

export function FilePickerDialog({
  open,
  lang,
  title,
  subtitle,
  icon = 'folder_open',
  files,
  loading,
  busy = false,
  existingRels = [],
  hideExisting = false,
  emptyHint,
  onPick,
  onClose,
}: FilePickerDialogProps) {
  const [query, setQuery] = useState('');
  useEffect(() => {
    if (open) setQuery('');
  }, [open]);

  const existing = useMemo(
    () => new Set(existingRels.map((r) => normalizeSlashes(r).toLowerCase())),
    [existingRels],
  );

  const list = useMemo(() => {
    const q = query.trim().toLowerCase();
    return files.filter((f) => {
      const rel = normalizeSlashes(f.rel).toLowerCase();
      if (hideExisting && existing.has(rel)) return false;
      if (!q) return true;
      return rel.includes(q) || f.name.toLowerCase().includes(q);
    });
  }, [files, query, hideExisting, existing]);

  if (!open) return null;

  return (
    <Modal
      title={title}
      subtitle={subtitle}
      icon={icon}
      onClose={onClose}
      maxWidthClass="max-w-xl"
      iconClass="text-secondary"
      footer={
        <button
          type="button"
          onClick={onClose}
          className="px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-md"
        >
          {pick(lang, 'إغلاق', 'Close')}
        </button>
      }
    >
      <label className="relative flex items-center w-full rounded bg-surface border border-outline px-gutter-md py-gutter-xs gap-gutter-sm focus-within:border-secondary">
        <Icon name="search" className="text-label-lg text-secondary shrink-0" />
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={pick(lang, 'ابحث في ملفات المشروع…', 'Search project files…')}
          className="w-full min-w-0 bg-transparent border-0 p-0 font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:outline-none"
          aria-label={pick(lang, 'بحث في الملفات', 'Search files')}
        />
      </label>

      <div className="rounded-md border border-outline bg-surface overflow-y-auto max-h-[46vh]">
        {loading ? (
          <div className="py-8 flex items-center justify-center gap-gutter-sm font-body text-body-md text-on-surface-variant">
            <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
            {pick(lang, 'جارٍ تحميل ملفات المشروع…', 'Loading project files…')}
          </div>
        ) : list.length === 0 ? (
          <div className="py-8 px-gutter-md flex flex-col items-center gap-gutter-xs text-center">
            <Icon name="inventory_2" className="text-display-md text-on-surface-variant" />
            <span className="font-body text-body-md text-on-surface-variant">
              {emptyHint ?? pick(lang, 'لا توجد ملفات مطابقة.', 'No matching files.')}
            </span>
          </div>
        ) : (
          <ul className="divide-y divide-outline">
            {list.map((f) => {
              const rel = normalizeSlashes(f.rel);
              const inTree = existing.has(rel.toLowerCase());
              const color = kindColor(f.kind);
              return (
                <li key={rel}>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onPick(f)}
                    className="w-full px-gutter-md py-gutter-sm flex items-center gap-gutter-sm text-start hover:bg-surface-container-high disabled:opacity-50 transition-colors"
                  >
                    <span
                      className="w-8 h-8 rounded-sm flex items-center justify-center shrink-0"
                      style={{ backgroundColor: `${color}1f`, color }}
                    >
                      <Icon name={kindIcon(f.kind)} className="text-label-lg" />
                    </span>
                    <span className="min-w-0 flex-1 flex flex-col">
                      <span className="font-mono text-mono-sm text-on-surface truncate" dir="ltr">
                        {f.name}
                      </span>
                      <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr">
                        {rel}
                      </span>
                    </span>
                    <span className="shrink-0 flex flex-col items-end gap-0.5">
                      <span className="font-mono text-mono-sm text-on-surface-variant tabular-nums" dir="ltr">
                        {formatBytes(f.size)}
                      </span>
                      {inTree ? (
                        <span className="font-label text-label-sm text-primary">
                          {pick(lang, 'في الشجرة', 'in tree')}
                        </span>
                      ) : null}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
      <span className="font-mono text-mono-sm text-on-surface-variant tabular-nums">
        {list.length} {pick(lang, 'ملف', 'files')}
      </span>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Edit / create relation link modal
// ---------------------------------------------------------------------------

export interface RelationTypeOption {
  key: string;
  label: string;
  en: string;
  color: string;
}

export interface EdgeDialogProps {
  open: boolean;
  mode: 'add' | 'edit';
  lang: Lang;
  sourceName: string;
  targetName: string;
  options: RelationTypeOption[];
  initialTypeLabel: string;
  initialNote: string;
  busy: boolean;
  onSave: (data: { relationType: string; note: string; reverse: boolean }) => void;
  onDelete?: () => void;
  onClose: () => void;
}

export function EdgeDialog({
  open,
  mode,
  lang,
  sourceName,
  targetName,
  options,
  initialTypeLabel,
  initialNote,
  busy,
  onSave,
  onDelete,
  onClose,
}: EdgeDialogProps) {
  const [relationType, setRelationType] = useState('');
  const [note, setNote] = useState('');
  const [reverse, setReverse] = useState(false);

  useEffect(() => {
    if (!open) return;
    const match = options.find((o) => o.label === initialTypeLabel);
    setRelationType(match ? match.label : options[0]?.label ?? initialTypeLabel);
    setNote(initialNote);
    setReverse(false);
  }, [open, initialTypeLabel, initialNote, options]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[90] bg-surface/75 backdrop-blur-sm flex items-center justify-center p-gutter-lg"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !busy) onClose();
      }}
    >
      <section
        role="dialog"
        aria-modal="true"
        aria-label={pick(lang, 'تعديل الرابط بين العقدتين', 'Edit relation link')}
        className="w-full max-w-lg rounded-md bg-surface-container border border-secondary shadow-2xl overflow-hidden flex flex-col"
      >
        <div className="px-gutter-lg py-gutter-xs bg-surface-container-low border-b border-outline flex items-center justify-between">
          <div className="flex items-center gap-gutter-xs">
            <Icon name="link" className="text-title-md text-secondary" />
            <span className="font-headline text-title-md text-on-surface">
              {mode === 'add'
                ? pick(lang, 'إضافة رابط جديد بين العقدتين', 'Add relation link')
                : pick(lang, 'تعديل الرابط بين العقدتين', 'Edit relation link')}
            </span>
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={onClose}
            aria-label={pick(lang, 'إغلاق', 'Close')}
            className="w-7 h-7 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-error flex items-center justify-center disabled:opacity-50"
          >
            <Icon name="close" className="text-title-md" />
          </button>
        </div>

        <div className="p-gutter-lg flex flex-col gap-gutter-md">
          <div
            className="p-gutter-sm rounded bg-surface border border-outline flex items-center justify-between gap-gutter-sm"
            dir="ltr"
          >
            <span className="font-mono text-mono-sm text-secondary truncate min-w-0">{sourceName}</span>
            <Icon name="arrow_forward" className="text-title-md text-primary shrink-0" />
            <span className="font-mono text-mono-sm text-on-surface truncate min-w-0">{targetName}</span>
          </div>

          <div className="flex flex-col gap-gutter-xs">
            <label htmlFor="rel-type-select" className="font-label text-label-md text-on-surface">
              {pick(lang, 'نوع العلاقة', 'Relation Type')}
            </label>
            <select
              id="rel-type-select"
              value={relationType}
              onChange={(e) => setRelationType(e.target.value)}
              disabled={busy}
              className="w-full rounded bg-surface border border-outline px-gutter-md py-gutter-sm font-body text-body-md text-on-surface focus:border-secondary focus:outline-none"
            >
              {options.map((o) => (
                <option key={o.key} value={o.label}>
                  {pick(lang, o.label, o.en)}
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-col gap-gutter-xs">
            <label htmlFor="rel-note-input" className="font-label text-label-md text-on-surface">
              {pick(lang, 'ملاحظة', 'Note')}
            </label>
            <input
              id="rel-note-input"
              type="text"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              disabled={busy}
              placeholder={pick(lang, 'سبب الارتباط أو ملاحظة للمراجعة…', 'Why these files are linked…')}
              className="w-full rounded bg-surface border border-outline px-gutter-md py-gutter-sm font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none"
            />
          </div>

          {mode === 'edit' ? (
            <label className="inline-flex items-center gap-gutter-sm cursor-pointer">
              <input
                type="checkbox"
                checked={reverse}
                onChange={(e) => setReverse(e.target.checked)}
                disabled={busy}
                className="w-4 h-4 rounded-sm bg-surface border-outline-variant text-primary focus:ring-secondary"
              />
              <span className="font-label text-label-md text-warning">
                {pick(lang, 'عكس اتجاه السهم', 'Reverse Arrow Direction')}
              </span>
            </label>
          ) : null}

          <div className="pt-gutter-sm border-t border-outline flex items-center justify-between gap-gutter-sm">
            {mode === 'edit' && onDelete ? (
              <button
                type="button"
                disabled={busy}
                onClick={onDelete}
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline text-error hover:border-error font-label text-label-md disabled:opacity-50"
              >
                <Icon name="delete" className="text-label-lg" />
                <span>{pick(lang, 'حذف الرابط', 'Delete Link')}</span>
              </button>
            ) : (
              <span />
            )}
            <div className="flex items-center gap-gutter-sm">
              <button
                type="button"
                disabled={busy}
                onClick={onClose}
                className="px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-md disabled:opacity-50"
              >
                {pick(lang, 'إلغاء', 'Cancel')}
              </button>
              <button
                type="button"
                disabled={busy || !relationType}
                onClick={() => onSave({ relationType, note: note.trim(), reverse })}
                className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-xs rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md disabled:opacity-50"
              >
                <Icon name={busy ? 'progress_activity' : 'check'} className={`text-label-lg ${busy ? 'animate-spin' : ''}`} />
                <span>{pick(lang, 'حفظ', 'Save')}</span>
              </button>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}

// ---------------------------------------------------------------------------
// New tree modal
// ---------------------------------------------------------------------------

export interface NewTreeDialogProps {
  open: boolean;
  lang: Lang;
  busy: boolean;
  onSave: (name: string, description: string) => void;
  onClose: () => void;
}

export function NewTreeDialog({ open, lang, busy, onSave, onClose }: NewTreeDialogProps) {
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const nameRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    setName('');
    setDescription('');
    const t = window.setTimeout(() => nameRef.current?.focus(), 30);
    return () => window.clearTimeout(t);
  }, [open]);

  if (!open) return null;
  const canSave = name.trim().length > 0 && !busy;

  return (
    <Modal
      title={pick(lang, 'شجرة روابط جديدة', 'New relation tree')}
      subtitle="relations_create_tree"
      icon="account_tree"
      onClose={onClose}
      maxWidthClass="max-w-md"
      footer={
        <>
          <button
            type="button"
            disabled={busy}
            onClick={onClose}
            className="px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-md disabled:opacity-50"
          >
            {pick(lang, 'إلغاء', 'Cancel')}
          </button>
          <button
            type="button"
            disabled={!canSave}
            onClick={() => onSave(name.trim(), description.trim())}
            className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-xs rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md disabled:opacity-50"
          >
            <Icon name={busy ? 'progress_activity' : 'add'} className={`text-label-lg ${busy ? 'animate-spin' : ''}`} />
            <span>{pick(lang, 'إنشاء الشجرة', 'Create tree')}</span>
          </button>
        </>
      }
    >
      <div className="flex flex-col gap-gutter-xs">
        <label htmlFor="new-tree-name" className="font-label text-label-md text-on-surface">
          {pick(lang, 'اسم الشجرة', 'Tree name')}
        </label>
        <input
          id="new-tree-name"
          ref={nameRef}
          type="text"
          value={name}
          onChange={(e) => setName(e.target.value)}
          disabled={busy}
          placeholder={pick(lang, 'مثال: المحاور والأعمدة — برج النخيل', 'e.g. Axes & Columns — Palm Tower')}
          className="w-full rounded bg-surface border border-outline px-gutter-md py-gutter-sm font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none"
        />
      </div>
      <div className="flex flex-col gap-gutter-xs">
        <label htmlFor="new-tree-desc" className="font-label text-label-md text-on-surface">
          {pick(lang, 'الوصف (اختياري)', 'Description (optional)')}
        </label>
        <textarea
          id="new-tree-desc"
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          disabled={busy}
          rows={2}
          placeholder={pick(lang, 'وصف مختصر لعلاقات هذه الشجرة…', 'Short description of these links…')}
          className="w-full rounded bg-surface border border-outline px-gutter-md py-gutter-sm font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none resize-none"
        />
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Import JSON modal
// ---------------------------------------------------------------------------

export interface ImportJsonDialogProps {
  open: boolean;
  lang: Lang;
  onImport: (jsonText: string) => Promise<void>;
  onClose: () => void;
}

export function ImportJsonDialog({ open, lang, onImport, onClose }: ImportJsonDialogProps) {
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [pickBusy, setPickBusy] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setText('');
    setLocalError(null);
    setBusy(false);
    setPickBusy(false);
  }, [open]);

  if (!open) return null;

  const pickJsonFile = async () => {
    setLocalError(null);
    setPickBusy(true);
    try {
      const picked = await bridge.platform.pickFile(
        pick(lang, 'اختر ملف علاقات JSON', 'Choose a relations JSON file'),
        'JSON',
        'json',
      );
      if (!picked) return;
      const preview = await bridge.preview.text(picked, 2_000_000);
      setText(preview.content);
      if (preview.truncated) {
        setLocalError(pick(lang, 'الملف كبير جدًا وتم اقتطاعه.', 'The file is large and was truncated.'));
      }
    } catch (e) {
      setLocalError(errText(e));
    } finally {
      setPickBusy(false);
    }
  };

  const submit = async () => {
    if (!text.trim()) {
      setLocalError(pick(lang, 'الصق JSON الشجرة أو اختر ملفًا أولًا.', 'Paste tree JSON or choose a file first.'));
      return;
    }
    setLocalError(null);
    setBusy(true);
    try {
      await onImport(text);
    } catch (e) {
      setLocalError(errText(e));
      setBusy(false);
    }
  };

  return (
    <Modal
      title={pick(lang, 'استيراد شجرة علاقات (JSON)', 'Import relation trees (JSON)')}
      subtitle="relations_import_json"
      icon="upload_file"
      onClose={() => {
        if (!busy) onClose();
      }}
      maxWidthClass="max-w-xl"
      footer={
        <>
          <button
            type="button"
            disabled={busy || pickBusy}
            onClick={() => void pickJsonFile()}
            className="me-auto inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md disabled:opacity-50"
          >
            <Icon name={pickBusy ? 'progress_activity' : 'folder_open'} className={`text-label-lg text-secondary ${pickBusy ? 'animate-spin' : ''}`} />
            <span>{pick(lang, 'اختيار ملف JSON…', 'Choose JSON file…')}</span>
          </button>
          <button
            type="button"
            disabled={busy || pickBusy}
            onClick={onClose}
            className="px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-md disabled:opacity-50"
          >
            {pick(lang, 'إلغاء', 'Cancel')}
          </button>
          <button
            type="button"
            disabled={busy || pickBusy}
            onClick={() => void submit()}
            className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-xs rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md disabled:opacity-50"
          >
            <Icon name={busy ? 'progress_activity' : 'download'} className={`text-label-lg ${busy ? 'animate-spin' : ''}`} />
            <span>{pick(lang, 'استيراد إلى المشروع', 'Import into project')}</span>
          </button>
        </>
      }
    >
      <p className="font-body text-body-md text-on-surface-variant">
        {pick(
          lang,
          'يقبل مصفوفة أشجار أو كائنًا يحتوي trees أو شجرة واحدة. تُدمج الأشجار المستوردة في مشروع المشروع الحالي دون المساس بالشجرة المدمجة للقراءة فقط.',
          'Accepts an array of trees, an object with `trees`, or a single tree. Imported trees are added to this project; the merged read-only view is never modified.',
        )}
      </p>
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        disabled={busy}
        dir="ltr"
        rows={10}
        spellCheck={false}
        placeholder={pick(
          lang,
          '{ "name": "شجرة المحاور", "nodes": [ ... ], "edges": [ ... ] }',
          '{ "name": "Axes Tree", "nodes": [ ... ], "edges": [ ... ] }',
        )}
        className="w-full rounded bg-surface border border-outline p-gutter-md font-mono text-mono-sm text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none resize-y"
        aria-label={pick(lang, 'نص JSON', 'JSON text')}
      />
      {localError ? (
        <div className="rounded bg-surface-container-low border border-error/60 px-gutter-md py-gutter-sm font-mono text-mono-sm text-error break-words">
          {localError}
        </div>
      ) : null}
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Confirm dialog
// ---------------------------------------------------------------------------

export interface ConfirmDialogProps {
  open: boolean;
  lang: Lang;
  title: string;
  message: string;
  confirmLabel?: string;
  busy?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}

export function ConfirmDialog({
  open,
  lang,
  title,
  message,
  confirmLabel,
  busy = false,
  onConfirm,
  onClose,
}: ConfirmDialogProps) {
  if (!open) return null;
  return (
    <div
      className="fixed inset-0 z-[90] bg-surface/75 backdrop-blur-sm flex items-center justify-center p-gutter-lg"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !busy) onClose();
      }}
    >
      <section
        role="alertdialog"
        aria-modal="true"
        aria-label={title}
        className="w-full max-w-md rounded-md bg-surface-container border border-error/60 shadow-2xl overflow-hidden"
      >
        <div className="px-gutter-lg py-gutter-sm bg-surface-container-low border-b border-outline flex items-center gap-gutter-sm">
          <Icon name="warning" className="text-title-md text-error" />
          <h2 className="font-headline text-title-md text-on-surface">{title}</h2>
        </div>
        <div className="p-gutter-lg flex flex-col gap-gutter-md">
          <p className="font-body text-body-md text-on-surface-variant whitespace-pre-line">{message}</p>
          <div className="flex items-center justify-end gap-gutter-sm">
            <button
              type="button"
              disabled={busy}
              onClick={onClose}
              className="px-gutter-md py-gutter-xs rounded bg-surface-container-low border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-md disabled:opacity-50"
            >
              {pick(lang, 'إلغاء', 'Cancel')}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={onConfirm}
              className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-xs rounded bg-error text-on-error hover:opacity-90 font-label text-label-md disabled:opacity-50"
            >
              <Icon name={busy ? 'progress_activity' : 'delete'} className={`text-label-lg ${busy ? 'animate-spin' : ''}`} />
              <span>{confirmLabel ?? pick(lang, 'تأكيد', 'Confirm')}</span>
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
