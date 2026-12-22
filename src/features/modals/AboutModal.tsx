// About modal: identity, real runtime badges, live database status chips, data
// paths with copy / reveal actions, external links and keyboard shortcut hints.

import { bridge, isTauri } from '../../lib/bridge';
import { displayPath } from '../../lib/format';
import { pick } from '../../lib/i18n';
import { useAppStore } from '../../stores/app';
import { Icon } from '../../components/Icon';
import { Modal } from '../../components/Modal';
import { RasdLogoSvg } from '../../components/RasdLogoSvg';

const GITHUB_URL = 'https://github.com/engamrhesham2002-cell/Rasd';
const LINKEDIN_URL = 'https://www.linkedin.com/in/amr-hesham-mahmoud-zaki';

const SHORTCUTS: ReadonlyArray<{ keys: string; ar: string; en: string }> = [
  { keys: 'Win+Space', ar: 'مشغّل الأوامر', en: 'Command launcher' },
  { keys: 'Ctrl+Space / Ctrl+K', ar: 'فتح مشغّل الأوامر', en: 'Open the command launcher' },
  { keys: 'Alt+1…5', ar: 'التبديل بين مساحات العمل', en: 'Switch workspaces' },
  { keys: 'Ctrl+T', ar: 'تبويب جديد', en: 'New tab' },
  { keys: 'Ctrl+W', ar: 'إغلاق التبويب النشط', en: 'Close active tab' },
  { keys: 'Ctrl+Shift+T', ar: 'إعادة فتح تبويب مُغلق', en: 'Reopen closed tab' },
  { keys: 'Ctrl+Shift+D', ar: 'نسخ التبويب النشط', en: 'Duplicate active tab' },
  { keys: 'Ctrl+Tab', ar: 'التنقل بين التبويبات', en: 'Cycle tabs' },
  { keys: 'Ctrl+1…9', ar: 'الانتقال لتبويب بالترتيب', en: 'Jump to tab by index' },
  { keys: 'Ctrl+N', ar: 'مشروع جديد', en: 'New project' },
  { keys: 'Ctrl+M / F9', ar: 'الخريطة اللوغاريتمية المكانية', en: 'Spatial Log Map' },
  { keys: 'Ctrl+P', ar: 'الطباعة السريعة', en: 'Quick Print' },
  { keys: 'Ctrl+Shift+F', ar: 'البحث الفوري في المشروع', en: 'Instant Project Search' },
  { keys: 'Alt+H', ar: 'لوحة المشاريع الرئيسية', en: 'Projects Home' },
  { keys: 'Ctrl+Shift+B', ar: 'إظهار/إخفاء شريط الإشارات', en: 'Toggle bookmarks bar' },
  { keys: 'Ctrl+,', ar: 'الإعدادات', en: 'Settings' },
  { keys: 'Alt+L', ar: 'تبديل اللغة (عربي / إنجليزي)', en: 'Toggle Arabic / English' },
  { keys: 'F5', ar: 'تحديث المشاريع والإشارات', en: 'Refresh projects & bookmarks' },
];

async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // fall through to legacy path
  }
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export function AboutModal() {
  const lang = useAppStore((s) => s.lang);
  const setModal = useAppStore((s) => s.setModal);
  const appInfo = useAppStore((s) => s.appInfo);
  const dbStatus = useAppStore((s) => s.dbStatus);
  const shortcut = useAppStore((s) => s.shortcut);
  const pushToast = useAppStore((s) => s.pushToast);

  const close = () => setModal(null);
  const runtimeDesktop = isTauri() || Boolean(appInfo?.tauri);

  const copy = async (value: string, label: string) => {
    const ok = await copyText(value);
    if (ok) pushToast('success', pick(lang, `تم نسخ ${label}`, `${label} copied`));
    else pushToast('error', pick(lang, 'تعذّر النسخ إلى الحافظة', 'Could not copy to clipboard'));
  };

  const reveal = (path: string) => {
    void bridge.platform.revealInFileManager(path).catch((e) => {
      pushToast('error', `${pick(lang, 'تعذّر الإظهار في المستكشف', 'Could not reveal in File Explorer')}: ${errorText(e)}`);
    });
  };

  const openLink = (url: string) => {
    void bridge.platform.openExternal(url).catch((e) => {
      pushToast('error', `${pick(lang, 'تعذّر فتح الرابط', 'Could not open link')}: ${errorText(e)}`);
    });
  };

  const paths: Array<{ key: string; icon: string; label: string; value: string | null | undefined; badge?: string }> = [
    {
      key: 'appDataDir',
      icon: 'folder_managed',
      label: pick(lang, 'مجلد بيانات التطبيق (APP_DATA_DIR)', 'App data folder (APP_DATA_DIR)'),
      value: displayPath(appInfo?.appDataDir),
    },
    {
      key: 'logRoot',
      icon: 'folder_open',
      label: pick(lang, 'مجلد المشاريع (LOG)', 'Projects folder (LOG)'),
      value: displayPath(appInfo?.customLogPath || appInfo?.logRoot),
      badge: appInfo?.customLogPath
        ? pick(lang, 'مسار مخصص', 'Custom path')
        : pick(lang, 'المسار الافتراضي', 'Default path'),
    },
    {
      key: 'configFile',
      icon: 'tune',
      label: pick(lang, 'ملف الإعدادات (config.json)', 'Config file (config.json)'),
      value: displayPath(appInfo?.configFile),
    },
    {
      key: 'dbFile',
      icon: 'database',
      label: pick(lang, 'قاعدة البيانات (.office_index.db)', 'Database (.office_index.db)'),
      value: displayPath(appInfo?.dbFile),
    },
  ];

  return (
    <Modal
      title={pick(lang, 'حول راصد', 'About RASD')}
      subtitle="about --runtime --paths --shortcuts"
      icon="info"
      iconClass="text-secondary"
      onClose={close}
      maxWidthClass="max-w-3xl"
      footer={
        <>
          <span className="me-auto font-mono text-mono-sm text-on-surface-variant" dir="ltr">
            {appInfo ? `${appInfo.name} ${appInfo.version}` : 'RASD v1.1.0'}
          </span>
          <button
            type="button"
            onClick={close}
            className="px-gutter-md py-gutter-xs rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-outline-variant font-label text-label-md transition-colors duration-state-change cursor-pointer"
          >
            {pick(lang, 'إغلاق', 'Close')}
          </button>
        </>
      }
    >
      {/* Identity banner */}
      <section className="p-gutter-lg rounded-md bg-surface-container-low border border-outline flex flex-col sm:flex-row sm:items-center gap-gutter-lg">
        <div className="flex items-center gap-gutter-md shrink-0" dir="ltr">
          <RasdLogoSvg className="w-32 h-9 shrink-0" title="RASD" />
        </div>
        <div className="flex flex-col gap-1 min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-gutter-sm">
            <h3 className="font-headline text-headline-md text-on-surface">
              {pick(lang, 'منظومة راصد الهندسية', 'RASD Engineering System')}
            </h3>
            <span className="px-gutter-sm py-0.5 rounded-sm bg-primary-container text-on-primary-container border border-primary font-mono text-mono-sm" dir="ltr">
              {appInfo?.version || 'v1.1.0'}
            </span>
          </div>
          <p className="font-label text-label-md text-on-surface-variant">
            {pick(
              lang,
              'مركز قيادة المكتب الفني — نواة Rust + Tauri v2.',
              'Technical Office Command Center — Rust + Tauri v2 core.',
            )}
          </p>
          <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
            ENG. Amr Hesham · Alexandria, EG
          </span>
        </div>
      </section>

      {/* Runtime + DB chips */}
      <section className="flex flex-col gap-gutter-sm">
        <span className="font-mono text-mono-sm text-secondary" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
          {pick(lang, 'بيئة التشغيل وقاعدة البيانات', '// RUNTIME & DATABASE')}
        </span>
        <div className="flex flex-wrap items-center gap-gutter-xs">
          <span
            className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm border font-label text-label-sm ${
              runtimeDesktop
                ? 'bg-primary-container text-on-primary-container border-primary'
                : 'bg-warning/15 text-warning border-warning'
            }`}
          >
            <Icon name={runtimeDesktop ? 'desktop_windows' : 'public'} className="text-label-md" />
            <span>
              {runtimeDesktop
                ? pick(lang, 'سطح المكتب Tauri v2', 'Tauri v2 Desktop')
                : pick(lang, 'معاينة المتصفح (بدون نواة)', 'Browser preview (no core)')}
            </span>
          </span>
          {appInfo ? (
            <span className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container-low border border-outline font-mono text-mono-sm text-on-surface-variant" dir="ltr">
              <Icon name="memory" className="text-label-md text-secondary" />
              {appInfo.os}/{appInfo.arch}
            </span>
          ) : null}
          {dbStatus ? (
            <>
              <span className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container-low border border-outline font-mono text-mono-sm text-on-surface-variant" dir="ltr">
                <Icon name="database" className="text-label-md text-primary" />
                WAL {dbStatus.journalMode}
              </span>
              <span className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container-low border border-outline font-mono text-mono-sm text-on-surface-variant" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
                <Icon name="table" className="text-label-md text-secondary" />
                {dbStatus.tableCount} {pick(lang, 'جدول', 'tables')}
              </span>
              <span
                className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm border font-mono text-mono-sm ${
                  dbStatus.hasFilesFts
                    ? 'bg-surface-container-low border-outline text-on-surface-variant'
                    : 'bg-warning/10 border-warning text-warning'
                }`}
                dir="ltr"
              >
                <Icon name="search" className="text-label-md" />
                files FTS {dbStatus.hasFilesFts ? 'ON' : 'OFF'}
              </span>
              <span
                className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm border font-mono text-mono-sm ${
                  dbStatus.hasTaskFts
                    ? 'bg-surface-container-low border-outline text-on-surface-variant'
                    : 'bg-warning/10 border-warning text-warning'
                }`}
                dir="ltr"
              >
                <Icon name="task_alt" className="text-label-md" />
                task FTS {dbStatus.hasTaskFts ? 'ON' : 'OFF'}
              </span>
              <span
                className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm border font-label text-label-sm ${
                  dbStatus.passwordEnabled
                    ? 'bg-primary-container text-on-primary-container border-primary'
                    : 'bg-surface-container-low border-outline text-on-surface-variant'
                }`}
              >
                <Icon name={dbStatus.passwordEnabled ? 'lock' : 'lock_open'} className="text-label-md" />
                <span>
                  {dbStatus.passwordEnabled
                    ? pick(lang, 'قفل كلمة المرور مُفعّل', 'Password lock enabled')
                    : pick(lang, 'قفل كلمة المرور متوقف', 'Password lock off')}
                </span>
              </span>
            </>
          ) : null}
        </div>
      </section>

      {/* Data paths */}
      <section className="flex flex-col gap-gutter-sm">
        <span className="font-mono text-mono-sm text-secondary" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
          {pick(lang, 'مسارات البيانات', '// DATA PATHS')}
        </span>
        <div className="flex flex-col gap-gutter-xs">
          {paths.map((row) => (
            <div
              key={row.key}
              className="px-gutter-md py-gutter-sm rounded-md bg-surface-container-low border border-outline flex flex-col gap-gutter-xs"
            >
              <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
                <span className="inline-flex items-center gap-gutter-xs font-label text-label-md text-on-surface">
                  <Icon name={row.icon} className="text-title-md text-secondary" />
                  <span>{row.label}</span>
                </span>
                {row.badge ? (
                  <span className="px-gutter-xs py-0 rounded-sm bg-surface-container border border-outline font-label text-[10px] text-on-surface-variant">
                    {row.badge}
                  </span>
                ) : null}
              </div>
              <div className="flex flex-wrap items-center gap-gutter-xs">
                <span
                  className="flex-1 min-w-[180px] font-mono text-mono-sm text-on-surface break-all"
                  dir="ltr"
                  title={row.value ?? ''}
                >
                  {row.value || '—'}
                </span>
                {row.value ? (
                  <>
                    <button
                      type="button"
                      onClick={() => void copy(row.value as string, row.label)}
                      title={pick(lang, 'نسخ المسار', 'Copy path')}
                      className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface hover:border-secondary font-label text-label-sm transition-colors duration-state-change cursor-pointer"
                    >
                      <Icon name="content_copy" className="text-label-md text-secondary" />
                      <span>{pick(lang, 'نسخ', 'Copy')}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => reveal(row.value as string)}
                      title={pick(lang, 'إظهار في المستكشف', 'Reveal in File Explorer')}
                      className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface hover:border-secondary font-label text-label-sm transition-colors duration-state-change cursor-pointer"
                    >
                      <Icon name="folder_open" className="text-label-md text-secondary" />
                      <span>{pick(lang, 'إظهار', 'Reveal')}</span>
                    </button>
                  </>
                ) : null}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* External links */}
      <section className="flex flex-wrap items-center gap-gutter-sm">
        <button
          type="button"
          onClick={() => openLink(GITHUB_URL)}
          className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container-low border border-outline text-on-surface hover:border-secondary font-label text-label-md transition-colors duration-state-change cursor-pointer"
        >
          <Icon name="code" className="text-title-md text-secondary" />
          <span>GitHub</span>
          <Icon name="open_in_new" className="text-label-md text-on-surface-variant" />
        </button>
        <button
          type="button"
          onClick={() => openLink(LINKEDIN_URL)}
          className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container-low border border-outline text-on-surface hover:border-secondary font-label text-label-md transition-colors duration-state-change cursor-pointer"
        >
          <Icon name="badge" className="text-title-md text-primary" />
          <span>LinkedIn</span>
          <Icon name="open_in_new" className="text-label-md text-on-surface-variant" />
        </button>
        {shortcut ? (
          <span
            className={`ms-auto inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm border font-mono text-mono-sm ${
              shortcut.active
                ? 'bg-primary-container text-on-primary-container border-primary'
                : 'bg-surface-container-low border-outline text-on-surface-variant'
            }`}
            dir="ltr"
          >
            <Icon name="keyboard" className="text-label-md" />
            {shortcut.shortcut} ·{' '}
            {shortcut.active
              ? pick(lang, 'الخطاف العام نشط', 'GLOBAL HOOK ACTIVE')
              : pick(lang, 'محلي فقط', 'LOCAL ONLY')}
          </span>
        ) : null}
      </section>

      {/* Shortcut hints */}
      <section className="flex flex-col gap-gutter-sm">
        <span className="font-mono text-mono-sm text-secondary" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
          {pick(lang, 'اختصارات لوحة المفاتيح', '// KEYBOARD SHORTCUTS')}
        </span>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-gutter-xs">
          {SHORTCUTS.map((row) => (
            <div
              key={row.keys}
              className="px-gutter-sm py-gutter-xs rounded-sm bg-surface-container-low border border-outline flex items-center justify-between gap-gutter-sm"
            >
              <span className="font-label text-label-sm text-on-surface-variant">
                {pick(lang, row.ar, row.en)}
              </span>
              <kbd
                className="px-gutter-xs py-0.5 rounded-sm bg-surface-container border border-outline font-mono text-mono-sm text-secondary whitespace-nowrap"
                dir="ltr"
              >
                {row.keys}
              </kbd>
            </div>
          ))}
        </div>
      </section>
    </Modal>
  );
}
