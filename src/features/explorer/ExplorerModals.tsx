// Modal dialogs for the Strata explorer: prompts (new folder / rename / add files),
// confirmations, multi-tag editor, project tags manager, folder specialties matrix,
// scoped project file picker, per-item activity history, project map and the
// related-files tree panel. Every dialog talks exclusively to real backend data.

import { useEffect, useMemo, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import type {
  ExplorerActivityRow,
  ExplorerItem,
  FolderEntry,
  FolderSpecialtiesMatrix,
  Lang,
  ProjectMap,
  RelatedFile,
  TagStat,
} from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { usePhase6Store } from '../../stores/phase6Store';
import { Icon } from '../../components/Icon';
import { Modal } from '../../components/Modal';
import { ItemBadges } from './ItemBits';
import { RelationsView } from '../relations/RelationsView';
import {
  errorText,
  formatSize,
  itemDisplaySize,
  itemIcon,
  itemIconClass,
  normalizeTag,
  parseTagsInput,
  passesText,
  relWithin,
  tagEq,
  tagDotClass,
} from './model';

// ---------------------------------------------------------------------------
// Prompt modal (single-line or multiline)
// ---------------------------------------------------------------------------

export interface PromptModalProps {
  lang: Lang;
  title: string;
  subtitle?: string;
  icon?: string;
  label: string;
  hint?: string;
  placeholder?: string;
  initialValue?: string;
  confirmLabel: string;
  multiline?: boolean;
  dir?: 'ltr' | 'rtl' | 'auto';
  busy?: boolean;
  error?: string | null;
  onCancel: () => void;
  onSubmit: (value: string) => void;
}

export function PromptModal({
  lang,
  title,
  subtitle,
  icon = 'edit',
  label,
  hint,
  placeholder,
  initialValue = '',
  confirmLabel,
  multiline = false,
  dir = 'auto',
  busy = false,
  error = null,
  onCancel,
  onSubmit,
}: PromptModalProps) {
  const [value, setValue] = useState(initialValue);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const areaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    const el = multiline ? areaRef.current : inputRef.current;
    if (!el) return;
    el.focus();
    if (!multiline) el.select();
  }, [multiline]);

  const clean = value.trim();
  const canSubmit = !busy && clean.length > 0;

  const submit = () => {
    if (!canSubmit) return;
    onSubmit(clean);
  };

  return (
    <Modal
      title={title}
      subtitle={subtitle}
      icon={icon}
      onClose={onCancel}
      maxWidthClass="max-w-lg"
      footer={
        <>
          <button
            type="button"
            className="px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high transition-colors"
            onClick={onCancel}
            disabled={busy}
          >
            {pick(lang, 'إلغاء', 'Cancel')}
          </button>
          <button
            type="button"
            className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors disabled:opacity-50"
            onClick={submit}
            disabled={!canSubmit}
          >
            {busy ? <span className="w-3.5 h-3.5 rounded-full border-2 border-on-primary border-t-transparent animate-spin" /> : null}
            {confirmLabel}
          </button>
        </>
      }
    >
      <form
        className="flex flex-col gap-gutter-sm"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <label className="font-label text-label-md text-on-surface" htmlFor="explorer-prompt-input">
          {label}
        </label>
        {multiline ? (
          <textarea
            id="explorer-prompt-input"
            ref={areaRef}
            rows={6}
            value={value}
            dir={dir}
            spellCheck={false}
            placeholder={placeholder}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                e.preventDefault();
                submit();
              }
            }}
            className="w-full rounded bg-surface border border-outline px-gutter-md py-gutter-sm font-mono text-mono-sm text-on-surface placeholder:text-on-surface-variant focus:outline-none focus:border-secondary resize-y"
          />
        ) : (
          <input
            id="explorer-prompt-input"
            ref={inputRef}
            type="text"
            value={value}
            dir={dir}
            spellCheck={false}
            placeholder={placeholder}
            onChange={(e) => setValue(e.target.value)}
            className="w-full rounded bg-surface border border-outline px-gutter-md py-gutter-sm font-mono text-mono-md text-on-surface placeholder:text-on-surface-variant focus:outline-none focus:border-secondary"
          />
        )}
        {hint ? <span className="font-body text-body-md text-on-surface-variant">{hint}</span> : null}
        {multiline ? (
          <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
            Ctrl+Enter to confirm
          </span>
        ) : null}
        {error ? (
          <span className="rounded bg-error/10 border border-error/50 px-gutter-sm py-1 font-body text-body-md text-error" dir="auto">
            {error}
          </span>
        ) : null}
        {/* Hidden submit so Enter submits single-line inputs. */}
        {!multiline ? <button type="submit" className="hidden" aria-hidden="true" tabIndex={-1} /> : null}
      </form>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Confirm modal
// ---------------------------------------------------------------------------

export interface ConfirmModalProps {
  lang: Lang;
  title: string;
  message: string;
  confirmLabel: string;
  icon?: string;
  danger?: boolean;
  busy?: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

export function ConfirmModal({
  lang,
  title,
  message,
  confirmLabel,
  icon = 'warning',
  danger = true,
  busy = false,
  onCancel,
  onConfirm,
}: ConfirmModalProps) {
  return (
    <Modal
      title={title}
      icon={icon}
      iconClass={danger ? 'text-error' : 'text-secondary'}
      onClose={onCancel}
      maxWidthClass="max-w-md"
      footer={
        <>
          <button
            type="button"
            className="px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high transition-colors"
            onClick={onCancel}
            disabled={busy}
          >
            {pick(lang, 'إلغاء', 'Cancel')}
          </button>
          <button
            type="button"
            className={`inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded font-label text-label-md transition-colors disabled:opacity-50 ${
              danger
                ? 'bg-error text-on-error hover:bg-error/85'
                : 'bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container'
            }`}
            onClick={onConfirm}
            disabled={busy}
          >
            {busy ? <span className="w-3.5 h-3.5 rounded-full border-2 border-current border-t-transparent animate-spin" /> : null}
            {confirmLabel}
          </button>
        </>
      }
    >
      <p className="font-body text-body-md text-on-surface whitespace-pre-line" dir="auto">
        {message}
      </p>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Multi-tag editor (centered pill modal)
// ---------------------------------------------------------------------------

export interface MultiTagModalProps {
  lang: Lang;
  subtitle: string;
  initialTags: string[];
  catalog: TagStat[];
  busy?: boolean;
  onCancel: () => void;
  onSave: (tags: string[]) => void;
}

export function MultiTagModal({
  lang,
  subtitle,
  initialTags,
  catalog,
  busy = false,
  onCancel,
  onSave,
}: MultiTagModalProps) {
  const [selected, setSelected] = useState<string[]>(initialTags);
  const [input, setInput] = useState('');

  const addTag = (raw: string) => {
    const pieces = parseTagsInput(raw);
    if (!pieces.length) return;
    setSelected((prev) => {
      const next = [...prev];
      for (const piece of pieces) {
        if (next.some((t) => tagEq(t, piece))) continue;
        const known = catalog.find((c) => tagEq(c.tag, piece));
        next.push(known ? known.tag : piece);
      }
      return next;
    });
    setInput('');
  };

  const toggleCatalogTag = (tag: string) => {
    setSelected((prev) =>
      prev.some((t) => tagEq(t, tag)) ? prev.filter((t) => !tagEq(t, tag)) : [...prev, tag],
    );
  };

  const removeTag = (tag: string) => setSelected((prev) => prev.filter((t) => !tagEq(t, tag)));

  const suggestions = catalog.filter((c) => !selected.some((t) => tagEq(t, c.tag)));

  return (
    <Modal
      title={pick(lang, 'وسوم متعددة', 'Multi-Tags')}
      subtitle={subtitle}
      icon="sell"
      onClose={onCancel}
      maxWidthClass="max-w-xl"
      footer={
        <>
          <button
            type="button"
            className="px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high transition-colors"
            onClick={onCancel}
            disabled={busy}
          >
            {pick(lang, 'إلغاء', 'Cancel')}
          </button>
          <button
            type="button"
            className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded-full bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors disabled:opacity-50"
            onClick={() => onSave(selected)}
            disabled={busy}
          >
            {busy ? <span className="w-3.5 h-3.5 rounded-full border-2 border-on-primary border-t-transparent animate-spin" /> : null}
            {pick(lang, 'حفظ الوسوم', 'Save Tags')}
          </button>
        </>
      }
    >
      <p className="font-body text-body-md text-on-surface-variant">
        {pick(
          lang,
          'سيتم استبدال وسوم العناصر المحددة بالمجموعة الظاهرة أدناه. اكتب وسمًا واضغط Enter أو فاصلة لإضافته.',
          'Saving replaces the tags on the selected items with the set below. Type a tag and press Enter or comma to add it.',
        )}
      </p>

      <div className="rounded-md border border-outline bg-surface p-gutter-md flex flex-col gap-gutter-sm">
        <div className="flex flex-wrap items-center gap-1.5 min-h-[2rem]">
          {selected.length === 0 ? (
            <span className="font-body text-body-md text-on-surface-variant">
              {pick(lang, 'لا توجد وسوم محددة', 'No tags selected')}
            </span>
          ) : (
            selected.map((tag) => (
              <span
                key={tag}
                className="inline-flex items-center gap-1 rounded-full border border-secondary/60 bg-secondary-container/40 px-2.5 py-0.5 font-label text-label-md text-on-surface"
              >
                <span className={`w-2 h-2 rounded-full ${tagDotClass(tag)}`} />
                <span dir="auto">{tag}</span>
                <button
                  type="button"
                  aria-label={`remove ${tag}`}
                  className="inline-flex items-center justify-center rounded-full text-on-surface-variant hover:text-error"
                  onClick={() => removeTag(tag)}
                >
                  <Icon name="close" className="text-[14px]" />
                </button>
              </span>
            ))
          )}
        </div>

        <form
          className="flex items-center gap-gutter-xs"
          onSubmit={(e) => {
            e.preventDefault();
            addTag(input);
          }}
        >
          <input
            type="text"
            value={input}
            dir="auto"
            placeholder={pick(lang, 'أضف وسمًا…', 'Add a tag…')}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if ((e.key === ',' || e.key === '،') && !e.ctrlKey && !e.metaKey) {
                e.preventDefault();
                addTag(input);
              }
            }}
            className="flex-1 rounded-full bg-surface-container border border-outline px-gutter-md py-1 font-label text-label-md text-on-surface placeholder:text-on-surface-variant focus:outline-none focus:border-secondary"
          />
          <button
            type="submit"
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded-full bg-secondary-container text-on-secondary-container font-label text-label-md hover:bg-secondary hover:text-on-secondary transition-colors"
            disabled={!input.trim()}
          >
            <Icon name="add" className="text-label-lg" />
            {pick(lang, 'إضافة', 'Add')}
          </button>
        </form>
      </div>

      <div className="flex flex-col gap-gutter-xs">
        <span className="font-label text-label-sm text-on-surface-variant">
          {pick(lang, 'اقتراحات من كتالوج وسوم المشروع', 'Suggestions from the project tag catalog')}
        </span>
        {suggestions.length === 0 ? (
          <span className="font-body text-body-md text-on-surface-variant">
            {pick(lang, 'كل الوسوم مضافة بالفعل.', 'All catalog tags are already selected.')}
          </span>
        ) : (
          <div className="flex flex-wrap gap-1.5">
            {suggestions.map((c) => (
              <button
                key={c.tag}
                type="button"
                className="inline-flex items-center gap-1.5 rounded-full border border-outline bg-surface-container px-2.5 py-0.5 font-label text-label-md text-on-surface-variant hover:border-secondary hover:text-on-surface transition-colors"
                onClick={() => toggleCatalogTag(c.tag)}
              >
                <span className={`w-2 h-2 rounded-full ${tagDotClass(c.tag)}`} />
                <span dir="auto">{c.tag}</span>
                <span className="font-mono text-mono-sm text-on-surface-variant tnum" dir="ltr">
                  {c.count}
                </span>
                <Icon name="add" className="text-[15px] text-secondary" />
              </button>
            ))}
          </div>
        )}
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Project tags manager
// ---------------------------------------------------------------------------

export interface TagsManagerModalProps {
  lang: Lang;
  catalog: TagStat[];
  busy?: boolean;
  onCancel: () => void;
  onSave: (tags: string[]) => void;
  onPickFiles: () => void;
}

export function TagsManagerModal({
  lang,
  catalog,
  busy = false,
  onCancel,
  onSave,
  onPickFiles,
}: TagsManagerModalProps) {
  const [tags, setTags] = useState<string[]>(() => catalog.map((c) => c.tag));
  const [input, setInput] = useState('');
  const [error, setError] = useState<string | null>(null);

  const add = () => {
    const pieces = parseTagsInput(input);
    if (!pieces.length) return;
    const next = [...tags];
    for (const piece of pieces) {
      if (next.some((t) => tagEq(t, piece))) continue;
      const known = catalog.find((c) => tagEq(c.tag, piece));
      next.push(known ? known.tag : normalizeTag(piece));
    }
    setTags(next);
    setInput('');
    setError(null);
  };

  return (
    <Modal
      title={pick(lang, 'إدارة وسوم المشروع', 'Project Tags Manager')}
      subtitle="tags --catalog"
      icon="sell"
      onClose={onCancel}
      maxWidthClass="max-w-xl"
      footer={
        <>
          <button
            type="button"
            className="me-auto inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high transition-colors"
            onClick={onPickFiles}
            disabled={busy}
          >
            <Icon name="checklist" className="text-label-lg text-secondary" />
            {pick(lang, 'تطبيق على ملفات محددة…', 'Apply to selected files…')}
          </button>
          <button
            type="button"
            className="px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high transition-colors"
            onClick={onCancel}
            disabled={busy}
          >
            {pick(lang, 'إلغاء', 'Cancel')}
          </button>
          <button
            type="button"
            className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors disabled:opacity-50"
            onClick={() => onSave(tags)}
            disabled={busy}
          >
            {busy ? <span className="w-3.5 h-3.5 rounded-full border-2 border-on-primary border-t-transparent animate-spin" /> : null}
            {pick(lang, 'حفظ الكتالوج', 'Save Catalog')}
          </button>
        </>
      }
    >
      <p className="font-body text-body-md text-on-surface-variant">
        {pick(
          lang,
          'الوسوم المحفوظة هنا تُحفظ في كتالوج المشروع. حذف وسم يزيله أيضًا من جميع الملفات والمجلدات التي تحمله.',
          'Tags saved here form the project catalog. Removing a tag also strips it from every file and folder that carries it.',
        )}
      </p>
      <div className="rounded-md border border-outline bg-surface p-gutter-md flex flex-col gap-gutter-sm">
        <div className="flex flex-wrap items-center gap-1.5 min-h-[2rem]">
          {tags.length === 0 ? (
            <span className="font-body text-body-md text-on-surface-variant">
              {pick(lang, 'لا توجد وسوم في الكتالوج بعد.', 'The tag catalog is empty.')}
            </span>
          ) : (
            tags.map((tag) => {
              const stat = catalog.find((c) => tagEq(c.tag, tag));
              return (
                <span
                  key={tag}
                  className="inline-flex items-center gap-1.5 rounded-full border border-outline bg-surface-container px-2.5 py-0.5 font-label text-label-md text-on-surface"
                >
                  <span className={`w-2 h-2 rounded-full ${tagDotClass(tag)}`} />
                  <span dir="auto">{tag}</span>
                  {stat ? (
                    <span className="font-mono text-mono-sm text-on-surface-variant tnum" dir="ltr">
                      {stat.count}
                    </span>
                  ) : null}
                  <button
                    type="button"
                    aria-label={`remove ${tag}`}
                    className="inline-flex items-center justify-center rounded-full text-on-surface-variant hover:text-error"
                    onClick={() => setTags((prev) => prev.filter((t) => !tagEq(t, tag)))}
                  >
                    <Icon name="close" className="text-[14px]" />
                  </button>
                </span>
              );
            })
          )}
        </div>
        <form
          className="flex items-center gap-gutter-xs"
          onSubmit={(e) => {
            e.preventDefault();
            add();
          }}
        >
          <input
            type="text"
            value={input}
            dir="auto"
            placeholder={pick(lang, 'أضف وسمًا جديدًا…', 'Add a new tag…')}
            onChange={(e) => setInput(e.target.value)}
            className="flex-1 rounded-full bg-surface-container border border-outline px-gutter-md py-1 font-label text-label-md text-on-surface placeholder:text-on-surface-variant focus:outline-none focus:border-secondary"
          />
          <button
            type="submit"
            className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded-full bg-secondary-container text-on-secondary-container font-label text-label-md hover:bg-secondary hover:text-on-secondary transition-colors"
            disabled={!input.trim()}
          >
            <Icon name="add" className="text-label-lg" />
            {pick(lang, 'إضافة', 'Add')}
          </button>
        </form>
      </div>
      {error ? <span className="font-body text-body-md text-error">{error}</span> : null}
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Folder specialties matrix
// ---------------------------------------------------------------------------

export interface FolderSpecialtiesMatrixModalProps {
  lang: Lang;
  project: string;
  folderEntries: FolderEntry[];
  onClose: () => void;
  onChanged: () => void;
}

export function FolderSpecialtiesMatrixModal({
  lang,
  project,
  folderEntries,
  onClose,
  onChanged,
}: FolderSpecialtiesMatrixModalProps) {
  const pushToast = useAppStore((s) => s.pushToast);
  const [matrix, setMatrix] = useState<FolderSpecialtiesMatrix | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [newTag, setNewTag] = useState('');

  const load = async () => {
    setLoading(true);
    try {
      const data = await bridge.explorer.folderMatrix(project);
      setMatrix(data);
      setError(null);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project]);

  const folders = useMemo(() => {
    const out = matrix ? [...matrix.folders] : [];
    const seen = new Set(out.map((f) => f.rel));
    for (const entry of folderEntries) {
      if (!entry.rel || seen.has(entry.rel)) continue;
      out.push({ rel: entry.rel, name: entry.name, tags: [] });
    }
    out.sort((a, b) => a.rel.localeCompare(b.rel));
    return out;
  }, [matrix, folderEntries]);

  const specialties = matrix?.specialties ?? [];

  const addSpecialty = async () => {
    const tag = normalizeTag(newTag);
    if (!tag || busy) return;
    setBusy(true);
    try {
      const saved = await bridge.explorer.addFolderSpecialty(project, tag);
      setNewTag('');
      pushToast('success', pick(lang, `تمت إضافة التخصص «${saved}»`, `Specialty "${saved}" added`));
      await load();
      onChanged();
    } catch (e) {
      pushToast('error', `${pick(lang, 'تعذّر إضافة التخصص', 'Could not add specialty')}: ${errorText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const removeSpecialty = async (tag: string) => {
    if (busy) return;
    setBusy(true);
    try {
      const removed = await bridge.explorer.removeFolderSpecialty(project, tag);
      pushToast(
        removed ? 'success' : 'info',
        removed
          ? pick(lang, `تمت إزالة التخصص «${tag}» من جميع المجلدات`, `Specialty "${tag}" removed from all folders`)
          : pick(lang, `لا يوجد تخصص «${tag}»`, `Specialty "${tag}" does not exist`),
      );
      await load();
      onChanged();
    } catch (e) {
      pushToast('error', `${pick(lang, 'تعذّر إزالة التخصص', 'Could not remove specialty')}: ${errorText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const toggleCell = async (folderRel: string, tag: string, has: boolean, currentTags: string[]) => {
    if (busy) return;
    setBusy(true);
    try {
      const nextTags = has ? currentTags.filter((t) => !tagEq(t, tag)) : [...currentTags, tag];
      await bridge.explorer.setFolderSpecialties(project, [folderRel], nextTags);
      await load();
      onChanged();
    } catch (e) {
      pushToast('error', `${pick(lang, 'تعذّر تحديث تخصص المجلد', 'Could not update folder specialty')}: ${errorText(e)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title={pick(lang, 'مصفوفة تخصصات المجلدات', 'Folder Specialties Matrix')}
      subtitle="specialties --matrix"
      icon="workspace_premium"
      onClose={onClose}
      maxWidthClass="max-w-5xl"
      footer={
        <>
          <span className="me-auto font-body text-body-sm text-on-surface-variant">
            {pick(
              lang,
              'انقر على الخلية لتفعيل/إلغاء التخصص للمجلد. × بجانب التخصص يزيله من جميع المجلدات.',
              'Click a cell to toggle that specialty on the folder. × beside a specialty removes it everywhere.',
            )}
          </span>
          <button
            type="button"
            className="px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors"
            onClick={onClose}
          >
            {pick(lang, 'إغلاق', 'Close')}
          </button>
        </>
      }
    >
      <form
        className="flex flex-wrap items-center gap-gutter-xs"
        onSubmit={(e) => {
          e.preventDefault();
          void addSpecialty();
        }}
      >
        <input
          type="text"
          value={newTag}
          dir="auto"
          placeholder={pick(lang, 'تخصص جديد (مثال: إنشائي)…', 'New specialty (e.g. Structural)…')}
          onChange={(e) => setNewTag(e.target.value)}
          className="flex-1 min-w-[180px] rounded bg-surface border border-outline px-gutter-md py-gutter-xs font-label text-label-md text-on-surface placeholder:text-on-surface-variant focus:outline-none focus:border-secondary"
        />
        <button
          type="submit"
          disabled={busy || !newTag.trim()}
          className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-secondary-container text-on-secondary-container font-label text-label-md hover:bg-secondary hover:text-on-secondary transition-colors disabled:opacity-50"
        >
          <Icon name="add" className="text-label-lg" />
          {pick(lang, 'إضافة تخصص', 'Add Specialty')}
        </button>
      </form>

      {loading && !matrix ? (
        <div className="flex items-center justify-center gap-gutter-sm py-8 font-body text-body-md text-on-surface-variant">
          <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
          {pick(lang, 'جارٍ تحميل المصفوفة…', 'Loading matrix…')}
        </div>
      ) : error ? (
        <div className="rounded bg-error/10 border border-error/50 px-gutter-md py-gutter-sm font-body text-body-md text-error">
          {error}
        </div>
      ) : specialties.length === 0 ? (
        <div className="flex flex-col items-center justify-center gap-gutter-sm py-8 text-on-surface-variant">
          <Icon name="workspace_premium" className="text-4xl opacity-60" />
          <span className="font-body text-body-md">
            {pick(lang, 'أضف تخصصًا أولًا لتوزيعه على مجلدات المشروع.', 'Add a specialty first to assign it to project folders.')}
          </span>
        </div>
      ) : (
        <div className="overflow-auto border border-outline rounded-md max-h-[46vh]">
          <table className="w-full border-collapse text-start">
            <thead className="sticky top-0 z-10 bg-surface-container-low">
              <tr>
                <th className="sticky start-0 z-20 bg-surface-container-low px-gutter-md py-gutter-sm text-start font-label text-label-md text-on-surface border-b border-e border-outline min-w-[180px]">
                  {pick(lang, 'المجلد', 'Folder')}
                </th>
                {specialties.map((s) => (
                  <th key={s.tag} className="px-gutter-sm py-gutter-sm border-b border-e border-outline last:border-e-0 align-bottom">
                    <div className="flex flex-col items-center gap-1">
                      <span className="font-label text-label-md text-on-surface whitespace-nowrap" dir="auto">
                        {s.tag}
                      </span>
                      <span className="font-mono text-mono-sm text-on-surface-variant tnum" dir="ltr">
                        {s.count}
                      </span>
                      <button
                        type="button"
                        title={pick(lang, 'إزالة التخصص من جميع المجلدات', 'Remove specialty from all folders')}
                        className="inline-flex items-center justify-center w-5 h-5 rounded-sm text-on-surface-variant hover:text-error hover:bg-error/10"
                        onClick={() => void removeSpecialty(s.tag)}
                        disabled={busy}
                      >
                        <Icon name="close" className="text-[15px]" />
                      </button>
                    </div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {folders.map((folder) => (
                <tr key={folder.rel || '/'} className="hover:bg-surface-container-low/60">
                  <th className="sticky start-0 z-10 bg-surface-container-low px-gutter-md py-gutter-xs text-start border-b border-e border-outline font-normal">
                    <span className="flex items-center gap-gutter-xs min-w-0">
                      <Icon name="folder" className="text-title-md text-warning shrink-0" />
                      <span className="font-mono text-mono-sm text-on-surface truncate" dir="auto" title={folder.rel}>
                        {folder.rel || '/'}
                      </span>
                    </span>
                  </th>
                  {specialties.map((s) => {
                    const has = folder.tags.some((t) => tagEq(t, s.tag));
                    return (
                      <td key={s.tag} className="p-1 border-b border-e border-outline last:border-e-0 text-center">
                        <button
                          type="button"
                          aria-pressed={has}
                          title={has ? pick(lang, 'إلغاء', 'Remove') : pick(lang, 'تفعيل', 'Assign')}
                          className={`inline-flex items-center justify-center w-7 h-7 rounded-sm border transition-colors ${
                            has
                              ? 'bg-primary text-on-primary border-primary'
                              : 'bg-surface border-outline text-transparent hover:text-on-surface-variant hover:border-secondary'
                          }`}
                          disabled={busy}
                          onClick={() => void toggleCell(folder.rel, s.tag, has, folder.tags)}
                        >
                          <Icon name={has ? 'check' : 'add'} className="text-label-lg" />
                        </button>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Scoped project file picker (strictly inside LOG/<project>)
// ---------------------------------------------------------------------------

export interface ScopedFilePickerModalProps {
  lang: Lang;
  project: string;
  folders: FolderEntry[];
  onCancel: () => void;
  onNext: (paths: string[]) => void;
}

const PICKER_ROW = 40;

export function ScopedFilePickerModal({ lang, project, folders, onCancel, onNext }: ScopedFilePickerModalProps) {
  const [items, setItems] = useState<ExplorerItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [folderRel, setFolderRel] = useState('');
  const [selected, setSelected] = useState<Record<string, ExplorerItem>>({});
  const scrollRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    bridge.explorer
      .listItems(project, 'files', { scope: 'project', limit: 20000 })
      .then((rows) => {
        if (!alive) return;
        setItems(rows.filter((r) => !r.isDir));
        setError(null);
      })
      .catch((e) => {
        if (alive) setError(errorText(e));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [project]);

  const filtered = useMemo(() => {
    return items.filter((it) => relWithin(it.rel, folderRel) && passesText(it, query));
  }, [items, folderRel, query]);

  const virtualizer = useVirtualizer({
    count: filtered.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => PICKER_ROW,
    overscan: 10,
  });

  const selectedPaths = useMemo(() => Object.keys(selected), [selected]);
  const toggle = (item: ExplorerItem) => {
    setSelected((prev) => {
      const next = { ...prev };
      if (next[item.path]) delete next[item.path];
      else next[item.path] = item;
      return next;
    });
  };
  const clearAll = () => setSelected({});

  const virtualRows = virtualizer.getVirtualItems();

  return (
    <Modal
      title={pick(lang, 'اختيار ملفات من المشروع', 'Pick Project Files')}
      subtitle={`scope: LOG/${project}`}
      icon="checklist"
      onClose={onCancel}
      maxWidthClass="max-w-3xl"
      footer={
        <>
          <span className="me-auto font-label text-label-md text-on-surface-variant">
            {pick(lang, `المحدد: ${selectedPaths.length}`, `Selected: ${selectedPaths.length}`)}
            {selectedPaths.length > 0 ? (
              <button
                type="button"
                className="ms-gutter-sm text-secondary hover:underline"
                onClick={clearAll}
              >
                {pick(lang, 'إلغاء التحديد', 'Clear')}
              </button>
            ) : null}
          </span>
          <button
            type="button"
            className="px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:bg-surface-container-high transition-colors"
            onClick={onCancel}
          >
            {pick(lang, 'إلغاء', 'Cancel')}
          </button>
          <button
            type="button"
            className="px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors disabled:opacity-50"
            disabled={selectedPaths.length === 0}
            onClick={() => onNext(selectedPaths)}
          >
            {pick(lang, `متابعة (${selectedPaths.length})`, `Continue (${selectedPaths.length})`)}
          </button>
        </>
      }
    >
      <div className="flex flex-wrap items-center gap-gutter-xs">
        <select
          value={folderRel}
          onChange={(e) => setFolderRel(e.target.value)}
          className="rounded bg-surface border border-outline px-gutter-sm py-gutter-xs font-mono text-mono-sm text-on-surface focus:outline-none focus:border-secondary max-w-[260px]"
        >
          <option value="">{pick(lang, 'كل المجلدات', 'All folders')}</option>
          {folders.map((f) => (
            <option key={f.rel} value={f.rel}>
              {f.rel}
            </option>
          ))}
        </select>
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          dir="auto"
          placeholder={pick(lang, 'ابحث بالاسم أو الوسم…', 'Search by name or tag…')}
          className="flex-1 min-w-[160px] rounded bg-surface border border-outline px-gutter-md py-gutter-xs font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:outline-none focus:border-secondary"
        />
        <span className="font-mono text-mono-sm text-on-surface-variant tnum" dir="ltr">
          {filtered.length}
        </span>
      </div>

      <div className="rounded-md border border-outline bg-surface overflow-hidden">
        <div ref={scrollRef} className="h-72 overflow-y-auto">
          {loading ? (
            <div className="h-full flex items-center justify-center gap-gutter-sm font-body text-body-md text-on-surface-variant">
              <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
              {pick(lang, 'جارٍ تحميل ملفات المشروع…', 'Loading project files…')}
            </div>
          ) : error ? (
            <div className="h-full flex items-center justify-center px-gutter-lg text-center font-body text-body-md text-error">
              {error}
            </div>
          ) : filtered.length === 0 ? (
            <div className="h-full flex items-center justify-center font-body text-body-md text-on-surface-variant">
              {pick(lang, 'لا توجد ملفات مطابقة داخل المشروع.', 'No matching files inside the project.')}
            </div>
          ) : (
            <div style={{ height: virtualizer.getTotalSize(), position: 'relative', width: '100%' }}>
              {virtualRows.map((vr) => {
                const item = filtered[vr.index];
                const isChecked = Boolean(selected[item.path]);
                return (
                  <div
                    key={item.path}
                    style={{
                      position: 'absolute',
                      top: 0,
                      left: 0,
                      width: '100%',
                      height: PICKER_ROW,
                      transform: `translateY(${vr.start}px)`,
                    }}
                    className={`flex items-center gap-gutter-sm px-gutter-md border-b border-outline/40 cursor-pointer ${
                      isChecked ? 'bg-primary-container/25' : 'hover:bg-surface-container'
                    }`}
                    onClick={() => toggle(item)}
                  >
                    <button
                      type="button"
                      aria-pressed={isChecked}
                      className={`inline-flex items-center justify-center w-4 h-4 rounded-sm border shrink-0 transition-colors ${
                        isChecked
                          ? 'bg-primary border-primary text-on-primary'
                          : 'bg-surface border-outline text-transparent'
                      }`}
                      onClick={(e) => {
                        e.stopPropagation();
                        toggle(item);
                      }}
                    >
                      <Icon name="check" className="text-[13px]" />
                    </button>
                    <Icon name={itemIcon(item)} className={`text-title-md shrink-0 ${itemIconClass(item)}`} />
                    <span className="flex flex-col min-w-0 flex-1">
                      <span className="font-label text-label-md text-on-surface truncate" dir="auto">
                        {item.name}
                      </span>
                      <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr">
                        {item.rel}
                      </span>
                    </span>
                    <ItemBadges item={item} maxDots={3} />
                    <span className="font-mono text-mono-sm text-on-surface-variant tnum shrink-0" dir="ltr">
                      {itemDisplaySize(item)}
                    </span>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Activity history modal (per item or recycle collection activity)
// ---------------------------------------------------------------------------

export interface ActivityHistoryModalProps {
  lang: Lang;
  title: string;
  subtitle?: string;
  rows: ExplorerActivityRow[];
  busy?: boolean;
  /** Optional label for the bulk-clear trigger (e.g. item-scoped history). */
  clearLabel?: string;
  /** Optional confirmation line shown before bulk-clearing. */
  clearConfirmText?: string;
  onDeleteRow: (id: number) => void;
  onClearAll: () => void;
  onClose: () => void;
}

export function ActivityHistoryModal({
  lang,
  title,
  subtitle,
  rows,
  busy = false,
  clearLabel,
  clearConfirmText,
  onDeleteRow,
  onClearAll,
  onClose,
}: ActivityHistoryModalProps) {
  const [confirmClear, setConfirmClear] = useState(false);
  return (
    <Modal
      title={title}
      subtitle={subtitle}
      icon="history"
      onClose={onClose}
      maxWidthClass="max-w-2xl"
      footer={
        <>
          {confirmClear ? (
            <>
              <span className="me-auto font-label text-label-md text-warning">
                {clearConfirmText ?? pick(lang, 'تأكيد حذف كل السجل؟', 'Delete the entire log?')}
              </span>
              <button
                type="button"
                className="px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md"
                onClick={() => setConfirmClear(false)}
                disabled={busy}
              >
                {pick(lang, 'تراجع', 'Back')}
              </button>
              <button
                type="button"
                className="px-gutter-lg py-gutter-sm rounded bg-error text-on-error font-label text-label-md disabled:opacity-50"
                onClick={() => {
                  setConfirmClear(false);
                  onClearAll();
                }}
                disabled={busy || rows.length === 0}
              >
                {pick(lang, 'حذف الكل', 'Clear All')}
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                className="me-auto inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-container border border-error/60 text-error font-label text-label-md hover:bg-error/10 transition-colors disabled:opacity-50"
                onClick={() => setConfirmClear(true)}
                disabled={busy || rows.length === 0}
              >
                <Icon name="delete_sweep" className="text-label-lg" />
                {clearLabel ?? pick(lang, 'حذف كل السجل', 'Clear All')}
              </button>
              <button
                type="button"
                className="px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors"
                onClick={onClose}
              >
                {pick(lang, 'إغلاق', 'Close')}
              </button>
            </>
          )}
        </>
      }
    >
      {rows.length === 0 ? (
        <div className="flex flex-col items-center justify-center gap-gutter-sm py-8 text-on-surface-variant">
          <Icon name="history_toggle_off" className="text-4xl opacity-60" />
          <span className="font-body text-body-md">
            {pick(lang, 'لا يوجد سجل نشاط لهذا العنصر.', 'No activity history for this item.')}
          </span>
        </div>
      ) : (
        <div className="flex flex-col gap-1.5">
          {rows.map((row) => (
            <div
              key={row.id}
              className="flex items-start justify-between gap-gutter-sm rounded bg-surface-container-low border border-outline px-gutter-md py-gutter-sm"
            >
              <div className="flex flex-col gap-0.5 min-w-0">
                <span className="font-label text-label-md text-on-surface" dir="auto">
                  {row.action}
                </span>
                {row.details ? (
                  <span className="font-body text-body-md text-on-surface-variant break-words" dir="auto">
                    {row.details}
                  </span>
                ) : null}
                <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr" title={row.path}>
                  {row.occurredAt} {row.path ? `· ${row.path}` : ''}
                </span>
              </div>
              <button
                type="button"
                title={pick(lang, 'حذف هذا السطر', 'Delete this row')}
                className="inline-flex items-center justify-center w-7 h-7 rounded-sm border border-outline text-on-surface-variant hover:text-error hover:border-error transition-colors shrink-0 disabled:opacity-50"
                onClick={() => onDeleteRow(row.id)}
                disabled={busy}
              >
                <Icon name="delete" className="text-label-lg" />
              </button>
            </div>
          ))}
        </div>
      )}
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Project map panel
// ---------------------------------------------------------------------------

export interface ProjectMapPanelProps {
  lang: Lang;
  project: string;
  onClose: () => void;
  onOpenFolder: (rel: string) => void;
}

export function ProjectMapPanel({ lang, project, onClose, onOpenFolder }: ProjectMapPanelProps) {
  const [map, setMap] = useState<ProjectMap | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    bridge.explorer
      .projectMap(project)
      .then((m) => {
        if (!alive) return;
        setMap(m);
        setError(null);
      })
      .catch((e) => {
        if (alive) setError(errorText(e));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [project]);

  const nodes = useMemo(() => {
    if (!map) return [];
    return [...map.nodes].sort((a, b) => a.rel.localeCompare(b.rel));
  }, [map]);

  return (
    <Modal
      title={pick(lang, 'خريطة المشروع', 'Project Map')}
      subtitle={`map --project ${project}`}
      icon="map"
      onClose={onClose}
      maxWidthClass="max-w-3xl"
      footer={
        <button
          type="button"
          className="px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors"
          onClick={onClose}
        >
          {pick(lang, 'إغلاق', 'Close')}
        </button>
      }
    >
      {loading ? (
        <div className="flex items-center justify-center gap-gutter-sm py-8 font-body text-body-md text-on-surface-variant">
          <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
          {pick(lang, 'جارٍ بناء خريطة المشروع…', 'Building the project map…')}
        </div>
      ) : error ? (
        <div className="rounded bg-error/10 border border-error/50 px-gutter-md py-gutter-sm font-body text-body-md text-error">
          {error}
        </div>
      ) : map ? (
        <>
          <div className="grid grid-cols-3 gap-gutter-sm">
            <div className="rounded bg-surface-container-low border border-outline p-gutter-sm flex flex-col">
              <span className="font-label text-label-sm text-on-surface-variant">{pick(lang, 'الملفات', 'Files')}</span>
              <span className="font-mono text-title-md text-primary tnum" dir="ltr">
                {map.totalFiles}
              </span>
            </div>
            <div className="rounded bg-surface-container-low border border-outline p-gutter-sm flex flex-col">
              <span className="font-label text-label-sm text-on-surface-variant">{pick(lang, 'المجلدات', 'Folders')}</span>
              <span className="font-mono text-title-md text-secondary tnum" dir="ltr">
                {map.totalFolders}
              </span>
            </div>
            <div className="rounded bg-surface-container-low border border-outline p-gutter-sm flex flex-col">
              <span className="font-label text-label-sm text-on-surface-variant">{pick(lang, 'الحجم الكلي', 'Total Size')}</span>
              <span className="font-mono text-title-md text-on-surface tnum" dir="ltr">
                {formatSize(map.totalSize)}
              </span>
            </div>
          </div>

          {map.tags.length > 0 || map.specialties.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1.5">
              {map.tags.map((t) => (
                <span
                  key={`t:${t.tag}`}
                  className="inline-flex items-center gap-1 rounded-full border border-outline bg-surface-container px-2 py-0.5 font-label text-label-sm text-on-surface-variant"
                >
                  <span className={`w-1.5 h-1.5 rounded-full ${tagDotClass(t.tag)}`} />
                  <span dir="auto">{t.tag}</span>
                  <span className="font-mono tnum" dir="ltr">
                    {t.count}
                  </span>
                </span>
              ))}
              {map.specialties.map((s) => (
                <span
                  key={`s:${s.tag}`}
                  className="inline-flex items-center gap-1 rounded-full border border-secondary/60 bg-secondary-container/40 px-2 py-0.5 font-label text-label-sm text-secondary"
                >
                  <Icon name="workspace_premium" className="text-[13px]" />
                  <span dir="auto">{s.tag}</span>
                  <span className="font-mono tnum" dir="ltr">
                    {s.count}
                  </span>
                </span>
              ))}
            </div>
          ) : null}

          <div className="rounded-md border border-outline bg-surface overflow-y-auto max-h-[48vh] divide-y divide-outline/40">
            {nodes.map((n) => (
              <button
                key={n.rel || '__root__'}
                type="button"
                className="w-full flex items-center justify-between gap-gutter-sm px-gutter-md py-gutter-xs hover:bg-surface-container transition-colors text-start"
                style={{ paddingInlineStart: `${12 + Math.min(n.depth, 10) * 18}px` }}
                onClick={() => onOpenFolder(n.rel)}
                title={n.rel || '/'}
              >
                <span className="flex items-center gap-gutter-xs min-w-0">
                  <Icon
                    name={n.rel === '' ? 'home_work' : 'folder'}
                    className={`text-title-md shrink-0 ${n.rel === '' ? 'text-primary' : 'text-warning'}`}
                  />
                  <span className="flex flex-col min-w-0">
                    <span className="font-label text-label-md text-on-surface truncate" dir="auto">
                      {n.rel === '' ? `${project}/` : n.name}
                    </span>
                    <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr">
                      {n.fileCount} files · {n.folderCount} folders · {formatSize(n.totalSize)}
                    </span>
                  </span>
                </span>
                <span className="flex items-center gap-gutter-xs shrink-0">
                  {n.linkedCount > 0 ? (
                    <span className="inline-flex items-center gap-1 rounded-sm bg-secondary-container text-on-secondary-container px-1.5 py-0.5 font-mono text-mono-sm">
                      <Icon name="link" className="text-[13px]" />
                      <span dir="ltr">{n.linkedCount}</span>
                    </span>
                  ) : null}
                  <span className="flex items-center gap-1">
                    {n.tags.slice(0, 3).map((t) => (
                      <span key={t} className={`w-1.5 h-1.5 rounded-full ${tagDotClass(t)}`} title={t} />
                    ))}
                    {n.specialties.slice(0, 3).map((t) => (
                      <span
                        key={`sp:${t}`}
                        className="w-2 h-2 rotate-45 border border-secondary bg-secondary-container"
                        title={t}
                      />
                    ))}
                  </span>
                  <Icon name="arrow_forward" className="text-label-lg text-on-surface-variant rtl:rotate-180" />
                </span>
              </button>
            ))}
          </div>
        </>
      ) : null}
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Related Files Tree panel — Phase 6 full dependency-tree workspace.
// ---------------------------------------------------------------------------

export interface RelationsPanelProps {
  lang: Lang;
  project: string;
  initialPath: string | null;
  onClose: () => void;
  onJumpRelated: (file: RelatedFile) => void;
}

export function RelationsPanel({ lang, project, initialPath, onClose, onJumpRelated }: RelationsPanelProps) {
  const setEmbeddedOverlay = usePhase6Store((s) => s.setEmbeddedOverlay);
  useEffect(() => {
    setEmbeddedOverlay('relations');
    return () => setEmbeddedOverlay(null);
  }, [setEmbeddedOverlay]);
  return (
    <RelationsView
      lang={lang}
      project={project}
      initialPath={initialPath}
      onClose={onClose}
      onJumpRelated={onJumpRelated}
    />
  );
}
