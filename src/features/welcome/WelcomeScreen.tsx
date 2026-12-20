// Top-level Welcome & Password Lock screen — matches
// stitch_refs/rasd_omarchy_welcome_screen/code.html with live telemetry, real external
// links, the password-enabled SEC_LOCK prompt and the live LANG / CAPS indicators.

import { useEffect, useRef, useState, type FormEvent } from 'react';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import { useAppStore } from '../../stores/app';
import { usePrefsStore } from '../../stores/prefsStore';
import { Icon } from '../../components/Icon';
import { RasdLogoSvg } from '../../components/RasdLogoSvg';
import { WindowControls } from '../../components/WindowControls';

const GITHUB_URL = 'https://github.com/engamrhesham2002-cell/Rasd';
const LINKEDIN_URL = 'https://www.linkedin.com/in/amr-hesham-mahmoud-zaki';

function buildTelemetry(version: string): ReadonlyArray<{ label: string; value: string; accent?: boolean }> {
  return [
    { label: 'OS', value: `Rasd Engineering Core ${version} [Linux/Win32 Hybrid]` },
    { label: 'KERNEL', value: 'Rust + Tauri v2 Tiling Engine' },
    { label: 'SHELL', value: 'RASD Tiling UI' },
    { label: 'UPTIME', value: 'Ready for Operation', accent: true },
    { label: 'DEVELOPER', value: 'ENG. Amr Hesham [Alexandria, Egypt]' },
    { label: 'DATABASE', value: 'SQLite WAL Mode [Secure]' },
  ];
}

export function WelcomeScreen() {
  const lang = useAppStore((s) => s.lang);
  const appInfo = useAppStore((s) => s.appInfo);
  const c1 = useAppStore((s) => s.c1);
  const c2 = useAppStore((s) => s.c2);
  const passwordEnabled = useAppStore((s) => s.passwordEnabled);
  const keyboard = useAppStore((s) => s.keyboard);
  const enterHome = useAppStore((s) => s.enterHome);
  const startBoot = useAppStore((s) => s.startBoot);
  const pushToast = useAppStore((s) => s.pushToast);
  const reduceMotion = usePrefsStore((s) => s.uiPrefs.reduceMotion);
  const appVersion = appInfo?.version || 'v1.0.0';
  const telemetry = buildTelemetry(appVersion);

  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [verifying, setVerifying] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (passwordEnabled) inputRef.current?.focus();
  }, [passwordEnabled]);

  const launch = () => {
    if (useAppStore.getState().bootPhase !== 'idle') return;
    if (reduceMotion) enterHome();
    else startBoot();
  };

  const authenticate = async () => {
    if (verifying) return;
    if (!password.trim()) {
      setError(pick(lang, 'أدخل كلمة المرور أولًا', 'Enter your password first'));
      inputRef.current?.focus();
      return;
    }
    setVerifying(true);
    setError(null);
    try {
      const ok = await bridge.security.verify(password);
      if (ok) {
        setPassword('');
        launch();
      } else {
        setError(pick(lang, 'كلمة المرور غير صحيحة', 'Incorrect password'));
        inputRef.current?.focus();
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setVerifying(false);
    }
  };

  const handleCta = () => {
    if (passwordEnabled) {
      void authenticate();
    } else {
      launch();
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Enter' || e.repeat) return;
      if (useAppStore.getState().bootPhase !== 'idle') return;
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || tag === 'BUTTON' || target?.isContentEditable) {
        return;
      }
      e.preventDefault();
      if (passwordEnabled) void authenticate();
      else launch();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [passwordEnabled, password, verifying, lang, reduceMotion]);

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    void authenticate();
  };

  const openLink = (url: string) => {
    void bridge.platform.openExternal(url).catch((err) => {
      pushToast('error', `${pick(lang, 'تعذّر فتح الرابط', 'Could not open link')}: ${err instanceof Error ? err.message : String(err)}`);
    });
  };

  const kbLang = keyboard?.language?.toUpperCase() || 'EN';
  const capsOn = Boolean(keyboard?.capsLock);

  return (
    <div className="h-full overflow-y-auto bg-surface omarchy-grid-bg">
      <div className="min-h-full flex flex-col justify-between bg-transparent relative overflow-x-hidden">
        {/* 1. Minimal Omarchy top bar */}
        <header
          className="w-full px-gutter-lg pt-gutter-md drag-region"
          onDoubleClick={(e) => {
            if ((e.target as HTMLElement).closest('button')) return;
            void bridge.window.toggleMaximize().catch(() => undefined);
          }}
        >
          <div className="w-full px-gutter-md py-gutter-sm rounded-md bg-surface-container border border-outline flex flex-wrap items-center justify-between gap-gutter-md">
            <div className="flex items-center gap-gutter-sm" dir="ltr">
              <Icon name="terminal" className="text-secondary text-title-md" />
              <span className="font-mono text-mono-md text-on-surface">[RASD]</span>
              <span className="font-mono text-mono-sm text-secondary">{`SYSTEM://RASD_TERMINAL_${appVersion}`}</span>
            </div>
            <WindowControls />
          </div>
        </header>

        {/* 2. Hyprland tiled terminal window (Omarchy fastfetch boot) */}
        <main className="flex-1 flex items-center justify-center px-page-margin py-gutter-xl">
          <section
            aria-label={pick(lang, 'نافذة إقلاع نظام راصد', 'RASD System Boot Terminal')}
            className="w-full max-w-5xl rounded-md bg-surface-container border border-secondary flex flex-col overflow-hidden"
          >
            {/* Terminal titlebar */}
            <div className="px-gutter-lg py-gutter-md bg-surface-container-low border-b border-outline flex flex-wrap items-center justify-between gap-gutter-sm">
              <div className="flex items-center gap-gutter-sm" dir="ltr">
                <span className="w-2.5 h-2.5 rounded-full bg-primary" aria-hidden="true" />
                <span className="font-mono text-mono-md text-secondary">root@rasd:~$</span>
                <span className="font-mono text-mono-md text-on-surface">fastfetch --system-boot</span>
              </div>
            </div>

            {/* Terminal body */}
            <div className="p-gutter-xl flex flex-col gap-gutter-xl">
              {/* Top split: pixel RASD + fastfetch telemetry */}
              <div className="grid grid-cols-1 md:grid-cols-12 gap-gutter-xl items-center">
                <div className="md:col-span-5 flex flex-col items-start gap-gutter-md p-gutter-lg rounded-md bg-surface-container-low border border-outline">
                  <RasdLogoSvg c1={c1} c2={c2} className="w-full max-w-xs h-auto" title="RASD Pixel Block Wordmark" />
                  <div className="flex items-center justify-between w-full pt-gutter-sm border-t border-outline gap-gutter-sm">
                    <span className="font-headline text-title-md text-on-surface" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
                      {pick(lang, 'منظومة راصد الهندسية', 'RASD Engineering System')}
                    </span>
                    <span className="font-mono text-mono-sm text-secondary" dir="ltr">
                      {appVersion}
                    </span>
                  </div>
                  <div className="flex items-center gap-gutter-xs" aria-hidden="true">
                    <span className="w-4 h-2.5 rounded-sm bg-surface-container-highest border border-outline-variant" />
                    <span className="w-4 h-2.5 rounded-sm bg-primary" />
                    <span className="w-4 h-2.5 rounded-sm bg-secondary" />
                    <span className="w-4 h-2.5 rounded-sm bg-warning" />
                    <span className="w-4 h-2.5 rounded-sm bg-error" />
                    <span className="w-4 h-2.5 rounded-sm bg-on-surface" />
                  </div>
                </div>

                <div className="md:col-span-7 flex flex-col gap-gutter-sm" dir="ltr">
                  <div className="flex items-center gap-gutter-sm pb-gutter-xs border-b border-outline">
                    <span className="font-mono text-mono-md text-primary">eng.amr@rasd-command-center</span>
                  </div>
                  <dl className="grid grid-cols-1 gap-gutter-sm pt-gutter-xs">
                    {telemetry.map((row) => (
                      <div key={row.label} className="grid grid-cols-12 items-baseline gap-gutter-sm">
                        <dt className="col-span-4 sm:col-span-3 font-mono text-mono-md text-secondary">{row.label}</dt>
                        <dd
                          className={`col-span-8 sm:col-span-9 font-mono text-mono-md ${
                            row.accent ? 'text-primary' : 'text-on-surface'
                          }`}
                        >
                          {row.value}
                        </dd>
                      </div>
                    ))}
                  </dl>
                </div>
              </div>

              {/* External links */}
              <div className="flex flex-col gap-gutter-sm">
                <button
                  type="button"
                  onClick={() => openLink(GITHUB_URL)}
                  className="px-gutter-lg py-gutter-md rounded bg-surface-container-low border border-outline hover:border-secondary hover:bg-surface-container-high flex flex-wrap items-center justify-between gap-gutter-md transition-colors duration-state-change group cursor-pointer text-start"
                >
                  <span className="flex items-center gap-gutter-lg min-w-0">
                    <span className="font-mono text-mono-md text-secondary w-24 shrink-0" dir="ltr">
                      GITHUB:
                    </span>
                    <span
                      className="font-mono text-mono-md text-on-surface underline decoration-outline-variant group-hover:decoration-secondary truncate"
                      dir="ltr"
                    >
                      github.com/engamrhesham2002-cell/Rasd
                    </span>
                  </span>
                  <span className="font-mono text-mono-sm text-secondary shrink-0" dir="ltr">
                    [OPEN ↗]
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => openLink(LINKEDIN_URL)}
                  className="px-gutter-lg py-gutter-md rounded bg-surface-container-low border border-outline hover:border-secondary hover:bg-surface-container-high flex flex-wrap items-center justify-between gap-gutter-md transition-colors duration-state-change group cursor-pointer text-start"
                >
                  <span className="flex items-center gap-gutter-lg min-w-0">
                    <span className="font-mono text-mono-md text-secondary w-24 shrink-0" dir="ltr">
                      LINKEDIN:
                    </span>
                    <span
                      className="font-mono text-mono-md text-on-surface underline decoration-outline-variant group-hover:decoration-secondary truncate"
                      dir="ltr"
                    >
                      linkedin.com/in/amr-hesham-mahmoud-zaki
                    </span>
                  </span>
                  <span className="font-mono text-mono-sm text-secondary shrink-0" dir="ltr">
                    [OPEN ↗]
                  </span>
                </button>
              </div>

              {/* SEC_LOCK password prompt + live keyboard indicators */}
              <div className="p-gutter-md rounded bg-surface-container-low border border-outline flex flex-col gap-gutter-sm">
                <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
                  <div className="flex items-center gap-gutter-sm min-w-0">
                    <Icon name="lock" className="text-title-md text-secondary" />
                    <span className="font-mono text-mono-md text-secondary" dir="ltr">
                      SEC_LOCK // sudo --authenticate
                    </span>
                  </div>
                  <div className="flex items-center gap-gutter-xs font-mono text-mono-sm" dir="ltr">
                    <span
                      className={`px-gutter-sm py-0.5 rounded-sm border ${
                        kbLang === 'AR'
                          ? 'bg-primary-container text-on-primary-container border-primary'
                          : 'bg-surface-container text-on-surface-variant border-outline'
                      }`}
                    >
                      LANG: {kbLang === 'AR' ? 'AR' : 'EN'}
                    </span>
                    <span
                      className={`px-gutter-sm py-0.5 rounded-sm border ${
                        capsOn
                          ? 'bg-warning/20 text-warning border-warning'
                          : 'bg-surface-container text-on-surface-variant border-outline'
                      }`}
                    >
                      CAPS: {capsOn ? 'ON' : 'OFF'}
                    </span>
                  </div>
                </div>

                {passwordEnabled ? (
                  <form onSubmit={onSubmit} className="flex flex-wrap items-center gap-gutter-sm">
                    <label className="flex-1 min-w-[220px] flex items-center gap-gutter-sm px-gutter-md py-gutter-xs rounded bg-surface border border-outline focus-within:border-secondary">
                      <span className="font-mono text-mono-sm text-secondary shrink-0" dir="ltr">
                        $
                      </span>
                      <input
                        ref={inputRef}
                        id="sec-lock-password"
                        type="password"
                        value={password}
                        onChange={(e) => {
                          setPassword(e.target.value);
                          if (error) setError(null);
                        }}
                        placeholder={pick(lang, 'أدخل كلمة المرور للدخول...', 'Enter password to unlock...')}
                        autoComplete="current-password"
                        className="w-full bg-transparent border-0 p-0 py-gutter-xs font-mono text-mono-md text-on-surface placeholder:text-on-surface-variant focus:ring-0 focus:outline-none"
                        disabled={verifying}
                      />
                    </label>
                    <button
                      type="submit"
                      disabled={verifying}
                      className="px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary hover:bg-on-primary-container font-mono text-mono-md transition-colors duration-state-change cursor-pointer disabled:opacity-60"
                    >
                      {verifying
                        ? pick(lang, '[ جارٍ التحقق... ]', '[ VERIFYING... ]')
                        : pick(lang, '[ دخول ]', '[ AUTHENTICATE ]')}
                    </button>
                    {error ? (
                      <span className="w-full font-label text-label-sm text-error" role="alert">
                        {error}
                      </span>
                    ) : null}
                  </form>
                ) : (
                  <div className="font-label text-label-sm text-on-surface-variant">
                    {pick(
                      lang,
                      'الحماية بكلمة المرور غير مفعّلة — اضغط Enter للدخول، أو فعّلها من إعدادات الحماية.',
                      'Password protection is off — press Enter to continue, or enable it from Security settings.',
                    )}
                  </div>
                )}
              </div>

              {/* Action footer inside terminal */}
              <div className="pt-gutter-md border-t border-outline flex flex-wrap items-center justify-between gap-gutter-md">
                <div className="flex flex-wrap items-center gap-gutter-md">
                  <div className="flex items-center gap-gutter-xs">
                    <kbd className="px-gutter-sm py-gutter-xs rounded-sm bg-surface-container-high border border-outline-variant font-mono text-mono-sm text-on-surface">
                      ENTER
                    </kbd>
                    <span className="font-mono text-mono-sm text-on-surface-variant">
                      {pick(lang, 'بدء التشغيل', 'Boot Matrix Sequence')}
                    </span>
                  </div>
                  <div className="flex items-center gap-gutter-xs">
                    <kbd className="px-gutter-sm py-gutter-xs rounded-sm bg-surface-container-high border border-outline-variant font-mono text-mono-sm text-on-surface">
                      ALT+1..5
                    </kbd>
                    <span className="font-mono text-mono-sm text-on-surface-variant">
                      {pick(lang, 'تبديل مساحة العمل', 'Switch Workspace')}
                    </span>
                  </div>
                </div>

                <button
                  id="enter-btn"
                  type="button"
                  onClick={handleCta}
                  className="px-gutter-xl py-gutter-md rounded bg-primary text-on-primary hover:bg-on-primary-container font-mono text-mono-md flex items-center gap-gutter-sm transition-colors duration-state-change cursor-pointer"
                >
                  <Icon name="bolt" className="text-title-md" />
                  <span dir={lang === 'ar' ? 'rtl' : 'ltr'}>
                    {pick(lang, '[ تشغيل النظام // ENTER ]', '[ INITIALIZE_SYSTEM // ENTER ]')}
                  </span>
                </button>
              </div>
            </div>
          </section>
        </main>

        {/* 3. Omarchy bottom telemetry bar */}
        <footer className="w-full px-gutter-lg pb-gutter-md">
          <div className="w-full px-gutter-md py-gutter-xs rounded-md bg-surface-container border border-outline flex flex-wrap items-center justify-between gap-gutter-md">
            <span className="font-mono text-mono-sm text-on-surface-variant" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
              {pick(
                lang,
                'راصد // مركز قيادة المكتب الفني — الإسكندرية، مصر',
                'RASD // TECHNICAL OFFICE COMMAND CENTER — ALEXANDRIA, EG',
              )}
            </span>
            <span className="font-mono text-mono-sm text-primary" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
              {passwordEnabled
                ? pick(lang, 'محمي — أدخل كلمة المرور للدخول', 'SECURE — ENTER PASSWORD TO UNLOCK')
                : pick(lang, 'جاهز — اضغط Enter للدخول', 'READY — PRESS ENTER TO LAUNCH')}
            </span>
          </div>
        </footer>
      </div>
    </div>
  );
}
