// Phase 7 — Settings panel for the 3 Daily Quest sync modes:
// 1) local (daily_quests.json + automatic rollover)
// 2) ics (pure-Rust RFC 5545 parser + 5-minute cache + Google Calendar settings)
// 3) google_oauth (Desktop OAuth loopback PKCE + Calendar/Tasks two-way sync)
// Every control performs a real bridge action; failures surface as toasts.

import { useCallback, useEffect, useState } from 'react';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import type { GoogleClientStatus, QuestStateDto, SyncMode } from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { useQuestStore } from '../../stores/questStore';
import { Icon } from '../../components/Icon';

const BTN_BASE =
  'inline-flex items-center justify-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm border font-label text-label-sm transition-colors duration-state-change disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer';
const BTN_PRIMARY =
  'bg-primary text-on-primary border-primary hover:bg-primary-container hover:text-on-primary-container';
const BTN_GHOST =
  'bg-surface-container border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant';
const BTN_DANGER =
  'bg-surface-container border-error text-error hover:bg-error hover:text-on-error';

const GOOGLE_SETUP_URLS = {
  console: 'https://console.cloud.google.com/',
  apis: 'https://console.cloud.google.com/apis/library',
  consent: 'https://console.cloud.google.com/apis/credentials/consent',
  credentials: 'https://console.cloud.google.com/apis/credentials',
  calendarSettings: 'https://calendar.google.com/calendar/u/0/r/settings',
} as const;

interface ModeOption {
  id: SyncMode;
  icon: string;
  titleAr: string;
  titleEn: string;
  descAr: string;
  descEn: string;
}

const MODES: readonly ModeOption[] = [
  {
    id: 'local',
    icon: 'storage',
    titleAr: 'محلي (SQLite)',
    titleEn: 'Local (SQLite)',
    descAr: 'المهام في daily_quests.json مع تدوير تلقائي كل يوم.',
    descEn: 'Tasks in daily_quests.json with automatic next-day rollover.',
  },
  {
    id: 'ics',
    icon: 'calendar_month',
    titleAr: 'تقويم ICS',
    titleEn: 'ICS Calendar',
    descAr: 'قراءة تقويم ICS ومزامنته تلقائيًا كل 5 دقائق.',
    descEn: 'Reads and caches an ICS feed every 5 minutes.',
  },
  {
    id: 'google_oauth',
    icon: 'cloud_sync',
    titleAr: 'Google OAuth',
    titleEn: 'Google OAuth',
    descAr: 'مزامنة ثنائية مع Google Tasks وGoogle Calendar.',
    descEn: 'Two-way sync with Google Tasks and Google Calendar.',
  },
];

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function toast(kind: 'info' | 'success' | 'warning' | 'error', ar: string, en: string): void {
  const s = useAppStore.getState();
  s.pushToast(kind, pick(s.lang, ar, en));
}

function normalizeMode(raw: string | null | undefined): SyncMode {
  return raw === 'ics' || raw === 'google_oauth' || raw === 'local' ? raw : 'local';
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

export function QuestSyncPanel() {
  const lang = useAppStore((s) => s.lang);
  const state = useQuestStore((s) => s.state);
  const storeError = useQuestStore((s) => s.error);
  const refreshState = useQuestStore((s) => s.refresh);
  const refreshCalendar = useQuestStore((s) => s.refreshCalendar);
  const applyState = useQuestStore((s) => s.applyState);

  const [modeBusy, setModeBusy] = useState(false);
  const [icsUrl, setIcsUrl] = useState(state?.icsUrl ?? '');
  const [icsSaving, setIcsSaving] = useState(false);
  const [calendarBusy, setCalendarBusy] = useState(false);

  const [google, setGoogle] = useState<GoogleClientStatus | null>(null);
  const [googleBusy, setGoogleBusy] = useState(false);
  const [connectPending, setConnectPending] = useState(false);
  const [clientIdInput, setClientIdInput] = useState('');
  const [clientSecretInput, setClientSecretInput] = useState('');

  const mode = normalizeMode(state?.syncMode);
  const connecting = connectPending || google?.connecting === true;
  const connected = google?.connected === true || state?.googleConnected === true;
  const googleEmail = google?.email ?? state?.googleEmail ?? null;

  const refreshGoogle = useCallback(async () => {
    try {
      const status = await bridge.google.clientStatus();
      setGoogle(status);
    } catch {
      // Status is informational; individual actions report their own errors.
    }
  }, []);

  useEffect(() => {
    void refreshGoogle();
  }, [refreshGoogle]);

  // Keep the ICS field in sync with persisted config after hydration/saves.
  useEffect(() => {
    setIcsUrl(state?.icsUrl ?? '');
  }, [state?.icsUrl]);

  // Refresh client/connection status after sync state changes.
  useEffect(() => {
    void refreshGoogle();
  }, [refreshGoogle, state?.googleConnected, state?.googleLastSyncAt, state?.syncMode]);

  const selectMode = async (next: SyncMode) => {
    if (modeBusy || next === mode) return;
    setModeBusy(true);
    try {
      await bridge.config.setKey('sync_mode', next);
      await refreshState();
      const latest = useQuestStore.getState().state;
      if (next === 'ics' && latest?.icsConfigured) {
        await refreshCalendar();
      } else if (next === 'google_oauth' && (latest?.googleConnected || google?.connected)) {
        await refreshCalendar();
      }
      void refreshGoogle();
    } catch (e) {
      toast(
        'error',
        `تعذّر تغيير وضع المزامنة: ${errorText(e)}`,
        `Could not change sync mode: ${errorText(e)}`,
      );
    } finally {
      setModeBusy(false);
    }
  };

  const saveIcsUrl = async () => {
    const trimmed = icsUrl.trim();
    if (!trimmed) {
      toast('warning', 'أدخل رابط تقويم ICS أولاً.', 'Enter the ICS calendar URL first.');
      return;
    }
    setIcsSaving(true);
    try {
      await bridge.config.setKey('ics_url', trimmed);
      await refreshState();
      if (mode === 'ics') {
        await refreshCalendar();
      } else {
        toast(
          'success',
          'تم حفظ رابط ICS. اختر وضع «تقويم ICS» للمزامنة.',
          'ICS URL saved. Choose "ICS Calendar" mode to sync it.',
        );
      }
    } catch (e) {
      toast(
        'error',
        `تعذّر حفظ رابط ICS: ${errorText(e)}`,
        `Could not save the ICS URL: ${errorText(e)}`,
      );
    } finally {
      setIcsSaving(false);
    }
  };

  const handleCalendarRefresh = async () => {
    if (calendarBusy) return;
    setCalendarBusy(true);
    try {
      await refreshCalendar();
    } finally {
      setCalendarBusy(false);
    }
  };

  const saveManualClient = async () => {
    const id = clientIdInput.trim();
    const secret = clientSecretInput.trim();
    if (!id || !secret) {
      toast('warning', 'أدخل Client ID وClient Secret أولاً.', 'Enter both Client ID and Client Secret.');
      return;
    }
    setGoogleBusy(true);
    try {
      const status = await bridge.google.saveClient(id, secret);
      setGoogle(status);
      setClientIdInput('');
      setClientSecretInput('');
      toast('success', 'تم حفظ بيانات Google Cloud OAuth.', 'Google Cloud OAuth credentials saved.');
    } catch (e) {
      toast(
        'error',
        `تعذّر حفظ بيانات Google OAuth: ${errorText(e)}`,
        `Could not save Google OAuth credentials: ${errorText(e)}`,
      );
    } finally {
      setGoogleBusy(false);
    }
  };

  const importCredentialsFile = async () => {
    if (googleBusy) return;
    setGoogleBusy(true);
    try {
      const path = await bridge.platform.pickFile(
        pick(lang, 'اختر credentials.json', 'Select credentials.json'),
        'JSON',
        'json',
      );
      if (!path) return;
      const status = await bridge.google.importCredentialsFile(path);
      setGoogle(status);
      toast('success', 'تم استيراد credentials.json.', 'credentials.json imported.');
    } catch (e) {
      toast(
        'error',
        `تعذّر استيراد credentials.json: ${errorText(e)}`,
        `Could not import credentials.json: ${errorText(e)}`,
      );
    } finally {
      setGoogleBusy(false);
    }
  };

  const connectGoogle = async () => {
    if (connecting) return;
    setConnectPending(true);
    try {
      const nextState: QuestStateDto = await bridge.google.connect();
      applyState(nextState);
      await refreshGoogle();
      toast('success', 'تم الاتصال بحساب Google وبدء المزامنة.', 'Connected to Google and started syncing.');
    } catch (e) {
      toast(
        'error',
        `تعذّر الاتصال بحساب Google: ${errorText(e)}`,
        `Could not connect to Google: ${errorText(e)}`,
      );
      await refreshGoogle();
    } finally {
      setConnectPending(false);
    }
  };

  const cancelConnect = async () => {
    try {
      await bridge.google.cancelConnect();
      toast('info', 'جارٍ إلغاء انتظار تسجيل الدخول...', 'Cancelling the sign-in wait...');
    } catch (e) {
      toast(
        'error',
        `تعذّر إلغاء الاتصال: ${errorText(e)}`,
        `Could not cancel the connection: ${errorText(e)}`,
      );
    }
  };

  const disconnectGoogle = async () => {
    if (googleBusy || connecting) return;
    setGoogleBusy(true);
    try {
      const nextState = await bridge.google.disconnect();
      applyState(nextState);
      await refreshGoogle();
      toast('info', 'تم فصل حساب Google والعودة للوضع المحلي.', 'Google disconnected; switched back to local mode.');
    } catch (e) {
      toast(
        'error',
        `تعذّر فصل حساب Google: ${errorText(e)}`,
        `Could not disconnect Google: ${errorText(e)}`,
      );
    } finally {
      setGoogleBusy(false);
    }
  };

  const syncGoogleNow = async () => {
    if (googleBusy || connecting) return;
    setGoogleBusy(true);
    try {
      const nextState = await bridge.google.syncNow();
      applyState(nextState);
      await refreshGoogle();
      toast('success', 'تمت مزامنة Google Tasks وCalendar الآن.', 'Google Tasks and Calendar synced now.');
    } catch (e) {
      toast(
        'error',
        `تعذّر تحديث مزامنة Google: ${errorText(e)}`,
        `Could not sync Google now: ${errorText(e)}`,
      );
    } finally {
      setGoogleBusy(false);
    }
  };

  const clientSourceLabel = (() => {
    switch (google?.source) {
      case 'credentials_json':
        return pick(lang, 'لصق JSON', 'pasted JSON');
      case 'credentials_file':
        return pick(lang, 'credentials.json', 'credentials.json');
      case 'manual':
        return pick(lang, 'إدخال يدوي', 'manual entry');
      default:
        return google?.source ?? '—';
    }
  })();

  const errorMessage = state?.calendarError || state?.googleLastError || storeError;

  return (
    <div className="flex flex-col gap-gutter-md" data-quest-sync-panel="true">
      {/* Sync mode selector */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-gutter-sm">
        {MODES.map((m) => {
          const active = mode === m.id;
          return (
            <button
              key={m.id}
              type="button"
              aria-pressed={active}
              disabled={modeBusy}
              onClick={() => void selectMode(m.id)}
              className={`text-start flex flex-col gap-gutter-xs p-gutter-md rounded-md border transition-colors duration-state-change cursor-pointer disabled:opacity-60 ${
                active
                  ? 'bg-secondary-container/20 border-secondary'
                  : 'bg-surface-container-low border-outline hover:border-outline-variant hover:bg-surface-container'
              }`}
            >
              <div className="flex items-center justify-between gap-gutter-xs">
                <span className="inline-flex items-center gap-gutter-xs min-w-0">
                  <Icon
                    name={m.icon}
                    className={`text-title-md shrink-0 ${active ? 'text-secondary' : 'text-on-surface-variant'}`}
                  />
                  <span className="font-label text-label-md text-on-surface truncate">
                    {pick(lang, m.titleAr, m.titleEn)}
                  </span>
                </span>
                {active ? (
                  <Icon name="check_circle" className="text-label-lg text-secondary shrink-0" filled />
                ) : null}
              </div>
              <span className="font-label text-label-sm text-on-surface-variant leading-relaxed">
                {pick(lang, m.descAr, m.descEn)}
              </span>
            </button>
          );
        })}
      </div>

      {modeBusy ? (
        <p className="font-label text-label-sm text-secondary">
          {pick(lang, 'جارٍ تبديل وضع المزامنة...', 'Switching sync mode...')}
        </p>
      ) : null}

      {errorMessage ? (
        <div className="px-gutter-sm py-gutter-xs rounded-sm bg-error-container/30 border border-error text-error font-label text-label-sm break-words">
          {errorMessage}
        </div>
      ) : null}

      {/* Mode-specific panel */}
      {mode === 'local' ? (
        <div className="px-gutter-md py-gutter-md rounded-md bg-surface-container-low border border-outline flex items-start gap-gutter-sm">
          <Icon name="offline_bolt" className="text-title-md text-primary shrink-0" />
          <div className="flex flex-col gap-1 min-w-0">
            <span className="font-label text-label-md text-on-surface">
              {pick(lang, 'وضع محلي بالكامل — بدون إنترنت', 'Fully local mode — no internet required')}
            </span>
            <span className="font-label text-label-sm text-on-surface-variant leading-relaxed">
              {pick(
                lang,
                'تُحفظ مهام اليوم في APP_DATA_DIR/daily_quests.json وتُدوَّر تلقائيًا مع بداية اليوم التالي. غيّر إلى ICS أو Google OAuth لعرض مواعيد اليوم والمزامنة.',
                'Daily tasks are stored in APP_DATA_DIR/daily_quests.json and roll over automatically at the start of the next day. Switch to ICS or Google OAuth to show today\'s schedule and sync.',
              )}
            </span>
          </div>
        </div>
      ) : null}

      {mode === 'ics' ? (
        <div className="flex flex-col gap-gutter-sm p-gutter-md rounded-md bg-surface-container-low border border-outline">
          <div className="flex items-center gap-gutter-xs">
            <Icon name="rss_feed" className="text-title-md text-secondary" />
            <span className="font-label text-label-md text-on-surface">
              {pick(lang, 'مزامنة تقويم ICS', 'ICS Calendar Sync')}
            </span>
          </div>
          <p className="font-label text-label-sm text-on-surface-variant leading-relaxed">
            {pick(
              lang,
              'من Google Calendar افتح الإعدادات ← اختر التقويم ← «العنوان الخاص بصيغة iCal» ثم انسخ الرابط والصقه هنا. يُحدَّث الكاش تلقائيًا كل 5 دقائق.',
              'In Google Calendar open Settings → choose the calendar → "Secret address in iCal format", then copy the link here. The cache refreshes automatically every 5 minutes.',
            )}
          </p>
          <div className="flex flex-col gap-gutter-xs">
            <label htmlFor="rasd-ics-url" className="font-label text-label-sm text-on-surface-variant">
              {pick(lang, 'رابط تقويم ICS', 'ICS calendar URL')}
            </label>
            <input
              id="rasd-ics-url"
              type="url"
              dir="ltr"
              value={icsUrl}
              onChange={(e) => setIcsUrl(e.target.value)}
              placeholder="https://calendar.google.com/calendar/ical/.../basic.ics"
              className="w-full rounded bg-surface-container border border-outline px-gutter-sm py-gutter-xs font-mono text-mono-sm text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none"
            />
          </div>
          <div className="flex items-center gap-gutter-xs flex-wrap">
            <button
              type="button"
              disabled={icsSaving || !icsUrl.trim()}
              onClick={() => void saveIcsUrl()}
              className={`${BTN_BASE} ${BTN_PRIMARY}`}
            >
              <Icon name={icsSaving ? 'hourglass_top' : 'save'} className="text-label-md" />
              <span>{pick(lang, 'حفظ الرابط', 'Save URL')}</span>
            </button>
            <button
              type="button"
              disabled={calendarBusy || !state?.icsConfigured}
              onClick={() => void handleCalendarRefresh()}
              className={`${BTN_BASE} ${BTN_GHOST}`}
            >
              <Icon name="refresh" className={`text-label-md ${calendarBusy ? 'animate-spin' : ''}`} />
              <span>{pick(lang, 'تحديث التقويم الآن', 'Refresh calendar now')}</span>
            </button>
            <button
              type="button"
              onClick={() => openExternalSafe(GOOGLE_SETUP_URLS.calendarSettings)}
              className={`${BTN_BASE} ${BTN_GHOST}`}
            >
              <Icon name="open_in_new" className="text-label-md" />
              <span>{pick(lang, 'إعدادات Google Calendar', 'Google Calendar Settings')}</span>
            </button>
          </div>
          <div className="flex items-center gap-gutter-sm flex-wrap font-mono text-mono-sm text-on-surface-variant">
            <span>
              {pick(lang, 'آخر تحديث للكاش:', 'Cache updated:')}{' '}
              <span className="text-on-surface" dir="auto">
                {state?.icsCacheUpdatedAt ?? '—'}
              </span>
            </span>
            <span>
              {pick(lang, 'مواعيد اليوم:', "Today's events:")}{' '}
              <span className="text-on-surface tnum" dir="ltr">
                {state?.calendar.length ?? 0}
              </span>
            </span>
          </div>
        </div>
      ) : null}

      {mode === 'google_oauth' ? (
        <div className="flex flex-col gap-gutter-md">
          {/* Connection status */}
          <div className="flex flex-col gap-gutter-sm p-gutter-md rounded-md bg-surface-container-low border border-outline">
            <div className="flex items-center justify-between gap-gutter-sm flex-wrap">
              <span
                className={`font-label text-label-md ${
                  connected ? 'text-success' : connecting ? 'text-warning' : 'text-on-surface-variant'
                }`}
              >
                {connected
                  ? pick(
                      lang,
                      `🟢 متصل بحساب Google (${googleEmail ?? '—'})`,
                      `🟢 Connected to Google (${googleEmail ?? '—'})`,
                    )
                  : connecting
                    ? pick(
                        lang,
                        '🟡 بانتظار تسجيل الدخول في المتصفح...',
                        '🟡 Waiting for sign-in in your browser...',
                      )
                    : pick(lang, '⚪ غير متصل بحساب Google', '⚪ Not connected to Google')}
              </span>
              {state?.googleLastSyncAt ? (
                <span className="font-mono text-mono-sm text-on-surface-variant" dir="auto">
                  {pick(lang, 'آخر مزامنة:', 'Last sync:')} {state.googleLastSyncAt}
                </span>
              ) : null}
            </div>

            <div className="flex items-center gap-gutter-xs flex-wrap">
              {connecting ? (
                <>
                  <button
                    type="button"
                    onClick={() => void cancelConnect()}
                    className={`${BTN_BASE} ${BTN_DANGER}`}
                  >
                    <Icon name="cancel" className="text-label-md" />
                    <span>{pick(lang, 'إلغاء الاتصال', 'Cancel connection')}</span>
                  </button>
                  <span className="font-label text-label-sm text-on-surface-variant">
                    {pick(
                      lang,
                      'أكمل تسجيل الدخول والموافقة في نافذة المتصفح التي فُتحت (حتى 5 دقائق).',
                      'Finish signing in and approving in the browser window that opened (up to 5 minutes).',
                    )}
                  </span>
                </>
              ) : connected ? (
                <>
                  <button
                    type="button"
                    disabled={googleBusy}
                    onClick={() => void syncGoogleNow()}
                    className={`${BTN_BASE} ${BTN_PRIMARY}`}
                  >
                    <Icon name={googleBusy ? 'hourglass_top' : 'sync'} className="text-label-md" />
                    <span>{pick(lang, 'مزامنة الآن', 'Sync Now')}</span>
                  </button>
                  <button
                    type="button"
                    disabled={googleBusy}
                    onClick={() => void disconnectGoogle()}
                    className={`${BTN_BASE} ${BTN_DANGER}`}
                  >
                    <Icon name="link_off" className="text-label-md" />
                    <span>{pick(lang, 'فصل الحساب', 'Disconnect')}</span>
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  disabled={connecting || !google?.configured || googleBusy}
                  title={
                    google?.configured
                      ? undefined
                      : pick(
                          lang,
                          'احفظ بيانات Google Cloud OAuth أولاً',
                          'Save Google Cloud OAuth credentials first',
                        )
                  }
                  onClick={() => void connectGoogle()}
                  className={`${BTN_BASE} ${BTN_PRIMARY}`}
                >
                  <Icon name="login" className="text-label-md" />
                  <span>{pick(lang, 'الاتصال بحساب Google', 'Connect Google Account')}</span>
                </button>
              )}
            </div>
            <p className="font-label text-label-sm text-on-surface-variant leading-relaxed">
              {pick(
                lang,
                'تتم المزامنة تلقائيًا كل 60 ثانية: تُقرأ مهام Google Tasks وتقويم اليوم، وتُرسل المهام الجديدة والتعديلات والحذف إلى Google.',
                'Sync runs automatically every 60 seconds: Google Tasks and today\'s calendar are pulled, and new/toggled/deleted tasks are pushed to Google.',
              )}
            </p>
          </div>

          {/* OAuth client credentials */}
          <div className="flex flex-col gap-gutter-sm p-gutter-md rounded-md bg-surface-container-low border border-outline">
            <div className="flex items-center justify-between gap-gutter-sm flex-wrap">
              <span className="inline-flex items-center gap-gutter-xs font-label text-label-md text-on-surface">
                <Icon name="key" className="text-title-md text-secondary" />
                {pick(lang, 'بيانات Google Cloud OAuth', 'Google Cloud OAuth Credentials')}
              </span>
              {google?.configured ? (
                <span className="font-label text-label-sm text-success">
                  {pick(
                    lang,
                    `✅ بيانات العميل محفوظة (${clientSourceLabel})`,
                    `✅ Client credentials saved (${clientSourceLabel})`,
                  )}
                </span>
              ) : (
                <span className="font-label text-label-sm text-on-surface-variant">
                  {pick(lang, 'لم تُحفظ بيانات العميل بعد', 'Client credentials not saved yet')}
                </span>
              )}
            </div>
            {google?.configured ? (
              <div className="flex flex-col gap-0.5 font-mono text-mono-sm text-on-surface-variant">
                <span className="break-all" dir="ltr">
                  Client ID: <span className="text-on-surface">{google.clientId ?? '—'}</span>
                </span>
                {google.savedAt ? (
                  <span dir="auto">
                    {pick(lang, 'تاريخ الحفظ:', 'Saved at:')} {google.savedAt}
                  </span>
                ) : null}
              </div>
            ) : null}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-gutter-sm">
              <div className="flex flex-col gap-gutter-xs">
                <label htmlFor="rasd-google-client-id" className="font-label text-label-sm text-on-surface-variant">
                  Client ID
                </label>
                <input
                  id="rasd-google-client-id"
                  type="text"
                  dir="ltr"
                  value={clientIdInput}
                  onChange={(e) => setClientIdInput(e.target.value)}
                  placeholder="1234567890-xxxx.apps.googleusercontent.com"
                  className="w-full rounded bg-surface-container border border-outline px-gutter-sm py-gutter-xs font-mono text-mono-sm text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none"
                />
              </div>
              <div className="flex flex-col gap-gutter-xs">
                <label htmlFor="rasd-google-client-secret" className="font-label text-label-sm text-on-surface-variant">
                  Client Secret
                </label>
                <input
                  id="rasd-google-client-secret"
                  type="password"
                  dir="ltr"
                  autoComplete="off"
                  value={clientSecretInput}
                  onChange={(e) => setClientSecretInput(e.target.value)}
                  placeholder="GOCSPX-..."
                  className="w-full rounded bg-surface-container border border-outline px-gutter-sm py-gutter-xs font-mono text-mono-sm text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none"
                />
              </div>
            </div>
            <div className="flex items-center gap-gutter-xs flex-wrap">
              <button
                type="button"
                disabled={googleBusy || !clientIdInput.trim() || !clientSecretInput.trim()}
                onClick={() => void saveManualClient()}
                className={`${BTN_BASE} ${BTN_PRIMARY}`}
              >
                <Icon name="save" className="text-label-md" />
                <span>{pick(lang, 'حفظ بيانات العميل', 'Save client credentials')}</span>
              </button>
              <button
                type="button"
                disabled={googleBusy}
                onClick={() => void importCredentialsFile()}
                className={`${BTN_BASE} ${BTN_GHOST}`}
              >
                <Icon name="upload_file" className="text-label-md" />
                <span>{pick(lang, 'استيراد credentials.json', 'Import credentials.json')}</span>
              </button>
            </div>
            <p className="font-label text-label-sm text-on-surface-variant leading-relaxed">
              {pick(
                lang,
                'أنشئ OAuth Client ID من نوع «سطح المكتب (Desktop app)». يتم تسجيل الدخول عبر حلقة محلية آمنة (PKCE S256) على 127.0.0.1 وتبقى بيانات الاعتماد في APP_DATA_DIR فقط.',
                'Create an OAuth Client ID of type "Desktop app". Sign-in uses a secure local loopback (PKCE S256) on 127.0.0.1 and credentials stay in APP_DATA_DIR only.',
              )}
            </p>
          </div>

          {/* 4 guided Google Cloud setup steps */}
          <div className="flex flex-col gap-gutter-sm p-gutter-md rounded-md bg-surface-container-low border border-outline">
            <span className="inline-flex items-center gap-gutter-xs font-label text-label-md text-on-surface">
              <Icon name="map" className="text-title-md text-secondary" />
              {pick(lang, 'خطوات تجهيز Google Cloud (4 خطوات)', 'Google Cloud Setup (4 guided steps)')}
            </span>
            <ol className="flex flex-col gap-gutter-sm">
              {[
                {
                  n: 1,
                  ar: 'افتح Google Cloud Console وأنشئ مشروعًا جديدًا (أو اختر مشروعًا موجودًا).',
                  en: 'Open Google Cloud Console and create a new project (or pick an existing one).',
                  btnAr: 'فتح Google Cloud Console',
                  btnEn: 'Open Google Cloud Console',
                  icon: 'cloud',
                  url: GOOGLE_SETUP_URLS.console,
                },
                {
                  n: 2,
                  ar: 'فعّل Google Calendar API وGoogle Tasks API من مكتبة الـ APIs.',
                  en: 'Enable the Google Calendar API and Google Tasks API from the API Library.',
                  btnAr: 'فتح مكتبة الـ APIs',
                  btnEn: 'Open API Library',
                  icon: 'api',
                  url: GOOGLE_SETUP_URLS.apis,
                },
                {
                  n: 3,
                  ar: 'أعدّ شاشة موافقة OAuth (External) وأضف بريدك كمستخدم اختباري.',
                  en: 'Configure the OAuth consent screen (External) and add your email as a test user.',
                  btnAr: 'فتح شاشة موافقة OAuth',
                  btnEn: 'Open OAuth Consent Screen',
                  icon: 'verified_user',
                  url: GOOGLE_SETUP_URLS.consent,
                },
                {
                  n: 4,
                  ar: 'أنشئ بيانات اعتماد OAuth Client ID من نوع «Desktop app»، ثم انسخ Client ID وSecret أو نزّل credentials.json واستورده هنا.',
                  en: 'Create an OAuth Client ID of type "Desktop app", then copy the Client ID/Secret or download credentials.json and import it here.',
                  btnAr: 'فتح بيانات الاعتماد',
                  btnEn: 'Open Credentials',
                  icon: 'key',
                  url: GOOGLE_SETUP_URLS.credentials,
                },
              ].map((step) => (
                <li
                  key={step.n}
                  className="flex items-start justify-between gap-gutter-sm flex-wrap p-gutter-sm rounded-sm bg-surface-container border border-outline"
                >
                  <div className="flex items-start gap-gutter-sm min-w-0 flex-1">
                    <span className="font-mono text-mono-sm w-5 h-5 rounded-full bg-secondary-container text-on-secondary-container inline-flex items-center justify-center shrink-0">
                      {step.n}
                    </span>
                    <span className="font-label text-label-sm text-on-surface-variant leading-relaxed">
                      {pick(lang, step.ar, step.en)}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => openExternalSafe(step.url)}
                    className={`${BTN_BASE} ${BTN_GHOST} shrink-0`}
                  >
                    <Icon name={step.icon} className="text-label-md text-secondary" />
                    <span>{pick(lang, step.btnAr, step.btnEn)}</span>
                    <Icon name="open_in_new" className="text-label-sm" />
                  </button>
                </li>
              ))}
            </ol>
          </div>
        </div>
      ) : null}
    </div>
  );
}
