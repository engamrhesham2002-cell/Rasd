// Security modal: enable / change / remove the welcome-screen password using the
// real Rust PBKDF2 commands through `bridge.security`. Synchronises the global
// `passwordEnabled` flag and DB status after every mutation.

import { useState, type FormEvent } from 'react';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import { useAppStore } from '../../stores/app';
import { Icon } from '../../components/Icon';
import { Modal } from '../../components/Modal';

const MIN_LENGTH = 4;

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export function SecurityModal() {
  const lang = useAppStore((s) => s.lang);
  const setModal = useAppStore((s) => s.setModal);
  const passwordEnabled = useAppStore((s) => s.passwordEnabled);
  const setPasswordEnabled = useAppStore((s) => s.setPasswordEnabled);
  const refreshDbStatus = useAppStore((s) => s.refreshDbStatus);
  const pushToast = useAppStore((s) => s.pushToast);

  const [mode, setMode] = useState<'change' | 'remove'>('change');
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const close = () => setModal(null);

  const clearFields = () => {
    setCurrent('');
    setNext('');
    setConfirm('');
  };

  const validateNew = (): string | null => {
    if (next.length < MIN_LENGTH) {
      return pick(
        lang,
        `كلمة المرور يجب أن تكون ${MIN_LENGTH} أحرف على الأقل.`,
        `Password must be at least ${MIN_LENGTH} characters.`,
      );
    }
    if (next !== confirm) {
      return pick(lang, 'تأكيد كلمة المرور غير مطابق.', 'Password confirmation does not match.');
    }
    return null;
  };

  const enablePassword = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const validation = validateNew();
    if (validation) {
      setError(validation);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await bridge.security.store(next);
      setPasswordEnabled(true);
      await refreshDbStatus();
      clearFields();
      pushToast(
        'success',
        pick(lang, 'تم تفعيل قفل كلمة المرور على شاشة الترحيب', 'Password lock enabled on the welcome screen'),
      );
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const changePassword = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    if (!current) {
      setError(pick(lang, 'أدخل كلمة المرور الحالية.', 'Enter the current password.'));
      return;
    }
    const validation = validateNew();
    if (validation) {
      setError(validation);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const ok = await bridge.security.verify(current);
      if (!ok) {
        setError(pick(lang, 'كلمة المرور الحالية غير صحيحة.', 'The current password is incorrect.'));
        return;
      }
      await bridge.security.store(next);
      await refreshDbStatus();
      clearFields();
      pushToast('success', pick(lang, 'تم تغيير كلمة المرور بنجاح', 'Password changed successfully'));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const removePassword = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    if (!current) {
      setError(pick(lang, 'أدخل كلمة المرور الحالية للتأكيد.', 'Enter the current password to confirm.'));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const ok = await bridge.security.verify(current);
      if (!ok) {
        setError(pick(lang, 'كلمة المرور الحالية غير صحيحة.', 'The current password is incorrect.'));
        return;
      }
      await bridge.security.clear();
      setPasswordEnabled(false);
      await refreshDbStatus();
      clearFields();
      setMode('change');
      pushToast(
        'success',
        pick(lang, 'تمت إزالة قفل كلمة المرور', 'Password lock removed'),
      );
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const inputClass =
    'w-full rounded bg-surface border border-outline px-gutter-md py-gutter-sm font-mono text-mono-md text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none disabled:opacity-60';

  return (
    <Modal
      title={pick(lang, 'حماية البرنامج', 'Security & Password')}
      subtitle="security --password --pbkdf2"
      icon="shield"
      iconClass={passwordEnabled ? 'text-primary' : 'text-warning'}
      onClose={close}
      maxWidthClass="max-w-lg"
      footer={
        <button
          type="button"
          onClick={close}
          disabled={busy}
          className="px-gutter-md py-gutter-xs rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-outline-variant font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
        >
          {pick(lang, 'إغلاق', 'Close')}
        </button>
      }
    >
      {/* Status banner */}
      <div
        className={`p-gutter-md rounded-md border flex items-start gap-gutter-sm ${
          passwordEnabled
            ? 'bg-primary-container/40 border-primary'
            : 'bg-surface-container-low border-outline'
        }`}
      >
        <Icon
          name={passwordEnabled ? 'lock' : 'lock_open'}
          className={`text-display-md shrink-0 ${passwordEnabled ? 'text-primary' : 'text-on-surface-variant'}`}
        />
        <div className="flex flex-col gap-0.5 min-w-0">
          <span className="font-label text-label-md text-on-surface">
            {passwordEnabled
              ? pick(lang, 'قفل كلمة المرور مُفعّل', 'Password lock is enabled')
              : pick(lang, 'قفل كلمة المرور متوقف', 'Password lock is off')}
          </span>
          <span className="font-label text-label-sm text-on-surface-variant">
            {passwordEnabled
              ? pick(
                  lang,
                  'سيُطلب إدخال كلمة المرور قبل بدء الإقلاع من شاشة الترحيب.',
                  'The password is required before booting from the welcome screen.',
                )
              : pick(
                  lang,
                  'فعّل كلمة المرور لحماية الدخول إلى منظومة راصد على هذا الجهاز.',
                  'Enable a password to protect access to RASD on this device.',
                )}
          </span>
        </div>
      </div>

      {error ? (
        <div
          className="p-gutter-sm rounded bg-error-container/40 border border-error text-on-error-container font-label text-label-sm flex items-start gap-gutter-sm"
          role="alert"
        >
          <Icon name="error" className="text-title-md text-error shrink-0" />
          <span className="break-words">{error}</span>
        </div>
      ) : null}

      {!passwordEnabled ? (
        <form onSubmit={enablePassword} className="flex flex-col gap-gutter-sm">
          <label className="flex flex-col gap-gutter-xs">
            <span className="font-label text-label-md text-on-surface">
              {pick(lang, 'كلمة المرور الجديدة', 'New password')}
            </span>
            <input
              type="password"
              value={next}
              onChange={(e) => {
                setNext(e.target.value);
                if (error) setError(null);
              }}
              disabled={busy}
              autoComplete="new-password"
              placeholder={pick(lang, `على الأقل ${MIN_LENGTH} أحرف`, `At least ${MIN_LENGTH} characters`)}
              className={inputClass}
              dir="ltr"
            />
          </label>
          <label className="flex flex-col gap-gutter-xs">
            <span className="font-label text-label-md text-on-surface">
              {pick(lang, 'تأكيد كلمة المرور', 'Confirm password')}
            </span>
            <input
              type="password"
              value={confirm}
              onChange={(e) => {
                setConfirm(e.target.value);
                if (error) setError(null);
              }}
              disabled={busy}
              autoComplete="new-password"
              placeholder={pick(lang, 'أعد كتابة كلمة المرور', 'Re-enter the password')}
              className={inputClass}
              dir="ltr"
            />
          </label>
          <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
            PBKDF2-HMAC-SHA256 · SQLite WAL · min {MIN_LENGTH} chars
          </span>
          <div className="flex flex-wrap items-center justify-end gap-gutter-sm pt-gutter-xs">
            <button
              type="submit"
              disabled={busy}
              className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-xs rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
            >
              <Icon name={busy ? 'hourglass_top' : 'lock'} className="text-label-lg" />
              <span>{busy ? pick(lang, 'جارٍ الحفظ...', 'Saving...') : pick(lang, 'تفعيل كلمة المرور', 'Enable password')}</span>
            </button>
          </div>
        </form>
      ) : (
        <div className="flex flex-col gap-gutter-md">
          {/* Mode switch */}
          <div className="flex items-center gap-gutter-xs p-1 rounded-sm bg-surface-container-low border border-outline w-fit">
            <button
              type="button"
              onClick={() => {
                setMode('change');
                setError(null);
                clearFields();
              }}
              aria-pressed={mode === 'change'}
              className={`px-gutter-md py-gutter-xs rounded-sm font-label text-label-sm transition-colors duration-state-change cursor-pointer ${
                mode === 'change'
                  ? 'bg-primary text-on-primary'
                  : 'text-on-surface-variant hover:text-on-surface'
              }`}
            >
              {pick(lang, 'تغيير كلمة المرور', 'Change password')}
            </button>
            <button
              type="button"
              onClick={() => {
                setMode('remove');
                setError(null);
                clearFields();
              }}
              aria-pressed={mode === 'remove'}
              className={`px-gutter-md py-gutter-xs rounded-sm font-label text-label-sm transition-colors duration-state-change cursor-pointer ${
                mode === 'remove'
                  ? 'bg-error text-on-error'
                  : 'text-on-surface-variant hover:text-on-surface'
              }`}
            >
              {pick(lang, 'إزالة كلمة المرور', 'Remove password')}
            </button>
          </div>

          {mode === 'change' ? (
            <form onSubmit={changePassword} className="flex flex-col gap-gutter-sm">
              <label className="flex flex-col gap-gutter-xs">
                <span className="font-label text-label-md text-on-surface">
                  {pick(lang, 'كلمة المرور الحالية', 'Current password')}
                </span>
                <input
                  type="password"
                  value={current}
                  onChange={(e) => {
                    setCurrent(e.target.value);
                    if (error) setError(null);
                  }}
                  disabled={busy}
                  autoComplete="current-password"
                  className={inputClass}
                  dir="ltr"
                />
              </label>
              <label className="flex flex-col gap-gutter-xs">
                <span className="font-label text-label-md text-on-surface">
                  {pick(lang, 'كلمة المرور الجديدة', 'New password')}
                </span>
                <input
                  type="password"
                  value={next}
                  onChange={(e) => {
                    setNext(e.target.value);
                    if (error) setError(null);
                  }}
                  disabled={busy}
                  autoComplete="new-password"
                  placeholder={pick(lang, `على الأقل ${MIN_LENGTH} أحرف`, `At least ${MIN_LENGTH} characters`)}
                  className={inputClass}
                  dir="ltr"
                />
              </label>
              <label className="flex flex-col gap-gutter-xs">
                <span className="font-label text-label-md text-on-surface">
                  {pick(lang, 'تأكيد كلمة المرور الجديدة', 'Confirm new password')}
                </span>
                <input
                  type="password"
                  value={confirm}
                  onChange={(e) => {
                    setConfirm(e.target.value);
                    if (error) setError(null);
                  }}
                  disabled={busy}
                  autoComplete="new-password"
                  className={inputClass}
                  dir="ltr"
                />
              </label>
              <div className="flex flex-wrap items-center justify-end gap-gutter-sm pt-gutter-xs">
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-xs rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
                >
                  <Icon name={busy ? 'hourglass_top' : 'lock_reset'} className="text-label-lg" />
                  <span>{busy ? pick(lang, 'جارٍ التغيير...', 'Changing...') : pick(lang, 'تغيير كلمة المرور', 'Change password')}</span>
                </button>
              </div>
            </form>
          ) : (
            <form onSubmit={removePassword} className="flex flex-col gap-gutter-sm">
              <div className="px-gutter-sm py-gutter-xs rounded-sm bg-warning/10 border border-warning font-label text-label-sm text-warning flex items-start gap-gutter-xs">
                <Icon name="warning" className="text-title-md shrink-0" />
                <span>
                  {pick(
                    lang,
                    'إزالة القفل ستسمح بالدخول إلى المنظومة مباشرة من شاشة الترحيب دون كلمة مرور.',
                    'Removing the lock lets anyone enter the system from the welcome screen without a password.',
                  )}
                </span>
              </div>
              <label className="flex flex-col gap-gutter-xs">
                <span className="font-label text-label-md text-on-surface">
                  {pick(lang, 'كلمة المرور الحالية للتأكيد', 'Current password to confirm')}
                </span>
                <input
                  type="password"
                  value={current}
                  onChange={(e) => {
                    setCurrent(e.target.value);
                    if (error) setError(null);
                  }}
                  disabled={busy}
                  autoComplete="current-password"
                  className={inputClass}
                  dir="ltr"
                />
              </label>
              <div className="flex flex-wrap items-center justify-end gap-gutter-sm pt-gutter-xs">
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-xs rounded-sm bg-error text-on-error hover:bg-error/85 font-label text-label-md transition-colors duration-state-change cursor-pointer disabled:opacity-50"
                >
                  <Icon name={busy ? 'hourglass_top' : 'lock_open'} className="text-label-lg" />
                  <span>{busy ? pick(lang, 'جارٍ الإزالة...', 'Removing...') : pick(lang, 'إزالة كلمة المرور نهائيًا', 'Remove password permanently')}</span>
                </button>
              </div>
            </form>
          )}
        </div>
      )}
    </Modal>
  );
}
