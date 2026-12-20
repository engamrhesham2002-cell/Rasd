// Phase 7 — Google Workspace Hub: embedded child webviews for Google Calendar
// and Google Keep (desktop Tauri) with a persistent isolated profile, synced
// bounds, hide-not-destroy switching and honest fallback on browser/Android.
// Toolbar sits above the native webview bounds: Back, Calendar/Keep switcher,
// in-app search, open in browser and reload.

import { useCallback, useEffect, useRef, useState } from 'react';
import { bridge, isTauri } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import type { GoogleHubKind, HubBounds, TabItem } from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { useCloseStore } from '../../stores/closeStore';
import { usePhase6Store } from '../../stores/phase6Store';
import { useQuestStore } from '../../stores/questStore';
import { useTabsStore } from '../../stores/tabsStore';
import { useUpdaterStore } from '../../stores/updaterStore';
import { Icon } from '../../components/Icon';

const HUB_URLS: Record<GoogleHubKind, string> = {
  calendar: 'https://calendar.google.com/calendar/u/0/r',
  keep: 'https://keep.google.com/',
};

const HUB_LABELS: Record<GoogleHubKind, { ar: string; en: string }> = {
  calendar: { ar: 'تقويم Google', en: 'Google Calendar' },
  keep: { ar: 'ملاحظات Google Keep', en: 'Google Keep' },
};

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function toast(kind: 'info' | 'success' | 'warning' | 'error', ar: string, en: string): void {
  const s = useAppStore.getState();
  s.pushToast(kind, pick(s.lang, ar, en));
}

function hubKindOf(tab: TabItem): GoogleHubKind {
  if (tab.hubKind === 'keep') return 'keep';
  if (tab.hubKind === 'calendar') return 'calendar';
  return /keep\.google\.com/i.test(tab.target ?? '') ? 'keep' : 'calendar';
}

function openExternalSafe(url: string): void {
  bridge.platform.openExternal(url).catch((e) => {
    toast(
      'error',
      `تعذّر فتح الرابط في المتصفح: ${errorText(e)}`,
      `Could not open the link in your browser: ${errorText(e)}`,
    );
  });
}

/** Any overlay/modal that must visually cover (and hide) the native child webview. */
function useHubBlocked(): boolean {
  const settingsOpen = useAppStore((s) => s.settingsOpen);
  const modal = useAppStore((s) => s.modal);
  const bookmarksManagerOpen = useAppStore((s) => s.bookmarksManagerOpen);
  const launcherOpen = useAppStore((s) => s.launcherOpen);
  const p6LogMap = usePhase6Store((s) => s.logMap);
  const p6Relations = usePhase6Store((s) => s.relations);
  const p6QuickPrint = usePhase6Store((s) => s.quickPrint);
  const p6Sync = usePhase6Store((s) => s.sync);
  const p6Embedded = usePhase6Store((s) => s.embeddedOverlay);
  const drawerOpen = useQuestStore((s) => s.drawerOpen);
  const nameEditorOpen = useQuestStore((s) => s.nameEditorOpen);
  const hydrated = useQuestStore((s) => s.hydrated);
  const profile = useQuestStore((s) => s.profile);
  const closeRequested = useCloseStore((s) => s.closeRequested);
  const updateModalOpen = useUpdaterStore((s) => s.modalOpen);
  const onboarding = hydrated && profile !== null && !profile.onboarded;
  return Boolean(
    settingsOpen ||
      modal ||
      bookmarksManagerOpen ||
      launcherOpen ||
      p6LogMap ||
      p6Relations ||
      p6QuickPrint ||
      p6Sync ||
      p6Embedded ||
      drawerOpen ||
      nameEditorOpen ||
      onboarding ||
      closeRequested ||
      updateModalOpen,
  );
}

function measureBounds(el: HTMLElement | null): HubBounds | null {
  if (!el) return null;
  const rect = el.getBoundingClientRect();
  if (rect.width < 1 || rect.height < 1) return null;
  return {
    x: Math.round(rect.left),
    y: Math.round(rect.top),
    width: Math.round(rect.width),
    height: Math.round(rect.height),
  };
}

function sameBounds(a: HubBounds | null, b: HubBounds | null): boolean {
  if (!a || !b) return false;
  return a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height;
}

export function GoogleHubPage({ tab }: { tab: TabItem }) {
  const lang = useAppStore((s) => s.lang);
  const setLauncherOpen = useAppStore((s) => s.setLauncherOpen);
  const openGoogleHubTab = useTabsStore((s) => s.openGoogleHubTab);
  const desktop = isTauri();
  const blocked = useHubBlocked();
  const kind = hubKindOf(tab);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const openedRef = useRef(false);
  const lastBoundsRef = useRef<HubBounds | null>(null);
  const [opened, setOpened] = useState(false);
  const [hubError, setHubError] = useState<string | null>(null);
  const [retryNonce, setRetryNonce] = useState(0);

  // Open the native child webview when active, hide on overlays/unmount/switch.
  useEffect(() => {
    if (!desktop) return;
    if (blocked) {
      openedRef.current = false;
      setOpened(false);
      void bridge.hub.hide(kind).catch(() => undefined);
      return;
    }
    let alive = true;
    let frame = 0;
    let timer = 0;
    const start = () => {
      frame = requestAnimationFrame(() => {
        if (!alive) return;
        const bounds = measureBounds(containerRef.current);
        if (!bounds) {
          // Layout not ready yet — retry once on the next frame.
          timer = window.setTimeout(start, 60);
          return;
        }
        lastBoundsRef.current = bounds;
        void bridge.hub
          .open(kind, bounds)
          .then(() => {
            if (!alive) return;
            openedRef.current = true;
            setOpened(true);
            setHubError(null);
          })
          .catch((e) => {
            if (!alive) return;
            openedRef.current = false;
            setOpened(false);
            setHubError(errorText(e));
          });
      });
    };
    start();
    return () => {
      alive = false;
      cancelAnimationFrame(frame);
      window.clearTimeout(timer);
      openedRef.current = false;
      // Hide (never destroy) the child webview when leaving this tab or overlay.
      void bridge.hub.hide(kind).catch(() => undefined);
    };
  }, [desktop, blocked, kind, retryNonce]);

  // Keep the child webview bounds glued to the container on resize/layout changes.
  const syncBoundsNow = useCallback(() => {
    if (!desktop || blocked || !openedRef.current) return;
    const bounds = measureBounds(containerRef.current);
    if (!bounds || sameBounds(bounds, lastBoundsRef.current)) return;
    lastBoundsRef.current = bounds;
    void bridge.hub.syncBounds(kind, bounds).catch(() => undefined);
  }, [desktop, blocked, kind]);

  useEffect(() => {
    if (!desktop || blocked) return;
    const el = containerRef.current;
    if (!el) return;
    let frame = 0;
    let settle = 0;
    const schedule = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => syncBoundsNow());
    };
    const observer = new ResizeObserver(schedule);
    observer.observe(el);
    window.addEventListener('resize', schedule);
    // Catch late layout settling (fonts/toolbar wrap) shortly after opening.
    settle = window.setTimeout(schedule, 250);
    schedule();
    return () => {
      cancelAnimationFrame(frame);
      window.clearTimeout(settle);
      observer.disconnect();
      window.removeEventListener('resize', schedule);
    };
  }, [desktop, blocked, syncBoundsNow]);

  const url = HUB_URLS[kind];
  const title = pick(lang, HUB_LABELS[kind].ar, HUB_LABELS[kind].en);

  const handleBack = () => {
    if (!desktop) return;
    void bridge.hub
      .back(kind)
      .then(() => bridge.hub.focus(kind))
      .catch((e) => toast('error', `تعذّر الرجوع للخلف: ${errorText(e)}`, `Could not go back: ${errorText(e)}`));
  };

  const handleReload = () => {
    if (!desktop) return;
    void bridge.hub
      .reload(kind)
      .then(() => bridge.hub.focus(kind))
      .catch((e) =>
        toast('error', `تعذّر إعادة تحميل الصفحة: ${errorText(e)}`, `Could not reload the page: ${errorText(e)}`),
      );
  };

  const switchKind = (next: GoogleHubKind) => {
    if (next === kind) return;
    openGoogleHubTab(next);
  };

  const retry = () => {
    setHubError(null);
    setRetryNonce((n) => n + 1);
  };

  const renderFallback = (error: string | null) => {
    const other: GoogleHubKind = kind === 'calendar' ? 'keep' : 'calendar';
    return (
      <div className="h-full w-full flex items-center justify-center p-gutter-lg overflow-auto">
        <div className="max-w-lg w-full rounded-md bg-surface-container-low border border-outline p-gutter-lg flex flex-col gap-gutter-md">
          <div className="flex items-center gap-gutter-sm">
            <div className="w-10 h-10 rounded-full bg-secondary-container text-on-secondary-container flex items-center justify-center shrink-0">
              <Icon name={kind === 'calendar' ? 'calendar_month' : 'lightbulb'} className="text-title-md" />
            </div>
            <div className="flex flex-col min-w-0">
              <h2 className="font-title text-title-md text-on-surface truncate">{title}</h2>
              <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
                Google Workspace Hub
              </span>
            </div>
          </div>

          <p className="font-body text-body-md text-on-surface-variant leading-relaxed">
            {desktop
              ? pick(
                  lang,
                  'تعذّر فتح نافذة Google Workspace Hub المدمجة داخل راصد. يمكنك فتح الصفحة في المتصفح الخارجي أو إعادة المحاولة.',
                  'The embedded Google Workspace Hub webview could not be opened inside Rasd. You can open the page in your browser or retry.',
                )
              : pick(
                  lang,
                  'Google Workspace Hub يعرض Google Calendar وGoogle Keep داخل نوافذ راصد الفرعية المعزولة بملف تعريف دائم. هذه الميزة تعمل على تطبيق سطح المكتب فقط.',
                  'Google Workspace Hub embeds Google Calendar and Google Keep in isolated Rasd child webviews with a persistent profile. This feature runs in the desktop app only.',
                )}
          </p>

          <div className="px-gutter-sm py-gutter-xs rounded-sm bg-surface-container border border-dashed border-outline-variant font-mono text-mono-sm text-on-surface-variant flex items-center gap-gutter-xs">
            <Icon name="desktop_windows" className="text-label-lg text-secondary shrink-0" />
            <span dir="ltr">Requires the Rasd desktop runtime.</span>
          </div>

          {error ? (
            <div className="px-gutter-sm py-gutter-xs rounded-sm bg-error-container/30 border border-error text-error font-label text-label-sm break-words">
              {error}
            </div>
          ) : null}

          <div className="flex items-center gap-gutter-sm flex-wrap">
            <button
              type="button"
              onClick={() => openExternalSafe(url)}
              className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors cursor-pointer"
            >
              <Icon name="open_in_new" className="text-label-lg" />
              <span>{pick(lang, `فتح ${title} في المتصفح`, `Open ${title} in browser`)}</span>
            </button>
            <button
              type="button"
              onClick={() => openExternalSafe(HUB_URLS[other])}
              className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:border-outline-variant transition-colors cursor-pointer"
            >
              <Icon name="open_in_new" className="text-label-lg text-on-surface-variant" />
              <span>
                {pick(
                  lang,
                  `فتح ${HUB_LABELS[other].ar}`,
                  `Open ${HUB_LABELS[other].en}`,
                )}
              </span>
            </button>
            {desktop && error ? (
              <button
                type="button"
                onClick={retry}
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface font-label text-label-md hover:border-outline-variant transition-colors cursor-pointer"
              >
                <Icon name="refresh" className="text-label-lg text-secondary" />
                <span>{pick(lang, 'إعادة المحاولة', 'Retry')}</span>
              </button>
            ) : null}
          </div>
        </div>
      </div>
    );
  };

  const toolbarBtn =
    'inline-flex items-center gap-gutter-xs px-gutter-sm py-1 rounded-sm border font-label text-label-sm transition-colors duration-state-change cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed';

  return (
    <div
      className="h-full min-h-0 flex flex-col rounded-md bg-surface-container border border-outline overflow-hidden"
      data-google-hub={kind}
    >
      {/* Toolbar — stays visible above the native child webview */}
      <div className="flex flex-wrap items-center justify-between gap-gutter-xs px-gutter-sm py-gutter-xs bg-surface-container-low border-b border-outline shrink-0">
        <div className="flex items-center gap-gutter-xs min-w-0 flex-wrap">
          <button
            type="button"
            onClick={handleBack}
            disabled={!desktop}
            title={
              desktop
                ? pick(lang, 'رجوع', 'Back')
                : 'Requires the Rasd desktop runtime.'
            }
            aria-label={pick(lang, 'رجوع', 'Back')}
            className={`${toolbarBtn} bg-surface-container border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant`}
          >
            <Icon name={lang === 'ar' ? 'arrow_forward' : 'arrow_back'} className="text-label-lg" />
            <span>{pick(lang, 'رجوع', 'Back')}</span>
          </button>

          <div
            className="inline-flex items-center rounded-sm border border-outline bg-surface-container p-0.5"
            role="tablist"
            aria-label={pick(lang, 'تبديل خدمة Google', 'Switch Google service')}
          >
            {(['calendar', 'keep'] as const).map((k) => {
              const active = k === kind;
              return (
                <button
                  key={k}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => switchKind(k)}
                  className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm font-label text-label-sm transition-colors cursor-pointer ${
                    active
                      ? 'bg-secondary-container text-on-secondary-container'
                      : 'text-on-surface-variant hover:text-on-surface'
                  }`}
                >
                  <Icon name={k === 'calendar' ? 'calendar_month' : 'lightbulb'} className="text-label-md" />
                  <span>{k === 'calendar' ? pick(lang, 'التقويم', 'Calendar') : 'Keep'}</span>
                </button>
              );
            })}
          </div>

          <span className="font-mono text-mono-sm text-secondary truncate max-w-[220px]" dir="ltr">
            {title}
          </span>
        </div>

        <div className="flex items-center gap-gutter-xs flex-wrap">
          <button
            type="button"
            onClick={() => setLauncherOpen(true)}
            title={pick(lang, 'ابحث في ملفات ومشاريع راصد', 'Search Rasd files and projects')}
            className={`${toolbarBtn} bg-surface-container border-outline text-on-surface hover:border-secondary`}
          >
            <Icon name="search" className="text-label-lg text-secondary" />
            <span>{pick(lang, 'البحث في البرنامج', 'Search in app')}</span>
          </button>
          <button
            type="button"
            onClick={() => openExternalSafe(url)}
            title={pick(lang, 'فتح الصفحة الحالية في المتصفح الخارجي', 'Open this page in your browser')}
            className={`${toolbarBtn} bg-surface-container border-outline text-on-surface hover:border-outline-variant`}
          >
            <Icon name="open_in_new" className="text-label-lg text-on-surface-variant" />
            <span>{pick(lang, 'فتح في المتصفح', 'Open in browser')}</span>
          </button>
          <button
            type="button"
            onClick={handleReload}
            disabled={!desktop}
            title={
              desktop
                ? pick(lang, 'إعادة تحميل الصفحة', 'Reload page')
                : 'Requires the Rasd desktop runtime.'
            }
            className={`${toolbarBtn} bg-surface-container border-outline text-on-surface hover:border-outline-variant`}
          >
            <Icon name="refresh" className="text-label-lg text-secondary" />
            <span>{pick(lang, 'إعادة تحميل', 'Reload')}</span>
          </button>
        </div>
      </div>

      {/* Native child-webview bounds container */}
      <div ref={containerRef} className="relative flex-1 min-h-0 min-w-0 bg-surface overflow-hidden">
        {!desktop ? (
          renderFallback(null)
        ) : hubError ? (
          renderFallback(hubError)
        ) : !opened ? (
          <div className="h-full w-full flex items-center justify-center p-gutter-lg">
            <div className="flex items-center gap-gutter-sm text-on-surface-variant font-label text-label-md">
              <Icon name="progress_activity" className="text-title-md text-secondary animate-spin" />
              <span>
                {pick(lang, `جارٍ فتح ${title} داخل راصد...`, `Opening ${title} inside Rasd...`)}
              </span>
            </div>
          </div>
        ) : (
          <div className="h-full w-full flex items-center justify-center p-gutter-lg">
            <span className="font-label text-label-sm text-on-surface-variant">
              {pick(lang, 'نافذة Google Workspace Hub نشطة.', 'Google Workspace Hub webview is active.')}
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
