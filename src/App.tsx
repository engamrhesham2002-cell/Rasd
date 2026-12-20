// RASD application shell (Phase 2):
// - Welcome & Password Lock screen (+ Matrix boot overlay, 1200ms, skippable)
// - Home Dashboard with 5 Omarchy workspaces, browser-style tabs and bookmarks bar
// - Walker command palette (Win+Space / Ctrl+Space / Ctrl+K / Ctrl+B)
// - Settings modal + global modals (projects, world map, LOG path, backups,
//   bookmarks manager/editor, security, about) and live toasts.
// All backend work goes through `bridge`; every keyboard shortcut maps to a real action.

import { useEffect } from 'react';
import { bridge } from './lib/bridge';
import { pick } from './lib/i18n';
import { matchesShortcutEvent } from './lib/keys';
import type { WorkspaceId } from './lib/types';
import { useAppStore } from './stores/app';
import { useBookmarksStore } from './stores/bookmarksStore';
import { useCloseStore } from './stores/closeStore';
import { usePhase6Store, activeWorkspaceProject } from './stores/phase6Store';
import { usePrefsStore } from './stores/prefsStore';
import { useProjectsStore } from './stores/projectsStore';
import { useQuestStore } from './stores/questStore';
import { homeTabId, useTabsStore } from './stores/tabsStore';
import { useUpdaterStore } from './stores/updaterStore';
import { CommandPalette } from './components/CommandPalette';
import { BookmarksBar } from './components/BookmarksBar';
import { CloseModal } from './components/CloseModal';
import { TabBar } from './components/TabBar';
import { Titlebar } from './components/Titlebar';
import { Toasts } from './components/Toasts';
import { UpdateModal } from './components/UpdateModal';
import { GoogleHubPage } from './features/google-hub/GoogleHubPage';
import { QuestDrawer } from './features/quest-hud/QuestDrawer';
import { QuestHudStrip } from './features/quest-hud/QuestHudStrip';
import { OnboardingModal, ProfileEditModal } from './features/quest-hud/OnboardingModal';
import { GenericTabView } from './features/home/GenericTabView';
import { HomeDashboard } from './features/home/HomeDashboard';
import { NewTabView } from './features/home/NewTabView';
import { ProjectTabView } from './features/home/ProjectTabView';
import { SearchPage } from './features/search/SearchPage';
import { AboutModal } from './features/modals/AboutModal';
import { BookmarkEditorModal } from './features/modals/BookmarkEditorModal';
import { BookmarksManagerModal } from './features/modals/BookmarksManagerModal';
import { ChangeLogPathModal } from './features/modals/ChangeLogPathModal';
import { ImportExportModal } from './features/modals/ImportExportModal';
import { NewProjectModal } from './features/modals/NewProjectModal';
import { WorldMapModal } from './features/modals/WorldMapModal';
import { SecurityModal } from './features/settings/SecurityModal';
import { SettingsModal } from './features/settings/SettingsModal';
import { MatrixBootOverlay } from './features/welcome/MatrixBootOverlay';
import { WelcomeScreen } from './features/welcome/WelcomeScreen';
import { SpatialLogMap } from './features/log-map/SpatialLogMap';
import { RelationsView } from './features/relations/RelationsView';
import { QuickPrintModal } from './features/print/QuickPrintModal';
import { SyncModal } from './features/sync/SyncModal';

const LS_SHORTCUT = 'rasd_launcher_shortcut';

function readLS(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function ActiveTabView() {
  const activeWs = useAppStore((s) => s.activeWs);
  const tab = useTabsStore((s) => {
    const list = s.tabs[activeWs] ?? [];
    return list.find((t) => t.id === s.activeTabs[activeWs]) ?? null;
  });

  if (!tab || tab.kind === 'home') return <HomeDashboard />;
  if (tab.kind === 'project' && tab.project) {
    return <ProjectTabView key={tab.id} project={tab.project} />;
  }
  if (tab.kind === 'search' && tab.project) {
    return <SearchPage key={tab.id} project={tab.project} />;
  }
  if (tab.kind === 'newtab') return <NewTabView />;
  if (tab.kind === 'google') return <GoogleHubPage key={tab.id} tab={tab} />;
  return <GenericTabView key={tab.id} tab={tab} />;
}

function HomeShell() {
  const lang = useAppStore((s) => s.lang);
  const showBookmarksBar = usePrefsStore((s) => s.uiPrefs.showBookmarksBar);
  const profile = useQuestStore((s) => s.profile);
  const openNameEditor = useQuestStore((s) => s.openNameEditor);

  return (
    <div className="h-screen bg-surface omarchy-grid-bg p-gutter-md flex flex-col gap-gutter-md">
      <header className="sticky top-0 z-30 rounded-md bg-surface-container border border-outline overflow-hidden shrink-0">
        <Titlebar />
        <TabBar />
        {showBookmarksBar ? <BookmarksBar /> : null}
        <QuestHudStrip />
      </header>

      <main className="flex-1 min-h-0 overflow-hidden">
        <ActiveTabView />
      </main>

      <footer className="w-full px-gutter-md py-gutter-xs rounded-md bg-surface-container border border-outline flex flex-wrap items-center justify-between gap-gutter-md shrink-0">
        <span
          className="font-mono text-mono-sm text-on-surface-variant"
          dir={lang === 'ar' ? 'rtl' : 'ltr'}
        >
          {pick(lang, 'راصد // مركز قيادة المكتب الفني', 'RASD // TECHNICAL OFFICE COMMAND CENTER')}
        </span>
        <div className="flex items-center gap-gutter-md flex-wrap">
          <button
            type="button"
            onClick={openNameEditor}
            data-profile-chip="true"
            title={pick(lang, 'تعديل اسمك', 'Edit your name')}
            className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-full bg-surface-container-low border border-outline text-on-surface hover:border-secondary hover:text-secondary font-label text-label-sm transition-colors duration-state-change cursor-pointer"
          >
            <span aria-hidden="true">👤</span>
            <span dir="auto">{profile?.name || pick(lang, 'ملفي', 'Profile')}</span>
          </button>
          <span className="font-mono text-mono-sm text-primary" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
            {pick(lang, 'Ctrl+N مشروع جديد', 'Ctrl+N NEW PROJECT')}
          </span>
        </div>
      </footer>
    </div>
  );
}

export default function App() {
  const screen = useAppStore((s) => s.screen);
  const bootPhase = useAppStore((s) => s.bootPhase);
  const activeModal = useAppStore((s) => s.modal);
  const settingsOpen = useAppStore((s) => s.settingsOpen);
  const bookmarksManagerOpen = useAppStore((s) => s.bookmarksManagerOpen);
  const finishBoot = useAppStore((s) => s.finishBoot);
  const lang = useAppStore((s) => s.lang);
  const logMapRequest = usePhase6Store((s) => s.logMap);
  const relationsRequest = usePhase6Store((s) => s.relations);
  const quickPrintRequest = usePhase6Store((s) => s.quickPrint);
  const syncRequest = usePhase6Store((s) => s.sync);

  // One-time bootstrap: backend telemetry + app settings + projects, bookmarks,
  // UI preferences and per-workspace tabs. Every store degrades honestly in the
  // plain browser preview.
  useEffect(() => {
    const app = useAppStore.getState();
    void app.bootstrap();
    void useProjectsStore.getState().load();
    void useBookmarksStore.getState().load();
    void usePrefsStore.getState().hydrate();
    void useTabsStore.getState().hydrate();
    void useQuestStore.getState().hydrate();
    void useUpdaterStore.getState().loadState();
  }, []);

  // Phase-7 live broadcasts: quest state, updater download progress and the
  // main-window close request (tray / full-exit modal).
  useEffect(() => {
    let alive = true;
    let dispose: (() => void) | null = null;
    void bridge
      .onQuestUpdated((state) => {
        if (alive) useQuestStore.getState().applyState(state);
      })
      .then((unlisten) => {
        if (alive) dispose = unlisten;
        else unlisten();
      });
    return () => {
      alive = false;
      dispose?.();
    };
  }, []);

  useEffect(() => {
    let alive = true;
    let dispose: (() => void) | null = null;
    void bridge
      .onUpdaterProgress((progress) => {
        if (alive) useUpdaterStore.getState().setProgress(progress);
      })
      .then((unlisten) => {
        if (alive) dispose = unlisten;
        else unlisten();
      });
    return () => {
      alive = false;
      dispose?.();
    };
  }, []);

  useEffect(() => {
    let alive = true;
    let dispose: (() => void) | null = null;
    void bridge
      .onCloseRequested((payload) => {
        if (alive) useCloseStore.getState().handleCloseRequested(payload);
      })
      .then((unlisten) => {
        if (alive) dispose = unlisten;
        else unlisten();
      });
    return () => {
      alive = false;
      dispose?.();
    };
  }, []);

  // Automatic update check 2 seconds after unlocking into the home shell.
  // Automatic checks are silent on failure and honour an active snooze.
  useEffect(() => {
    if (screen !== 'home' || bootPhase !== 'idle') return;
    const timer = window.setTimeout(() => {
      void useUpdaterStore.getState().check(false);
    }, 2000);
    return () => window.clearTimeout(timer);
  }, [screen, bootPhase]);

  // Background rescan of imported projects finishes after Smart Import returns.
  useEffect(() => {
    let alive = true;
    let dispose: (() => void) | null = null;
    void bridge
      .onSyncRescanDone((payload) => {
        if (!alive) return;
        const s = useAppStore.getState();
        s.pushToast(
          'info',
          pick(
            s.lang,
            `أُعيد فحص ${payload.projects.length} مشروع بعد الاستيراد.`,
            `Rescanned ${payload.projects.length} imported project(s).`,
          ),
        );
        void useProjectsStore.getState().load();
      })
      .then((unlisten) => {
        if (alive) dispose = unlisten;
        else unlisten();
      });
    return () => {
      alive = false;
      dispose?.();
    };
  }, []);

  // Global launcher hotkey emitted by the Rust platform hook (`rasd://toggle-palette`).
  useEffect(() => {
    let alive = true;
    let dispose: (() => void) | null = null;
    void bridge
      .onToggleLauncher(() => {
        const s = useAppStore.getState();
        if (s.screen === 'home' && s.bootPhase === 'idle') s.toggleLauncher();
      })
      .then((unlisten) => {
        if (alive) dispose = unlisten;
        else unlisten();
      });
    return () => {
      alive = false;
      dispose?.();
    };
  }, []);

  // Live LANG / CAPS indicators on the welcome screen (250ms polling, only while idle).
  useEffect(() => {
    if (screen !== 'welcome' || bootPhase !== 'idle') return;
    let alive = true;
    const poll = () => {
      bridge.platform
        .keyboardIndicators()
        .then((kb) => {
          if (alive) useAppStore.setState({ keyboard: kb });
        })
        .catch(() => undefined);
    };
    poll();
    const timer = window.setInterval(poll, 250);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [screen, bootPhase]);

  // Global keyboard shortcuts.
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.repeat) return;
      const s = useAppStore.getState();

      // 1) Matrix boot overlay: Esc / Enter skip straight to home.
      if (s.bootPhase === 'running') {
        if (e.key === 'Escape' || e.key === 'Enter') {
          e.preventDefault();
          s.finishBoot();
        }
        return;
      }

      // 2) Welcome screen: Escape cancels CloseModal; Enter is handled inside WelcomeScreen itself.
      if (s.screen !== 'home') {
        if (e.key === 'Escape') {
          const close = useCloseStore.getState();
          if (close.closeRequested) {
            e.preventDefault();
            close.cancel();
          }
        }
        return;
      }

      // Phase-7 onboarding is mandatory on first launch: global shortcuts pause
      // until the user enters their name (Enter submits the form natively).
      const questNow = useQuestStore.getState();
      if (questNow.hydrated && questNow.profile !== null && !questNow.profile.onboarded) return;

      // 3) Escape cascade: Phase-7 overlays first (profile editor, close modal,
      //    update modal), then Phase-6 overlays, bookmark editor -> modal ->
      //    settings -> manager -> quest drawer -> launcher.
      if (e.key === 'Escape') {
        const quest = useQuestStore.getState();
        if (quest.nameEditorOpen) {
          e.preventDefault();
          quest.closeNameEditor();
          return;
        }
        const close = useCloseStore.getState();
        if (close.closeRequested) {
          e.preventDefault();
          close.cancel();
          return;
        }
        const updater = useUpdaterStore.getState();
        if (updater.modalOpen) {
          e.preventDefault();
          updater.closeModal();
          return;
        }
        const p6 = usePhase6Store.getState();
        if (p6.logMap || p6.relations || p6.quickPrint || p6.sync) {
          e.preventDefault();
          p6.closeTop();
          return;
        }
        if (s.modal === 'bookmarkEdit') {
          e.preventDefault();
          s.closeBookmarkEditor();
          return;
        }
        if (s.modal) {
          e.preventDefault();
          s.setModal(null);
          return;
        }
        if (s.settingsOpen) {
          e.preventDefault();
          s.setSettingsOpen(false);
          return;
        }
        if (s.bookmarksManagerOpen) {
          e.preventDefault();
          s.setBookmarksManagerOpen(false);
          return;
        }
        if (quest.drawerOpen) {
          e.preventDefault();
          quest.closeDrawer();
          return;
        }
        if (s.launcherOpen) {
          e.preventDefault();
          s.setLauncherOpen(false);
          return;
        }
        return;
      }

      const ctrl = e.ctrlKey;
      const alt = e.altKey;
      const shift = e.shiftKey;
      const meta = e.metaKey;
      const code = e.code;

      // Ctrl+Shift+B — toggle the bookmarks bar.
      if (ctrl && shift && !alt && !meta && code === 'KeyB') {
        e.preventDefault();
        const prefs = usePrefsStore.getState();
        const next = !prefs.uiPrefs.showBookmarksBar;
        prefs.setUiPref('showBookmarksBar', next);
        s.pushToast(
          'info',
          pick(
            s.lang,
            next ? 'تم إظهار شريط الإشارات' : 'تم إخفاء شريط الإشارات',
            next ? 'Bookmarks bar shown' : 'Bookmarks bar hidden',
          ),
        );
        return;
      }

      // Ctrl+Shift+F — open Instant Search for the active project.
      if (ctrl && shift && !alt && !meta && code === 'KeyF') {
        e.preventDefault();
        if (s.modal || s.settingsOpen || s.bookmarksManagerOpen || s.launcherOpen) return;
        const tabs = useTabsStore.getState();
        const list = tabs.tabs[s.activeWs] ?? [];
        const active = list.find((t) => t.id === tabs.activeTabs[s.activeWs]);
        const proj = active?.project ?? null;
        if (!proj) {
          s.pushToast(
            'info',
            pick(
              s.lang,
              'افتح تبويب مشروع أولًا لبدء البحث الفوري.',
              'Open a project tab first to start Instant Search.',
            ),
          );
          return;
        }
        tabs.openSearchTab(proj);
        return;
      }

      // Launcher triggers: configured combo, Ctrl+Space, Ctrl+K, Ctrl+B.
      const rawShortcut =
        s.shortcut?.shortcut ||
        (typeof s.config.quick_palette_shortcut === 'string' ? s.config.quick_palette_shortcut : '') ||
        readLS(LS_SHORTCUT) ||
        'Win+Space';
      const builtinLauncher =
        ctrl && !shift && !alt && !meta && (code === 'Space' || code === 'KeyK' || code === 'KeyB');
      const launcherTrigger = builtinLauncher || matchesShortcutEvent(e, rawShortcut);
      const p6 = usePhase6Store.getState();
      const questOverlay = useQuestStore.getState();
      const blockingOverlay =
        s.modal !== null ||
        s.settingsOpen ||
        s.bookmarksManagerOpen ||
        questOverlay.drawerOpen ||
        questOverlay.nameEditorOpen ||
        useCloseStore.getState().closeRequested ||
        useUpdaterStore.getState().modalOpen ||
        Boolean(p6.logMap || p6.relations || p6.quickPrint || p6.sync || p6.embeddedOverlay);

      if (launcherTrigger) {
        if (blockingOverlay) return;
        e.preventDefault();
        s.toggleLauncher();
        return;
      }

      // While the launcher or any modal/overlay is open, only the launcher toggle
      // and Escape cascade above are handled globally. (CommandPalette and the
      // keybinding recorder manage their own keys.)
      if (blockingOverlay || s.launcherOpen) return;

      // Ctrl+P — Quick Print for the active project (files can be added in the dialog).
      if (ctrl && !alt && !shift && !meta && code === 'KeyP') {
        e.preventDefault();
        usePhase6Store.getState().openQuickPrint({
          project: activeWorkspaceProject(),
          paths: [],
          currentPage: 1,
        });
        return;
      }

      // Ctrl+M / F9 — Spatial Log Map (saved global/project scope).
      if (
        ((ctrl && !alt && !shift && !meta && code === 'KeyM') ||
          (code === 'F9' && !ctrl && !alt && !shift && !meta))
      ) {
        e.preventDefault();
        usePhase6Store.getState().openLogMap();
        return;
      }

      // Ctrl+T — new tab.
      if (ctrl && !alt && !shift && !meta && code === 'KeyT') {
        e.preventDefault();
        useTabsStore.getState().openNewTab();
        return;
      }

      // Ctrl+W — close active tab.
      if (ctrl && !alt && !shift && !meta && code === 'KeyW') {
        e.preventDefault();
        useTabsStore.getState().closeActive();
        return;
      }

      // Ctrl+Shift+T — reopen last closed tab.
      if (ctrl && shift && !alt && !meta && code === 'KeyT') {
        e.preventDefault();
        useTabsStore.getState().reopenClosed();
        return;
      }

      // Ctrl+Shift+D — duplicate active tab.
      if (ctrl && shift && !alt && !meta && code === 'KeyD') {
        e.preventDefault();
        useTabsStore.getState().duplicateActive();
        return;
      }

      // Ctrl+Tab / Ctrl+Shift+Tab — cycle tabs.
      if (ctrl && !alt && !meta && e.key === 'Tab') {
        e.preventDefault();
        useTabsStore.getState().cycleTab(shift ? -1 : 1);
        return;
      }

      // Ctrl+1..9 — jump to tab by index.
      if (ctrl && !alt && !shift && !meta) {
        const m = /^Digit([1-9])$/.exec(code);
        if (m) {
          e.preventDefault();
          useTabsStore.getState().selectTabByIndex(Number(m[1]) - 1);
          return;
        }
      }

      // Ctrl+N / Win+N — new project.
      if (
        ((ctrl && !alt && !shift && !meta) || (meta && !alt && !shift && !ctrl)) &&
        code === 'KeyN'
      ) {
        e.preventDefault();
        s.setModal('newProject');
        return;
      }

      // Ctrl+, — settings.
      if (ctrl && !alt && !shift && !meta && code === 'Comma') {
        e.preventDefault();
        s.setSettingsOpen(true);
        return;
      }

      // Alt+H — jump to Projects Home tab in active workspace.
      if (alt && !ctrl && !shift && !meta && code === 'KeyH') {
        e.preventDefault();
        useTabsStore.getState().activateTab(homeTabId(s.activeWs));
        return;
      }

      // Alt+L — toggle Arabic / English.
      if (alt && !ctrl && !shift && !meta && code === 'KeyL') {
        e.preventDefault();
        s.toggleLang();
        return;
      }

      // Alt+1..5 (or Super/Win+1..5 when delivered) — switch workspace.
      if (((alt && !meta) || (meta && !alt)) && !ctrl && !shift) {
        const m = /^Digit([1-5])$/.exec(code);
        if (m) {
          e.preventDefault();
          s.setActiveWs(m[1] as WorkspaceId);
          return;
        }
      }

      // F5 — refresh projects, bookmarks, telemetry, DB status and daily quests.
      if (code === 'F5' && !ctrl && !alt && !shift && !meta) {
        e.preventDefault();
        void useProjectsStore.getState().load();
        void useBookmarksStore.getState().load();
        void s.refreshTelemetry();
        void s.refreshDbStatus();
        void useQuestStore.getState().refresh();
        return;
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  if (screen === 'welcome') {
    return (
      <>
        <WelcomeScreen />
        {bootPhase === 'running' ? <MatrixBootOverlay onFinish={finishBoot} /> : null}
        <CloseModal />
        <Toasts />
      </>
    );
  }

  return (
    <>
      <HomeShell />

      {/* Overlay stacking: launcher (z-70) < settings/modals (z-80) < boot (z-90) < context menu (z-95).
          Settings renders before modals so Security opened from Settings paints above it;
          the bookmarks manager renders before the editor modal so the editor paints above it. */}
      <CommandPalette />
      {settingsOpen ? <SettingsModal /> : null}
      {bookmarksManagerOpen ? <BookmarksManagerModal /> : null}
      {activeModal === 'newProject' ? <NewProjectModal /> : null}
      {activeModal === 'worldMap' ? <WorldMapModal /> : null}
      {activeModal === 'logPath' ? <ChangeLogPathModal /> : null}
      {activeModal === 'backup' ? <ImportExportModal /> : null}
      {activeModal === 'about' ? <AboutModal /> : null}
      {activeModal === 'security' ? <SecurityModal /> : null}
      {activeModal === 'bookmarkEdit' ? <BookmarkEditorModal /> : null}

      {/* Phase-6 full-screen surfaces: map / relations (z-80) and print / sync (z-85). */}
      {logMapRequest ? <SpatialLogMap /> : null}
      {relationsRequest ? (
        <RelationsView
          lang={lang}
          project={relationsRequest.project}
          initialPath={relationsRequest.initialPath}
          onClose={() => usePhase6Store.getState().closeRelations()}
          onJumpRelated={() => {
            useTabsStore.getState().openProject(relationsRequest.project);
            usePhase6Store.getState().closeRelations();
          }}
        />
      ) : null}
      {quickPrintRequest ? (
        <QuickPrintModal
          request={quickPrintRequest}
          onClose={() => usePhase6Store.getState().closeQuickPrint()}
        />
      ) : null}
      {syncRequest ? (
        <SyncModal request={syncRequest} onClose={() => usePhase6Store.getState().closeSync()} />
      ) : null}

      {/* Phase-7 surfaces: Daily Quest drawer (z-40/50), onboarding & profile
          editor (z-86), tray/close modal and GitHub updater modal (z-85). */}
      <QuestDrawer />
      <OnboardingModal />
      <ProfileEditModal />
      <CloseModal />
      <UpdateModal />
      <Toasts />
    </>
  );
}
