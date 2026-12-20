// First-launch onboarding (`أهلاً بك في راصد — اسمك إيه؟`) and the clickable
// profile chip editor. The backend skips onboarding when RASD_TEST_HOME is set
// or `user_name_onboarded` is already truthy.

import { useEffect, useRef, useState, type FormEvent } from 'react';
import { pick } from '../../lib/i18n';
import { useAppStore } from '../../stores/app';
import { useQuestStore } from '../../stores/questStore';
import { Icon } from '../../components/Icon';

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

interface NameFormProps {
  mode: 'onboarding' | 'edit';
  initialName: string;
  onCancel?: () => void;
}

function NameForm({ mode, initialName, onCancel }: NameFormProps) {
  const lang = useAppStore((s) => s.lang);
  const submitName = useQuestStore((s) => s.submitName);
  const [name, setName] = useState(initialName);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => inputRef.current?.focus(), 30);
    return () => window.clearTimeout(timer);
  }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const trimmed = name.trim();
    if (!trimmed) {
      setError(pick(lang, 'اكتب اسمك أولاً.', 'Please enter your name first.'));
      return;
    }
    if ([...trimmed].length > 60) {
      setError(
        pick(lang, 'الاسم طويل جداً (60 حرفاً كحد أقصى).', 'Name is too long (max 60 characters).'),
      );
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await submitName(trimmed);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const isOnboarding = mode === 'onboarding';

  return (
    <div
      className="fixed inset-0 z-[86] flex items-center justify-center bg-surface/75 backdrop-blur-sm p-gutter-md"
      role="dialog"
      aria-modal="true"
      aria-labelledby="rasd-name-modal-title"
      data-modal={isOnboarding ? 'onboarding' : 'profile-edit'}
    >
      <form
        onSubmit={(e) => void submit(e)}
        className="w-full max-w-md rounded-md bg-surface-container border border-secondary p-gutter-lg flex flex-col gap-gutter-md animate-surface-enter"
      >
        <div className="flex items-start gap-gutter-md">
          <div className="w-12 h-12 rounded-full bg-secondary-container text-on-secondary-container flex items-center justify-center shrink-0">
            <Icon name={isOnboarding ? 'waving_hand' : 'badge'} className="text-headline-md" />
          </div>
          <div className="flex flex-col gap-1 min-w-0">
            <h2
              id="rasd-name-modal-title"
              className="font-title text-headline-md text-on-surface"
            >
              {isOnboarding
                ? pick(lang, 'أهلاً بك في راصد — اسمك إيه؟', "Welcome to Rasd — what's your name?")
                : pick(lang, 'تعديل اسمك', 'Edit your name')}
            </h2>
            <p className="font-body text-body-md text-on-surface-variant leading-relaxed">
              {isOnboarding
                ? pick(
                    lang,
                    'هنستخدم اسمك في شريط الحالة ومهام اليوم، وتقدر تعدّله في أي وقت بالضغط على شريحتك أسفل الشاشة.',
                    "We'll use your name in the telemetry bar and daily quests. You can change it anytime by clicking your chip at the bottom.",
                  )
                : pick(
                    lang,
                    'اكتب الاسم الجديد الذي يظهر في شريط الحالة.',
                    'Enter the new name shown in the bottom telemetry bar.',
                  )}
            </p>
          </div>
        </div>

        <div className="flex flex-col gap-gutter-xs">
          <label htmlFor="rasd-profile-name-input" className="sr-only">
            {pick(lang, 'اسمك', 'Your name')}
          </label>
          <input
            id="rasd-profile-name-input"
            ref={inputRef}
            type="text"
            value={name}
            maxLength={60}
            disabled={busy}
            onChange={(e) => {
              setName(e.target.value);
              if (error) setError(null);
            }}
            placeholder={pick(lang, 'اكتب اسمك...', 'Type your name...')}
            className="w-full rounded bg-surface-container-low border border-outline px-gutter-md py-gutter-sm font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none disabled:opacity-60"
          />
          {error ? (
            <p className="font-label text-label-sm text-error" role="alert">
              {error}
            </p>
          ) : null}
        </div>

        <div className="flex items-center justify-end gap-gutter-sm flex-wrap">
          {!isOnboarding && onCancel ? (
            <button
              type="button"
              onClick={onCancel}
              disabled={busy}
              className="px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant font-label text-label-md transition-colors disabled:opacity-50 cursor-pointer"
            >
              {pick(lang, 'إلغاء', 'Cancel')}
            </button>
          ) : null}
          <button
            type="submit"
            disabled={busy || !name.trim()}
            className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors duration-state-change disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
          >
            <Icon name={busy ? 'hourglass_top' : isOnboarding ? 'rocket_launch' : 'save'} className="text-label-lg" />
            <span>
              {busy
                ? pick(lang, 'جارٍ الحفظ...', 'Saving...')
                : isOnboarding
                  ? pick(lang, 'يلا نبدأ', "Let's Go")
                  : pick(lang, 'حفظ الاسم', 'Save Name')}
            </span>
          </button>
        </div>
      </form>
    </div>
  );
}

export function OnboardingModal() {
  const profile = useQuestStore((s) => s.profile);
  const hydrated = useQuestStore((s) => s.hydrated);
  if (!hydrated || !profile || profile.onboarded) return null;
  return <NameForm mode="onboarding" initialName={profile.name ?? ''} />;
}

export function ProfileEditModal() {
  const nameEditorOpen = useQuestStore((s) => s.nameEditorOpen);
  const profile = useQuestStore((s) => s.profile);
  const closeNameEditor = useQuestStore((s) => s.closeNameEditor);
  if (!nameEditorOpen) return null;
  return (
    <NameForm mode="edit" initialName={profile?.name ?? ''} onCancel={closeNameEditor} />
  );
}
