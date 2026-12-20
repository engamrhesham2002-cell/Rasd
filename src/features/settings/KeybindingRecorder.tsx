// Game-Style Keybinding Recorder for the global Walker launcher combo.
// Captures real key combos in the capture phase (so the global Escape cascade and
// browser shortcuts do not interfere), previews held modifiers live, emits the
// canonical `Win+Ctrl+Alt+Shift+Key` order accepted by the Rust platform hook and
// persists through `useAppStore.applyShortcut`.

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  buildShortcutCombo,
  codeToShortcutKey,
  isModifierCode,
  modifierPreview,
} from '../../lib/keys';
import { pick } from '../../lib/i18n';
import { useAppStore } from '../../stores/app';
import { Icon } from '../../components/Icon';

const LS_SHORTCUT = 'rasd_launcher_shortcut';
const DEFAULT_SHORTCUT = 'Win+Space';

function readStoredShortcut(): string | null {
  try {
    return localStorage.getItem(LS_SHORTCUT);
  } catch {
    return null;
  }
}

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export function KeybindingRecorder() {
  const lang = useAppStore((s) => s.lang);
  const shortcut = useAppStore((s) => s.shortcut);
  const config = useAppStore((s) => s.config);
  const applyShortcut = useAppStore((s) => s.applyShortcut);

  const [recording, setRecording] = useState(false);
  const [preview, setPreview] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [applied, setApplied] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const recordBtnRef = useRef<HTMLButtonElement | null>(null);

  const configShortcut =
    typeof config.quick_palette_shortcut === 'string' ? config.quick_palette_shortcut : '';
  const current = shortcut?.shortcut || configShortcut || applied || readStoredShortcut() || DEFAULT_SHORTCUT;

  const applyCombo = useCallback(
    async (raw: string) => {
      if (busyRef.current) return;
      busyRef.current = true;
      setBusy(true);
      setError(null);
      try {
        const status = await applyShortcut(raw);
        if (status) {
          setApplied(status.shortcut || raw);
        } else {
          setError(pick(lang, 'تعذّر تطبيق الاختصار — تحقّق من الصيغة.', 'Could not apply the shortcut — check the combo format.'));
        }
      } catch (e) {
        setError(errorText(e));
      } finally {
        busyRef.current = false;
        setBusy(false);
      }
    },
    [applyShortcut, lang],
  );

  // Capture-phase recorder while listening. Modifier-only presses update the live
  // preview; Escape cancels; non-modifier keys emit a combo or show a validation note.
  useEffect(() => {
    if (!recording) return;

    const onKeyDown = (e: KeyboardEvent) => {
      if (isModifierCode(e.code)) {
        e.preventDefault();
        setPreview(modifierPreview(e));
        return;
      }
      // Swallow every other key in the capture phase: the Settings modal and the
      // global App shortcuts must not react to the chord being recorded.
      e.preventDefault();
      e.stopPropagation();

      if (e.code === 'Escape') {
        setRecording(false);
        setPreview('');
        setError(null);
        return;
      }

      const key = codeToShortcutKey(e.code);
      if (!key) {
        setError(
          pick(
            lang,
            'هذا المفتاح غير مدعوم للاختصارات. جرّب حرفًا أو رقمًا أو مفتاحًا وظيفيًا.',
            'This key is not supported for shortcuts. Try a letter, digit or function key.',
          ),
        );
        return;
      }

      const bareFunctionKey = /^F([1-9]|1\d|2[0-4])$/.test(key);
      if (!e.ctrlKey && !e.altKey && !e.metaKey && !bareFunctionKey) {
        setError(
          pick(
            lang,
            'أضف Ctrl أو Alt أو Win مع المفتاح (أو استخدم مفتاحًا وظيفيًا F1–F24).',
            'Add Ctrl, Alt, or Win to the key (or use a function key F1–F24).',
          ),
        );
        return;
      }

      const combo = buildShortcutCombo(e, key);
      setRecording(false);
      setPreview('');
      setError(null);
      void applyCombo(combo);
    };

    const onKeyUp = (e: KeyboardEvent) => {
      if (isModifierCode(e.code)) setPreview(modifierPreview(e));
    };

    window.addEventListener('keydown', onKeyDown, true);
    window.addEventListener('keyup', onKeyUp, true);
    return () => {
      window.removeEventListener('keydown', onKeyDown, true);
      window.removeEventListener('keyup', onKeyUp, true);
    };
  }, [recording, lang, applyCombo]);

  const startRecording = () => {
    if (busy) return;
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
    setError(null);
    setPreview('');
    setRecording(true);
  };

  const cancelRecording = () => {
    setRecording(false);
    setPreview('');
    setError(null);
    recordBtnRef.current?.focus();
  };

  const resetDefault = () => {
    if (busy || recording) return;
    void applyCombo(DEFAULT_SHORTCUT);
  };

  const parts = current.split('+').map((p) => p.trim()).filter(Boolean);
  const active = Boolean(shortcut?.active);

  return (
    <div className="flex flex-col gap-gutter-sm shrink-0">
      <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
        <div className="flex flex-col gap-0.5">
          <span className="font-label text-label-md text-on-surface">
            {pick(lang, 'اختصار مشغّل الأوامر', 'Command Launcher Shortcut')}
          </span>
          <span className="font-label text-label-sm text-on-surface-variant">
            {pick(
              lang,
              'اضغط زر التسجيل ثم نفّذ التركيبة على لوحة المفاتيح. Esc للإلغاء.',
              'Press Record, then play the combo on your keyboard. Esc cancels.',
            )}
          </span>
        </div>
        <span
          className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm border font-label text-label-sm shrink-0 ${
            recording
              ? 'bg-warning/15 text-warning border-warning'
              : active
                ? 'bg-primary-container text-on-primary-container border-primary'
                : 'bg-surface-container-low border-outline text-on-surface-variant'
          }`}
        >
          <Icon
            name={recording ? 'radio_button_checked' : active ? 'check_circle' : 'error'}
            className="text-label-md"
          />
          <span>
            {recording
              ? pick(lang, 'جارٍ التسجيل...', 'Listening...')
              : active
                ? pick(lang, 'الخطاف العام نشط', 'Global hook active')
                : pick(lang, 'محلي فقط (الخطاف العام غير نشط)', 'Local only (global hook inactive)')}
          </span>
        </span>
      </div>

      {/* Keycap display */}
      <div
        className={`p-gutter-md rounded-md bg-surface-container-low border flex flex-wrap items-center justify-between gap-gutter-md transition-colors duration-state-change ${
          recording ? 'border-warning' : 'border-outline'
        }`}
      >
        <div className="flex flex-wrap items-center gap-gutter-xs" dir="ltr">
          {parts.map((part, idx) => (
            <span key={`${part}-${idx}`} className="inline-flex items-center gap-1">
              {idx > 0 ? (
                <span className="font-mono text-title-md text-on-surface-variant" aria-hidden="true">
                  +
                </span>
              ) : null}
              <kbd className="px-gutter-sm py-1 rounded-sm bg-surface-container border border-outline-variant font-mono text-mono-md text-secondary shadow-[0_2px_0_0_rgb(var(--color-outline))]">
                {part}
              </kbd>
            </span>
          ))}
        </div>

        <span
          className={`font-mono text-mono-sm min-h-[1.25rem] ${
            recording ? 'text-warning' : 'text-on-surface-variant'
          }`}
          dir="ltr"
        >
          {recording
            ? preview || pick(lang, 'اضغط تركيبة المفاتيح الآن...', 'Press your combo now...')
            : current}
        </span>
      </div>

      {/* Status / error hints */}
      {shortcut?.error && !active && !recording ? (
        <div className="px-gutter-sm py-gutter-xs rounded-sm bg-warning/10 border border-warning font-label text-label-sm text-warning flex items-start gap-gutter-xs">
          <Icon name="info" className="text-label-lg shrink-0" />
          <span className="break-words">{shortcut.error}</span>
        </div>
      ) : null}
      {error ? (
        <div
          className="px-gutter-sm py-gutter-xs rounded-sm bg-error-container/40 border border-error font-label text-label-sm text-on-error-container flex items-start gap-gutter-xs"
          role="alert"
        >
          <Icon name="error" className="text-title-md text-error shrink-0" />
          <span className="break-words">{error}</span>
        </div>
      ) : null}

      {/* Controls */}
      <div className="flex flex-wrap items-center gap-gutter-sm">
        <button
          ref={recordBtnRef}
          type="button"
          disabled={busy}
          onClick={recording ? cancelRecording : startRecording}
          className={`inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-xs rounded-sm font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50 ${
            recording
              ? 'bg-error text-on-error hover:bg-error/85'
              : 'bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container'
          }`}
        >
          <Icon name={recording ? 'stop_circle' : 'keyboard'} className="text-title-md" />
          <span>
            {recording
              ? pick(lang, 'إيقاف التسجيل (Esc)', 'Stop recording (Esc)')
              : pick(lang, 'تسجيل اختصار جديد', 'Record new shortcut')}
          </span>
        </button>
        <button
          type="button"
          disabled={busy || recording}
          onClick={resetDefault}
          className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
        >
          <Icon name="restart_alt" className="text-title-md text-secondary" />
          <span>{pick(lang, 'الافتراضي Win+Space', 'Default Win+Space')}</span>
        </button>
        <span className="font-mono text-mono-sm text-on-surface-variant">
          {pick(lang, 'مفاتيح مسموحة: A–Z، 0–9، F1–F24، Space، أسهم، رموز', 'Allowed: A–Z, 0–9, F1–F24, Space, arrows, symbols')}
        </span>
      </div>
    </div>
  );
}
