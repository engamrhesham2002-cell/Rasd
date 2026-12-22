// Omarchy / Hyprland minimal titlebar — matches the top row of
// stitch_refs/rasd_projects_home_dashboard/code.html (1A): RASD identity badge,
// workspaces switcher WS-1..WS-5, language toggle, live launcher shortcut hint,
// Settings button and framing window controls ─ / □ / ×.

import { bridge } from '../lib/bridge';
import { pick, t } from '../lib/i18n';
import { WORKSPACE_IDS } from '../lib/types';
import { useAppStore } from '../stores/app';
import { Icon } from './Icon';
import { RasdLogoSvg } from './RasdLogoSvg';
import { WindowControls } from './WindowControls';

export function Titlebar() {
  const lang = useAppStore((s) => s.lang);
  const toggleLang = useAppStore((s) => s.toggleLang);
  const appInfo = useAppStore((s) => s.appInfo);
  const activeWs = useAppStore((s) => s.activeWs);
  const setActiveWs = useAppStore((s) => s.setActiveWs);
  const shortcut = useAppStore((s) => s.shortcut);
  const setLauncherOpen = useAppStore((s) => s.setLauncherOpen);
  const setSettingsOpen = useAppStore((s) => s.setSettingsOpen);

  const shortcutLabel = shortcut?.shortcut || 'Win+Space';
  const appVersion = appInfo?.version || 'v1.1.0';

  return (
    <div
      className="drag-region flex items-center justify-between gap-gutter-md px-gutter-lg py-gutter-sm border-b border-outline"
      onDoubleClick={(e) => {
        if ((e.target as HTMLElement).closest('button, .no-drag')) return;
        void bridge.window.toggleMaximize().catch(() => undefined);
      }}
    >
      {/* App identity + Omarchy workspaces switcher */}
      <div className="flex items-center gap-gutter-md min-w-0">
        <div
          className="no-drag flex items-center gap-gutter-sm px-gutter-sm py-gutter-xs rounded-sm bg-surface-container-low border border-outline shrink-0"
          dir="ltr"
        >
          <RasdLogoSvg className="w-14 h-4 shrink-0" title="RASD" />
          <span className="font-mono text-mono-sm text-secondary whitespace-nowrap">
            {`SYSTEM://RASD_${appVersion}`}
          </span>
        </div>

        <div
          id="omarchy-workspaces"
          role="group"
          aria-label={t(lang, 'workspacesAria')}
          className="no-drag flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm bg-surface-container-low border border-outline shrink-0"
          dir="ltr"
        >
          <Icon name="view_quilt" className="text-label-lg text-secondary me-1" />
          {WORKSPACE_IDS.map((ws) => {
            const active = ws === activeWs;
            return (
              <button
                key={ws}
                type="button"
                onClick={() => setActiveWs(ws)}
                aria-pressed={active}
                title={pick(lang, `مساحة العمل ${ws}`, `Workspace ${ws}`)}
                className={`px-2 py-0.5 rounded-sm font-mono text-mono-sm transition-colors duration-state-change cursor-pointer ${
                  active
                    ? 'bg-primary text-on-primary'
                    : 'text-on-surface-variant hover:text-on-surface hover:bg-surface-container-high'
                }`}
              >
                {ws}
              </button>
            );
          })}
          <span className="hidden lg:inline font-mono text-mono-sm text-secondary ms-1">WS-{activeWs}</span>
        </div>

        <div className="hidden xl:flex items-center gap-gutter-sm min-w-0">
          <span className="font-mono text-mono-sm text-on-surface-variant whitespace-nowrap" dir="ltr">
            SYS // ENG. Amr Hesham
          </span>
        </div>
      </div>

      {/* Global controls + window controls */}
      <div
        className="no-drag relative z-10 pointer-events-auto flex items-center gap-gutter-sm shrink-0"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          aria-label={t(lang, 'toggleLanguage')}
          onClick={toggleLang}
          className="inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm bg-surface-container-low border border-outline text-on-surface hover:bg-surface-container-high transition-colors duration-state-change cursor-pointer"
        >
          <Icon name="translate" className="text-label-lg text-secondary" />
          <span className="font-label text-label-sm">{lang === 'ar' ? 'العربية' : 'EN'}</span>
        </button>

        <button
          type="button"
          onClick={() => setLauncherOpen(true)}
          title={t(lang, 'launcherButton')}
          className="hidden md:inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm bg-surface-container-low border border-outline font-mono text-mono-sm text-on-surface-variant hover:text-on-surface hover:border-secondary transition-colors duration-state-change cursor-pointer"
          dir="ltr"
        >
          <Icon name="search" className="text-label-lg text-secondary" />
          <span>{shortcutLabel}</span>
        </button>

        <button
          type="button"
          aria-label={t(lang, 'settingsButton')}
          title={`${t(lang, 'settingsButton')} (Ctrl+,)`}
          onClick={() => setSettingsOpen(true)}
          className="inline-flex items-center justify-center w-7 h-7 rounded-sm bg-surface-container-low border border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant hover:bg-surface-container-high transition-colors duration-state-change cursor-pointer"
        >
          <Icon name="settings" className="text-title-md" />
        </button>

        <div className="w-px h-4 bg-outline" aria-hidden="true" />

        <WindowControls />
      </div>
    </div>
  );
}
