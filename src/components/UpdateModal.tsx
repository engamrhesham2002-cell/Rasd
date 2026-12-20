// GitHub release update modal (Phase 7). Shows the available release, formatted
// notes, installer size and SHA-256 digest, verified download progress and the
// three real actions: update now / on next launch / snooze for 24 hours.

import { bridge } from '../lib/bridge';
import { pick } from '../lib/i18n';
import { useAppStore } from '../stores/app';
import { useUpdaterStore } from '../stores/updaterStore';
import { Icon } from './Icon';

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  let value = bytes;
  let idx = 0;
  while (value >= 1024 && idx < units.length - 1) {
    value /= 1024;
    idx += 1;
  }
  return `${value >= 100 || idx === 0 ? Math.round(value) : value.toFixed(1)} ${units[idx]}`;
}

function formatPublished(iso: string): string | null {
  if (!iso) return null;
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return iso;
  try {
    return new Date(t).toLocaleString('en-GB', {
      year: 'numeric',
      month: 'short',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return iso;
  }
}

export function UpdateModal() {
  const lang = useAppStore((s) => s.lang);
  const modalOpen = useUpdaterStore((s) => s.modalOpen);
  const release = useUpdaterStore((s) => s.release);
  const currentVersion = useUpdaterStore((s) => s.currentVersion);
  const phase = useUpdaterStore((s) => s.phase);
  const progress = useUpdaterStore((s) => s.progress);
  const error = useUpdaterStore((s) => s.error);
  const downloadMode = useUpdaterStore((s) => s.downloadMode);
  const pending = useUpdaterStore((s) => s.pending);
  const closeModal = useUpdaterStore((s) => s.closeModal);
  const download = useUpdaterStore((s) => s.download);
  const snooze = useUpdaterStore((s) => s.snooze);

  if (!modalOpen || !release) return null;

  const downloading = phase === 'downloading';
  const doneNextLaunch = phase === 'downloaded' && downloadMode === 'next_launch' && pending !== null;
  const doneNow = phase === 'downloaded' && downloadMode === 'now';
  const failed = phase === 'error';
  const percent = Math.max(0, Math.min(100, progress?.percent ?? 0));
  const downloaded = progress?.downloaded ?? 0;
  const total = progress?.total ?? release.asset?.size ?? 0;
  const published = formatPublished(release.publishedAt);
  const notes = release.notes || release.body || '';

  const openReleasePage = () => {
    if (!release.htmlUrl) return;
    void bridge.platform.openExternal(release.htmlUrl).catch(() => undefined);
  };

  return (
    <div
      className="fixed inset-0 z-[85] flex items-center justify-center bg-surface/75 backdrop-blur-sm p-gutter-md"
      role="dialog"
      aria-modal="true"
      aria-labelledby="rasd-update-modal-title"
      data-modal="update"
    >
      <div className="w-full max-w-2xl max-h-[calc(100vh-48px)] rounded-md bg-surface-container border border-secondary flex flex-col overflow-hidden animate-surface-enter">
        {/* Header */}
        <div className="flex items-start justify-between gap-gutter-md px-gutter-lg py-gutter-md border-b border-outline bg-surface-container-low shrink-0">
          <div className="flex items-start gap-gutter-md min-w-0">
            <div className="w-11 h-11 rounded-full bg-secondary-container text-on-secondary-container flex items-center justify-center shrink-0">
              <Icon name={doneNextLaunch || doneNow ? 'task_alt' : 'system_update_alt'} className="text-headline-md" />
            </div>
            <div className="flex flex-col gap-0.5 min-w-0">
              <h2 id="rasd-update-modal-title" className="font-title text-headline-md text-on-surface">
                {doneNextLaunch
                  ? pick(lang, 'التحديث جاهز للتثبيت', 'Update ready to install')
                  : doneNow
                    ? pick(lang, 'جارٍ إعادة التشغيل للتثبيت', 'Restarting to install')
                    : pick(lang, 'يتوفر تحديث جديد لراصد', 'A new Rasd update is available')}
              </h2>
              <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
                {release.tag} · {release.name || 'Rasd'}
              </span>
            </div>
          </div>
          <button
            type="button"
            onClick={closeModal}
            disabled={downloading}
            aria-label={pick(lang, 'إغلاق نافذة التحديث', 'Close update dialog')}
            title={
              downloading
                ? pick(lang, 'انتظر انتهاء التنزيل أو الإغلاق التام', 'Wait for the download to finish')
                : pick(lang, 'إغلاق', 'Close')
            }
            className="shrink-0 inline-flex items-center justify-center w-8 h-8 rounded-sm text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
          >
            <Icon name="close" className="text-title-md" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 min-h-0 overflow-y-auto px-gutter-lg py-gutter-md flex flex-col gap-gutter-md">
          {/* Version transition */}
          <div className="flex items-center gap-gutter-md flex-wrap">
            <div className="inline-flex items-center gap-gutter-sm px-gutter-md py-gutter-xs rounded-sm bg-surface-container-low border border-outline font-mono text-mono-sm">
              <span className="text-on-surface-variant">{pick(lang, 'الحالي', 'Current')}</span>
              <span className="text-on-surface" dir="ltr">
                {currentVersion || '—'}
              </span>
              <Icon name={lang === 'ar' ? 'arrow_back' : 'arrow_forward'} className="text-label-lg text-secondary" />
              <span className="text-on-surface-variant">{pick(lang, 'الجديد', 'New')}</span>
              <span className="text-secondary" dir="ltr">
                {release.version || release.tag}
              </span>
            </div>
            {published ? (
              <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
                {pick(lang, 'تاريخ النشر:', 'Published:')} {published}
              </span>
            ) : null}
          </div>

          {/* Release notes */}
          <div className="flex flex-col gap-gutter-xs">
            <span className="font-label text-label-md text-on-surface-variant">
              {pick(lang, 'ملاحظات الإصدار', 'Release Notes')}
            </span>
            <div className="max-h-56 overflow-y-auto rounded-sm bg-surface-container-low border border-outline px-gutter-md py-gutter-sm">
              {notes.trim() ? (
                <pre
                  className="font-body text-body-md text-on-surface whitespace-pre-wrap break-words leading-relaxed m-0"
                  dir="auto"
                >
                  {notes.trim()}
                </pre>
              ) : (
                <span className="font-label text-label-sm text-on-surface-variant">
                  {pick(lang, 'لا توجد ملاحظات إصدار مرفقة.', 'No release notes were provided.')}
                </span>
              )}
            </div>
          </div>

          {/* Installer asset */}
          <div className="rounded-md bg-surface-container-low border border-outline px-gutter-md py-gutter-sm flex flex-col gap-gutter-xs">
            <div className="flex items-center justify-between gap-gutter-sm flex-wrap">
              <span className="inline-flex items-center gap-gutter-xs font-label text-label-md text-on-surface">
                <Icon name="package_2" className="text-title-md text-secondary" />
                {pick(lang, 'ملف التثبيت', 'Installer asset')}
              </span>
              {release.asset ? (
                <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
                  {release.asset.name} · {formatBytes(release.asset.size)}
                </span>
              ) : (
                <span className="font-label text-label-sm text-warning">
                  {pick(lang, 'لا يوجد ملف تثبيت Windows مرفق بهذا الإصدار', 'No Windows installer asset attached')}
                </span>
              )}
            </div>
            {release.asset ? (
              <div className="flex flex-col gap-0.5">
                <span className="font-label text-label-sm text-on-surface-variant">
                  {pick(lang, 'بصمة SHA-256 للتحقق قبل التثبيت', 'SHA-256 digest verified before install')}
                </span>
                <code
                  className="font-mono text-mono-sm text-on-surface break-all select-text"
                  dir="ltr"
                >
                  {release.asset.digest || '—'}
                </code>
              </div>
            ) : null}
          </div>

          {/* Download progress */}
          {downloading ? (
            <div
              className="rounded-md bg-surface-container-low border border-secondary px-gutter-md py-gutter-md flex flex-col gap-gutter-sm"
              data-update-progress={Math.round(percent)}
            >
              <div className="flex items-center justify-between gap-gutter-sm font-mono text-mono-sm">
                <span className="inline-flex items-center gap-gutter-xs text-secondary">
                  <Icon name="download" className="text-label-lg" />
                  {pick(lang, 'جارٍ تنزيل التحديث والتحقق من SHA-256...', 'Downloading update and verifying SHA-256...')}
                </span>
                <span className="text-on-surface tnum" dir="ltr">
                  {Math.round(percent)}%
                </span>
              </div>
              <div
                className="h-2 rounded-full bg-surface-container-highest overflow-hidden"
                role="progressbar"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.round(percent)}
              >
                <div
                  className="h-full rounded-full bg-secondary transition-all duration-200"
                  style={{ width: `${percent}%` }}
                />
              </div>
              <span className="font-mono text-mono-sm text-on-surface-variant tnum" dir="ltr">
                {formatBytes(downloaded)} / {formatBytes(total)}
              </span>
            </div>
          ) : null}

          {/* Next-launch success panel */}
          {doneNextLaunch && pending ? (
            <div className="rounded-md bg-secondary-container/20 border border-secondary px-gutter-md py-gutter-md flex items-start gap-gutter-sm">
              <Icon name="task_alt" className="text-title-md text-secondary shrink-0" />
              <div className="flex flex-col gap-1 min-w-0">
                <span className="font-label text-label-md text-on-surface">
                  {pick(
                    lang,
                    `تم تنزيل التحديث ${release.tag} والتحقق من SHA-256. سيُثبَّت تلقائيًا عند التشغيل القادم لراصد.`,
                    `Update ${release.tag} was downloaded and SHA-256 verified. It will be installed automatically the next time Rasd starts.`,
                  )}
                </span>
                <span className="font-mono text-mono-sm text-on-surface-variant break-all" dir="ltr">
                  {pending.sha256}
                </span>
              </div>
            </div>
          ) : null}

          {/* Error */}
          {failed && error ? (
            <div
              className="rounded-sm bg-error-container/30 border border-error px-gutter-md py-gutter-sm text-error font-label text-label-sm flex items-start gap-gutter-sm break-words"
              role="alert"
            >
              <Icon name="error" className="text-title-md shrink-0" />
              <span>{error}</span>
            </div>
          ) : null}
        </div>

        {/* Footer actions */}
        <div className="px-gutter-lg py-gutter-md border-t border-outline bg-surface-container-low flex items-center justify-end gap-gutter-sm flex-wrap shrink-0">
          {doneNextLaunch ? (
            <button
              type="button"
              onClick={closeModal}
              className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors cursor-pointer"
            >
              <Icon name="check" className="text-label-lg" />
              <span>{pick(lang, 'تمام', 'Done')}</span>
            </button>
          ) : doneNow ? (
            <span className="font-label text-label-sm text-on-surface-variant">
              {pick(lang, 'سيُغلق راصد ويعيد التثبيت تلقائيًا...', 'Rasd will close and install automatically...')}
            </span>
          ) : failed ? (
            <>
              <button
                type="button"
                onClick={closeModal}
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant font-label text-label-md transition-colors cursor-pointer"
              >
                <span>{pick(lang, 'إغلاق', 'Close')}</span>
              </button>
              <button
                type="button"
                onClick={() => void download(downloadMode ?? 'now')}
                disabled={!release.asset}
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
              >
                <Icon name="refresh" className="text-label-lg" />
                <span>{pick(lang, 'إعادة محاولة التنزيل', 'Retry download')}</span>
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                onClick={() => void snooze()}
                disabled={downloading}
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant font-label text-label-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
              >
                <Icon name="snooze" className="text-label-lg" />
                <span>{pick(lang, 'طنّشني ليوم', 'Remind me tomorrow')}</span>
              </button>
              <button
                type="button"
                onClick={() => void download('next_launch')}
                disabled={downloading || !release.asset}
                title={
                  release.asset
                    ? undefined
                    : pick(lang, 'لا يوجد ملف تثبيت Windows مرفق بهذا الإصدار', 'No Windows installer asset attached')
                }
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-surface-container border border-secondary text-secondary hover:bg-secondary hover:text-on-secondary font-label text-label-md transition-colors disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
              >
                <Icon name="update" className="text-label-lg" />
                <span>{pick(lang, 'حدّثني لما أشتغل تاني', 'Update on next launch')}</span>
              </button>
              <button
                type="button"
                onClick={() => void download('now')}
                disabled={downloading || !release.asset}
                title={
                  release.asset
                    ? undefined
                    : pick(lang, 'لا يوجد ملف تثبيت Windows مرفق بهذا الإصدار', 'No Windows installer asset attached')
                }
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-sm rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
              >
                <Icon name={downloading ? 'hourglass_top' : 'download'} className="text-label-lg" />
                <span>{pick(lang, 'حدّثني الآن', 'Update now')}</span>
              </button>
            </>
          )}
          {!doneNextLaunch && !doneNow && release.htmlUrl ? (
            <button
              type="button"
              onClick={openReleasePage}
              disabled={downloading}
              className="inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-sm rounded bg-transparent text-on-surface-variant hover:text-on-surface font-label text-label-sm transition-colors disabled:opacity-40 cursor-pointer"
            >
              <Icon name="open_in_new" className="text-label-md" />
              <span>{pick(lang, 'صفحة الإصدار', 'Release page')}</span>
            </button>
          ) : null}
        </div>
      </div>
    </div>
  );
}

export default UpdateModal;
