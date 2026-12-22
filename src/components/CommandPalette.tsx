// Omarchy Walker Hierarchical Launcher (Win+Space / Ctrl+Space / Ctrl+K / Ctrl+B).
// Root categories → drill-in submenus with `→` / Esc back; typing flat-filters every
// action, project, bookmark and specialty. The Themes panel carries the Dark/Light
// toggle, the 5 Dual-Tone mini-window cards and the Classic Matrix mode.
// Shape and copy follow stitch_refs/rasd_omarchy_super_space_launcher/code.html.

import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { bridge } from '../lib/bridge';
import { displayPath } from '../lib/format';
import { pick } from '../lib/i18n';
import { DUAL_THEME_IDS, THEME_PRESETS } from '../lib/theme';
import { bookmarkIconUrl } from '../lib/thumb';
import type { Bookmark, ThemeId } from '../lib/types';
import { useAppStore } from '../stores/app';
import { usePhase6Store } from '../stores/phase6Store';
import {
  bookmarkColorClass,
  bookmarkKindIcon,
  GLOBAL_SCOPE,
  selectBookmarksForScope,
  useBookmarksStore,
} from '../stores/bookmarksStore';
import { usePrefsStore } from '../stores/prefsStore';
import { useProjectsStore } from '../stores/projectsStore';
import { homeTabId, useTabsStore } from '../stores/tabsStore';
import { useUpdaterStore } from '../stores/updaterStore';
import { Icon } from './Icon';
import { MatrixMiniCard, ThemeMiniCard } from './ThemeMiniCard';

type CatId = 'projects' | 'apps' | 'google' | 'tabs' | 'system' | 'themes';
type View = { type: 'root' } | { type: 'category'; id: CatId } | { type: 'themes' };

interface ActionRow {
  key: string;
  title: string;
  subtitle?: string;
  icon?: string;
  iconNode?: ReactNode;
  iconClass?: string;
  tag?: string;
  shortcut?: string;
  badge?: string;
  badgeClass?: string;
  keywords?: string;
  group: CatId | 'workspace';
  kind?: 'drill' | 'action';
  drillTo?: CatId;
  onRun: () => void;
}

const CATEGORY_ORDER: readonly CatId[] = ['projects', 'apps', 'google', 'tabs', 'system', 'themes'];

const WORKSPACE_ITEMS: ReadonlyArray<{ section: string; ar: string; en: string; icon: string }> = [
  { section: 'files', ar: 'ملفات المجلدات', en: 'Folder files', icon: 'folder_open' },
  { section: 'favorites', ar: 'المفضلة', en: 'Favorites', icon: 'star' },
  { section: 'history', ar: 'آخر ما فتحته', en: 'Recently opened', icon: 'history' },
  { section: 'recent', ar: 'أضيف حديثًا', en: 'Newly added', icon: 'new_releases' },
  { section: 'changes', ar: 'سجل التغييرات', en: 'Change log', icon: 'receipt_long' },
  { section: 'relations', ar: 'شجرة الملفات المرتبطة', en: 'Related files tree', icon: 'account_tree' },
  { section: 'map', ar: 'خريطة المشروع', en: 'Project map', icon: 'map' },
  { section: 'specialties', ar: 'التخصصات +', en: 'Specialties +', icon: 'sell' },
  { section: 'trash', ar: 'سلة المهملات', en: 'Recycle bin', icon: 'delete' },
];

const ARABIC_DIACRITICS = /[\u064B-\u0652\u0640]/g;

function normalizeQuery(text: string): string {
  return text.toLowerCase().replace(ARABIC_DIACRITICS, '').replace(/[أإآ]/g, 'ا').replace(/ى/g, 'ي').replace(/ة/g, 'ه').trim();
}

export function CommandPalette() {
  const launcherOpen = useAppStore((s) => s.launcherOpen);
  const setLauncherOpen = useAppStore((s) => s.setLauncherOpen);
  const lang = useAppStore((s) => s.lang);
  const themeId = useAppStore((s) => s.themeId);
  const mode = useAppStore((s) => s.mode);
  const themeLabel = useAppStore((s) => s.themeLabel);
  const setTheme = useAppStore((s) => s.setTheme);
  const setMode = useAppStore((s) => s.setMode);
  const setSettingsOpen = useAppStore((s) => s.setSettingsOpen);
  const setModal = useAppStore((s) => s.setModal);
  const pushToast = useAppStore((s) => s.pushToast);
  const appInfo = useAppStore((s) => s.appInfo);

  const paletteConfig = usePrefsStore((s) => s.paletteConfig);
  const setUiPref = usePrefsStore((s) => s.setUiPref);
  const showBookmarksBar = usePrefsStore((s) => s.uiPrefs.showBookmarksBar);

  const projects = useProjectsStore((s) => s.projects);
  const logRoot = useProjectsStore((s) => s.logRoot);
  const requestFocus = useProjectsStore((s) => s.requestFocus);

  const bookmarks = useBookmarksStore((s) => s.bookmarks);

  const activeWs = useAppStore((s) => s.activeWs);
  const activeTab = useTabsStore((s) => {
    const list = s.tabs[activeWs];
    return list.find((t) => t.id === s.activeTabs[activeWs]) ?? null;
  });
  const openProject = useTabsStore((s) => s.openProject);
  const openGoogleHubTab = useTabsStore((s) => s.openGoogleHubTab);
  const openNewTab = useTabsStore((s) => s.openNewTab);
  const duplicateActive = useTabsStore((s) => s.duplicateActive);
  const reopenClosed = useTabsStore((s) => s.reopenClosed);
  const closeActive = useTabsStore((s) => s.closeActive);
  const cycleTab = useTabsStore((s) => s.cycleTab);
  const activateTab = useTabsStore((s) => s.activateTab);

  const activeProject = activeTab?.kind === 'project' ? activeTab.project ?? null : null;
  const scope = activeProject ?? GLOBAL_SCOPE;
  const visibleBookmarks = useMemo(() => selectBookmarksForScope(bookmarks, scope), [bookmarks, scope]);

  const [view, setView] = useState<View>({ type: 'root' });
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState(0);
  const [toast, setToast] = useState<string | null>(null);
  const [specialties, setSpecialties] = useState<string[]>([]);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const toastTimer = useRef<number | undefined>(undefined);

  const close = () => setLauncherOpen(false);
  const trimmed = query.trim();
  const normalizedQuery = normalizeQuery(trimmed);

  const showInlineToast = (message: string) => {
    setToast(message);
    if (toastTimer.current !== undefined) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 2200);
  };

  useEffect(() => {
    return () => {
      if (toastTimer.current !== undefined) window.clearTimeout(toastTimer.current);
    };
  }, []);

  useEffect(() => {
    if (!launcherOpen) return;
    setView({ type: 'root' });
    setQuery('');
    setSelected(0);
    setToast(null);
    const t = window.setTimeout(() => inputRef.current?.focus(), 0);
    return () => window.clearTimeout(t);
  }, [launcherOpen]);

  useEffect(() => {
    if (!launcherOpen || !activeProject) {
      setSpecialties([]);
      return;
    }
    let alive = true;
    bridge.projects
      .workspaceData(activeProject)
      .then((data) => {
        if (alive) setSpecialties(data.specialties);
      })
      .catch(() => {
        if (alive) setSpecialties([]);
      });
    return () => {
      alive = false;
    };
  }, [launcherOpen, activeProject]);

  useEffect(() => {
    if (!launcherOpen) return;
    const t = window.setTimeout(() => inputRef.current?.focus(), 0);
    return () => window.clearTimeout(t);
  }, [launcherOpen, view]);

  const openExternalSafe = (target: string, label?: string) => {
    void bridge.platform.openExternal(target).catch((e) => {
      pushToast(
        'error',
        `${pick(lang, 'تعذّر الفتح', 'Could not open')}${label ? ` «${label}»` : ''}: ${e instanceof Error ? e.message : String(e)}`,
      );
    });
    close();
  };

  const focusSection = (project: string, section: string) => {
    openProject(project);
    requestFocus(project, section);
    close();
  };

  const applyThemeWithToast = (id: ThemeId, name: string) => {
    setTheme(id);
    showInlineToast(
      pick(lang, `تم تطبيق الثيم: ${name} (${mode === 'dark' ? 'داكن' : 'فاتح'})`, `Theme applied: ${name} (${mode.toUpperCase()})`),
    );
  };

  // -------------------------------------------------------------------------
  // Category item builders
  // -------------------------------------------------------------------------

  const bookmarkRow = (bm: Bookmark): ActionRow => {
    const imgUrl = bookmarkIconUrl(bm);
    const tag = bm.kind === 'app' ? pick(lang, 'تطبيق', 'App') : bm.kind === 'folder' ? pick(lang, 'مجلد', 'Folder') : 'URL';
    return {
      key: `bm-${bm.id}`,
      title: bm.title,
      subtitle: bm.target,
      icon: bookmarkKindIcon(bm.kind, bm.icon),
      iconNode: imgUrl ? (
        <img
          src={imgUrl}
          alt=""
          className="w-5 h-5 rounded-sm object-contain"
          onError={(e) => {
            (e.currentTarget as HTMLImageElement).style.visibility = 'hidden';
          }}
        />
      ) : undefined,
      iconClass: bookmarkColorClass(bm.color),
      tag,
      shortcut: pick(lang, 'فتح', 'Open'),
      group: 'apps',
      keywords: `bookmark ${bm.kind} ${bm.title} ${bm.target} ${bm.scope} إشارة`,
      onRun: () => openExternalSafe(bm.target, bm.title),
    };
  };

  const workspaceRows: ActionRow[] = useMemo(() => {
    if (!activeProject) return [];
    const rows: ActionRow[] = WORKSPACE_ITEMS.map((item) => ({
      key: `ws-${activeProject}-${item.section}`,
      title: pick(lang, item.ar, item.en),
      subtitle: activeProject,
      icon: item.icon,
      iconClass: item.section === 'trash' ? 'text-error' : item.section === 'specialties' ? 'text-warning' : 'text-primary',
      tag: pick(lang, 'مساحة العمل', 'Workspace'),
      group: 'workspace' as const,
      keywords: `workspace ${item.en} ${item.ar} ${item.section} ${activeProject}`,
      onRun: () => focusSection(activeProject, item.section),
    }));
    rows.push({
      key: `ws-${activeProject}-backup`,
      title: pick(lang, 'نسخة من المشروع', 'Duplicate / backup project'),
      subtitle: pick(lang, 'تصدير نسخة JSON من المشروع', 'Export project JSON backup'),
      icon: 'backup',
      iconClass: 'text-secondary',
      tag: pick(lang, 'مساحة العمل', 'Workspace'),
      shortcut: 'Backup',
      group: 'workspace',
      keywords: `backup export duplicate project نسخة تصدير`,
      onRun: () => {
        void bridge.projects
          .exportBackup(activeProject)
          .then((path) => showInlineToast(pick(lang, `تم إنشاء النسخة: ${path}`, `Backup created: ${path}`)))
          .catch((e) => {
            pushToast('error', `${pick(lang, 'تعذّر تصدير النسخة', 'Could not export backup')}: ${e instanceof Error ? e.message : String(e)}`);
            close();
          });
      },
    });
    for (const tag of specialties) {
      rows.push({
        key: `ws-${activeProject}-spec-${tag}`,
        title: tag,
        subtitle: pick(lang, 'تخصص مسجل في المشروع', 'Registered project specialty'),
        icon: 'sell',
        iconClass: 'text-warning',
        tag: pick(lang, 'تخصص', 'Specialty'),
        group: 'workspace',
        keywords: `specialty تخصص ${tag} ${activeProject}`,
        onRun: () => focusSection(activeProject, 'specialties'),
      });
    }
    return rows;
  }, [activeProject, lang, specialties]);

  const themeRows: ActionRow[] = useMemo(() => {
    const rows: ActionRow[] = [];
    for (const id of DUAL_THEME_IDS) {
      const preset = THEME_PRESETS.find((p) => p.id === id);
      if (!preset) continue;
      rows.push({
        key: `theme-${id}`,
        title: `${pick(lang, 'تطبيق الثيم', 'Apply theme')}: ${preset.name}`,
        subtitle: `${pick(lang, preset.pairAr, preset.pair)} · ${preset.nameAr}`,
        icon: 'palette',
        iconClass: 'text-secondary',
        tag: pick(lang, 'الثيمات', 'Themes'),
        keywords: `theme ثيم مظهر لون ${id} ${preset.name} ${preset.nameAr} ${preset.pair} ${preset.pairAr}`,
        group: 'themes',
        onRun: () => {
          applyThemeWithToast(id, preset.name);
          close();
        },
      });
    }
    rows.push({
      key: 'theme-matrix',
      title: pick(lang, 'تطبيق الثيم: Classic Matrix', 'Apply theme: Classic Matrix'),
      subtitle: pick(lang, 'المصفوفة الكلاسيكية', 'Legacy matrix void + green'),
      icon: 'terminal',
      iconClass: 'text-primary',
      tag: pick(lang, 'الثيمات', 'Themes'),
      keywords: 'theme matrix مصفوفة ثيم',
      group: 'themes',
      onRun: () => {
        applyThemeWithToast('matrix', 'Classic Matrix');
        close();
      },
    });
    rows.push({
      key: 'theme-mode',
      title: mode === 'dark' ? pick(lang, 'التبديل إلى الوضع الفاتح', 'Switch to Light mode') : pick(lang, 'التبديل إلى الوضع الداكن', 'Switch to Dark mode'),
      subtitle: pick(lang, 'الوضع الأساسي (Dark / Light)', 'Base mode (Dark / Light)'),
      icon: mode === 'dark' ? 'light_mode' : 'dark_mode',
      iconClass: 'text-warning',
      tag: pick(lang, 'الثيمات', 'Themes'),
      keywords: 'mode dark light وضع داكن فاتح مظهر',
      group: 'themes',
      onRun: () => {
        const next = mode === 'dark' ? 'light' : 'dark';
        setMode(next);
        showInlineToast(pick(lang, `تم التبديل إلى الوضع ${next === 'dark' ? 'الداكن' : 'الفاتح'}`, `Base mode: ${next.toUpperCase()}`));
      },
    });
    rows.push({
      key: 'theme-open-settings',
      title: pick(lang, 'فتح إعدادات المظهر واللغة', 'Open Appearance & Language settings'),
      subtitle: pick(lang, 'تخصيص الثيمات واللون المخصص', 'Themes, accent picker and language'),
      icon: 'tune',
      iconClass: 'text-secondary',
      tag: pick(lang, 'الثيمات', 'Themes'),
      group: 'themes',
      onRun: () => {
        close();
        setSettingsOpen(true);
      },
    });
    return rows;
  }, [lang, mode, setMode, setSettingsOpen, setTheme]); // eslint-disable-line react-hooks/exhaustive-deps

  const categoryItems: Record<CatId, ActionRow[]> = useMemo(() => {
    const activeWsNow = activeWs;
    const projectsRows: ActionRow[] = [
      {
        key: 'projects-home',
        title: pick(lang, 'الرئيسية (Projects Home)', 'Projects Home'),
        subtitle: pick(lang, 'لوحة المشاريع الرئيسية', 'Main projects dashboard'),
        icon: 'home',
        iconClass: 'text-primary',
        tag: pick(lang, 'المشاريع', 'Projects'),
        shortcut: 'Alt+H',
        group: 'projects',
        keywords: 'home dashboard الرئيسية المشاريع',
        onRun: () => {
          activateTab(homeTabId(activeWsNow));
          close();
        },
      },
      ...projects.map<ActionRow>((p) => ({
        key: `project-${p.project}`,
        title: p.project,
        subtitle: `${p.fileCount} ${pick(lang, 'ملف', 'files')} · ${p.subfolderCount} ${pick(lang, 'مجلد', 'subfolders')}`,
        icon: 'folder',
        iconClass: p.favorite ? 'text-warning' : 'text-primary',
        tag: pick(lang, 'مشروع', 'Project'),
        shortcut: pick(lang, 'فتح', 'Open'),
        group: 'projects',
        keywords: `project مشروع ${p.project} ${p.topTags.join(' ')}`,
        onRun: () => {
          openProject(p.project);
          close();
        },
      })),
    ];

    const appsRows: ActionRow[] = visibleBookmarks.map(bookmarkRow);

    const googleRows: ActionRow[] = [
      {
        key: 'google-calendar',
        title: pick(lang, 'تقويم Google (Google Calendar + Tasks)', 'Google Calendar + Tasks'),
        subtitle: 'calendar.google.com',
        icon: 'calendar_month',
        iconClass: 'text-warning',
        tag: 'Google',
        shortcut: 'Open',
        group: 'google',
        keywords: 'google calendar tasks تقويم جوجل مواعيد مهام',
        onRun: () => {
          openGoogleHubTab('calendar');
          close();
        },
      },
      {
        key: 'google-keep',
        title: pick(lang, 'ملاحظات Google Keep', 'Google Keep notes'),
        subtitle: 'keep.google.com',
        icon: 'edit_note',
        iconClass: 'text-warning',
        tag: 'Google',
        shortcut: 'Open',
        group: 'google',
        keywords: 'google keep notes ملاحظات جوجل',
        onRun: () => {
          openGoogleHubTab('keep');
          close();
        },
      },
      {
        key: 'google-calendar-new-tab',
        title: pick(lang, 'فتح Google Calendar في تبويب جديد', 'Open Google Calendar in new tab'),
        subtitle: 'calendar.google.com',
        icon: 'open_in_new',
        iconClass: 'text-secondary',
        tag: 'Google',
        shortcut: 'New Tab',
        group: 'google',
        keywords: 'google calendar new tab تقويم جوجل تبويب جديد',
        onRun: () => {
          openGoogleHubTab('calendar', { newTab: true });
          close();
        },
      },
      {
        key: 'google-gemini',
        title: pick(lang, 'Gemini (ذكاء جوجل)', 'Gemini AI assistant'),
        subtitle: 'gemini.google.com',
        icon: 'auto_awesome',
        iconClass: 'text-primary',
        tag: 'Google',
        shortcut: 'Open',
        group: 'google',
        keywords: 'google gemini ذكاء اصطناعي',
        onRun: () => openExternalSafe('https://gemini.google.com', 'Gemini'),
      },
    ];

    const tabsRows: ActionRow[] = [
      {
        key: 'tabs-new',
        title: pick(lang, 'تبويب جديد (New Tab)', 'New tab'),
        subtitle: pick(lang, 'افتح تبويبًا جديدًا في مساحة العمل الحالية', 'Open a new tab in the current workspace'),
        icon: 'add_box',
        iconClass: 'text-secondary',
        tag: pick(lang, 'التبويبات', 'Tabs'),
        shortcut: 'Ctrl+T',
        group: 'tabs',
        keywords: 'new tab تبويب جديد',
        onRun: () => {
          openNewTab();
          close();
        },
      },
      {
        key: 'tabs-duplicate',
        title: pick(lang, 'تكرار التبويب النشط', 'Duplicate active tab'),
        subtitle: pick(lang, 'انسخ التبويب الحالي بجانبه', 'Clone the current tab next to it'),
        icon: 'content_copy',
        iconClass: 'text-secondary',
        tag: pick(lang, 'التبويبات', 'Tabs'),
        shortcut: 'Ctrl+Shift+D',
        group: 'tabs',
        keywords: 'duplicate tab تكرار التبويب',
        onRun: () => {
          duplicateActive();
          close();
        },
      },
      {
        key: 'tabs-reopen',
        title: pick(lang, 'إعادة فتح تبويب مغلق', 'Reopen closed tab'),
        subtitle: pick(lang, 'استرجع آخر تبويب أغلقته (آخر 15)', 'Restore the last closed tab (stack of 15)'),
        icon: 'undo',
        iconClass: 'text-secondary',
        tag: pick(lang, 'التبويبات', 'Tabs'),
        shortcut: 'Ctrl+Shift+T',
        group: 'tabs',
        keywords: 'reopen restore tab إعادة فتح تبويب مغلق',
        onRun: () => {
          reopenClosed();
          close();
        },
      },
      {
        key: 'tabs-close',
        title: pick(lang, 'إغلاق التبويب النشط', 'Close active tab'),
        subtitle: pick(lang, 'أغلق التبويب الحالي', 'Close the current tab'),
        icon: 'close',
        iconClass: 'text-error',
        tag: pick(lang, 'التبويبات', 'Tabs'),
        shortcut: 'Ctrl+W',
        group: 'tabs',
        keywords: 'close tab اغلاق تبويب',
        onRun: () => {
          closeActive();
          close();
        },
      },
      {
        key: 'tabs-bookmarks-bar',
        title: showBookmarksBar
          ? pick(lang, 'إخفاء شريط الإشارات', 'Hide bookmarks bar')
          : pick(lang, 'إظهار شريط الإشارات', 'Show bookmarks bar'),
        subtitle: pick(lang, 'تبديل شريط الإشارات (Ctrl+Shift+B)', 'Toggle the bookmarks bar (Ctrl+Shift+B)'),
        icon: 'star',
        iconClass: 'text-warning',
        tag: pick(lang, 'التبويبات', 'Tabs'),
        shortcut: 'Ctrl+Shift+B',
        group: 'tabs',
        keywords: 'bookmark bar شريط الإشارات',
        onRun: () => {
          setUiPref('showBookmarksBar', !showBookmarksBar);
          close();
        },
      },
      {
        key: 'tabs-next',
        title: pick(lang, 'التبويب التالي', 'Next tab'),
        subtitle: pick(lang, 'تنقّل بين تبويبات مساحة العمل', 'Cycle through workspace tabs'),
        icon: 'swipe',
        iconClass: 'text-secondary',
        tag: pick(lang, 'التبويبات', 'Tabs'),
        shortcut: 'Ctrl+Tab',
        group: 'tabs',
        keywords: 'next tab cycle التبويب التالي',
        onRun: () => {
          cycleTab(1);
          close();
        },
      },
    ];

    const aboutTitle = pick(
      lang,
      `راصد v${(appInfo?.version ?? 'v1.1.0').replace(/^v/, '')}`,
      `RASD v${(appInfo?.version ?? 'v1.1.0').replace(/^v/, '')}`,
    );
    const systemRows: ActionRow[] = [
      {
        key: 'sys-log-folder',
        title: pick(lang, 'فتح مجلد المشاريع (LOG)', 'Open projects folder (LOG)'),
        subtitle: displayPath(logRoot || appInfo?.logRoot) || '—',
        icon: 'folder_special',
        iconClass: 'text-primary',
        tag: pick(lang, 'النظام', 'System'),
        shortcut: 'Open',
        group: 'system',
        keywords: 'log folder open مجلد LOG مشاريع',
        onRun: () => openExternalSafe(logRoot || appInfo?.logRoot || '', 'LOG'),
      },
      {
        key: 'sys-log-path',
        title: pick(lang, 'تغيير مسار الحفظ (LOG)', 'Change LOG save path'),
        subtitle: pick(lang, 'نقل INDEX وإعادة ربط المسارات', 'Rebase the index onto a new root'),
        icon: 'folder_open',
        iconClass: 'text-on-surface-variant',
        tag: pick(lang, 'النظام', 'System'),
        group: 'system',
        keywords: 'path log change مسار الحفظ تغيير',
        onRun: () => {
          close();
          setModal('logPath');
        },
      },
      {
        key: 'sys-backup',
        title: pick(lang, 'النسخ الاحتياطي والاستيراد / التصدير', 'Backup, import & export'),
        subtitle: pick(lang, 'نسخة كاملة SQLite + استعادة + نسخ المشاريع', 'Full SQLite snapshot + restore + project backups'),
        icon: 'save',
        iconClass: 'text-secondary',
        tag: pick(lang, 'النظام', 'System'),
        shortcut: 'Backup',
        group: 'system',
        keywords: 'backup restore export import نسخ احتياطي استيراد تصدير',
        onRun: () => {
          close();
          setModal('backup');
        },
      },
      {
        key: 'sys-log-map',
        title: pick(lang, 'الخريطة اللوغاريتمية المكانية', 'Spatial Log Map'),
        subtitle: pick(lang, 'خريطة تفاعلية لكل السجلات والمشاريع (Ctrl+M / F9)', 'Interactive map of every log and project (Ctrl+M / F9)'),
        icon: 'map',
        iconClass: 'text-primary',
        tag: pick(lang, 'النظام', 'System'),
        shortcut: 'Ctrl+M',
        group: 'system',
        keywords: 'map spatial log خريطة مكانية سجل مشاريع',
        onRun: () => {
          close();
          usePhase6Store.getState().openLogMap();
        },
      },
      {
        key: 'sys-quick-print',
        title: pick(lang, 'الطباعة السريعة', 'Quick Print'),
        subtitle: pick(lang, 'معاينة حية وخيارات طباعة كاملة (Ctrl+P)', 'Live preview and full print options (Ctrl+P)'),
        icon: 'print',
        iconClass: 'text-secondary',
        tag: pick(lang, 'النظام', 'System'),
        shortcut: 'Ctrl+P',
        group: 'system',
        keywords: 'print quick preview طباعة سريعة معاينة طابعة',
        onRun: () => {
          close();
          usePhase6Store.getState().openQuickPrint({ project: activeProject, paths: [], currentPage: 1 });
        },
      },
      {
        key: 'sys-relations',
        title: pick(lang, 'شجرة الملفات المرتبطة', 'Related Files Tree'),
        subtitle: activeProject ?? pick(lang, 'افتح تبويب مشروع أولًا', 'Open a project tab first'),
        icon: 'account_tree',
        iconClass: 'text-secondary',
        tag: pick(lang, 'النظام', 'System'),
        group: 'system',
        keywords: 'relations related files tree files linked علاقات ملفات مرتبطة',
        onRun: () => {
          close();
          if (activeProject) usePhase6Store.getState().openRelations({ project: activeProject });
          else
            useAppStore
              .getState()
              .pushToast('info', pick(lang, 'افتح تبويب مشروع أولًا.', 'Open a project tab first.'));
        },
      },
      {
        key: 'sys-sync',
        title: pick(lang, 'النسخ الاحتياطي الانتقائي والاستيراد الذكي', 'Selective Backup & Smart Import'),
        subtitle: pick(lang, 'أرشيف ZIP مختار مع فحص آمن ودمج ذكي', 'Selective ZIP backup with safe inspection and smart merge'),
        icon: 'swap_vert',
        iconClass: 'text-primary',
        tag: pick(lang, 'النظام', 'System'),
        shortcut: 'Sync',
        group: 'system',
        keywords: 'sync backup export import zip selective نسخ احتياطي استيراد تصدير',
        onRun: () => {
          close();
          usePhase6Store.getState().openSync('export', activeProject);
        },
      },
      {
        key: 'sys-settings',
        title: pick(lang, 'إعدادات مساحة العمل (Settings)', 'Workspace settings'),
        subtitle: pick(lang, 'المظهر، اللغة، المستكشف، قائمة المساحة', 'Appearance, language, explorer, workspace menu'),
        icon: 'settings',
        iconClass: 'text-secondary',
        tag: pick(lang, 'النظام', 'System'),
        shortcut: 'Ctrl+,',
        group: 'system',
        keywords: 'settings config إعدادات',
        onRun: () => {
          close();
          setSettingsOpen(true);
        },
      },
      {
        key: 'sys-security',
        title: pick(lang, 'حماية البرنامج بكلمة مرور', 'Password protection'),
        subtitle: pick(lang, 'تعيين أو تغيير أو إزالة كلمة المرور', 'Set, change or remove the lock password'),
        icon: 'lock',
        iconClass: 'text-primary',
        tag: pick(lang, 'النظام', 'System'),
        shortcut: 'Security',
        group: 'system',
        keywords: 'security password lock حماية كلمة مرور قفل',
        onRun: () => {
          close();
          setModal('security');
        },
      },
      {
        key: 'sys-update',
        title: pick(lang, 'تحديث البرنامج (Check for Updates)', 'Check for updates'),
        subtitle: `github.com/engamrhesham2002-cell/Rasd · ${pick(lang, 'فحص وتنزيل موثّق SHA-256', 'verified SHA-256 download')}`,
        icon: 'system_update_alt',
        iconClass: 'text-on-surface-variant',
        tag: pick(lang, 'النظام', 'System'),
        shortcut: 'Update',
        group: 'system',
        keywords: 'update release تحديث البرنامج',
        onRun: () => {
          close();
          void useUpdaterStore.getState().check(true);
        },
      },
      {
        key: 'sys-about',
        title: pick(lang, 'عن البرنامج', `About ${aboutTitle}`),
        subtitle: pick(lang, 'معلومات الإصدار والمطور', 'Version and developer information'),
        icon: 'terminal',
        iconClass: 'text-secondary',
        tag: pick(lang, 'النظام', 'System'),
        shortcut: 'About',
        group: 'system',
        keywords: 'about version عن البرنامج حول اصدار',
        onRun: () => {
          close();
          setModal('about');
        },
      },
      {
        key: 'sys-data-folder',
        title: pick(lang, 'فتح مجلد بيانات التطبيق', 'Open app data folder'),
        subtitle: appInfo?.appDataDir || '—',
        icon: 'hard_drive',
        iconClass: 'text-on-surface-variant',
        tag: pick(lang, 'النظام', 'System'),
        group: 'system',
        keywords: 'data appdata folder مجلد بيانات',
        onRun: () => openExternalSafe(appInfo?.appDataDir || '', 'App Data'),
      },
    ];

    return {
      projects: projectsRows,
      apps: appsRows,
      google: googleRows,
      tabs: tabsRows,
      system: systemRows,
      themes: themeRows,
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    activeWs,
    activateTab,
    appInfo,
    cycleTab,
    duplicateActive,
    lang,
    logRoot,
    openNewTab,
    projects,
    reopenClosed,
    closeActive,
    setModal,
    setSettingsOpen,
    setUiPref,
    showBookmarksBar,
    themeRows,
    visibleBookmarks,
  ]);

  const totalIndexed = useMemo(() => {
    let total = 0;
    for (const id of CATEGORY_ORDER) total += categoryItems[id].length;
    if (activeProject) total += workspaceRows.length;
    return total;
  }, [activeProject, categoryItems, workspaceRows]);

  const categoryMeta = (id: CatId): { title: string; desc: string; icon: string; iconClass: string; count: number } => {
    switch (id) {
      case 'projects':
        return {
          title: pick(lang, 'المشاريع (Projects)', 'Projects'),
          desc:
            projects.length > 0
              ? projects.slice(0, 5).map((p) => p.project).join(' · ')
              : pick(lang, 'لا توجد مشاريع مفهرسة بعد', 'No indexed projects yet'),
          icon: 'folder_open',
          iconClass: 'text-primary',
          count: projects.length,
        };
      case 'apps':
        return {
          title: pick(lang, 'التطبيقات والإشارات (Apps & Bookmarks)', 'Apps & Bookmarks'),
          desc:
            visibleBookmarks.length > 0
              ? visibleBookmarks.slice(0, 6).map((b) => b.title).join(' · ')
              : pick(lang, 'لا توجد إشارات في هذا النطاق', 'No bookmarks in this scope'),
          icon: 'rocket_launch',
          iconClass: 'text-secondary',
          count: visibleBookmarks.length,
        };
      case 'google':
        return {
          title: pick(lang, 'أدوات جوجل (Google Workspace)', 'Google Workspace'),
          desc: pick(
            lang,
            'تقويم Google + Tasks · ملاحظات Keep · Gemini',
            'Google Calendar + Tasks · Keep notes · Gemini',
          ),
          icon: 'calendar_today',
          iconClass: 'text-warning',
          count: categoryItems.google.length,
        };
      case 'tabs':
        return {
          title: pick(lang, 'التبويبات والعرض (Tabs & View)', 'Tabs & View'),
          desc: pick(
            lang,
            'تبويب جديد · تكرار · إعادة فتح · إغلاق · شريط الإشارات · التالي',
            'New tab · duplicate · reopen · close · bookmarks bar · next',
          ),
          icon: 'tab',
          iconClass: 'text-secondary',
          count: categoryItems.tabs.length,
        };
      case 'system':
        return {
          title: pick(lang, 'النظام والتخزين (System & Setup)', 'System & Setup'),
          desc: pick(
            lang,
            'مجلد LOG · مسار الحفظ · النسخ الاحتياطي · الإعدادات · الحماية · التحديث · عن البرنامج',
            'LOG folder · save path · backup · settings · security · updates · about',
          ),
          icon: 'settings',
          iconClass: 'text-primary',
          count: categoryItems.system.length,
        };
      case 'themes':
      default:
        return {
          title: pick(lang, 'التخصيص والثيمات (Customize & Themes)', 'Customize & Themes'),
          desc: pick(
            lang,
            'الوضع الداكن / الفاتح · الثيمات الخمسة المزدوجة · Classic Matrix',
            'Dark / Light base mode · 5 Dual-Tone themes · Classic Matrix',
          ),
          icon: 'palette',
          iconClass: 'text-secondary',
          count: 6,
        };
    }
  };

  // -------------------------------------------------------------------------
  // Row lists
  // -------------------------------------------------------------------------

  const rootRows: ActionRow[] = useMemo(() => {
    const rows: ActionRow[] = [];
    for (const id of CATEGORY_ORDER) {
      if (!paletteConfig[id]) continue;
      const meta = categoryMeta(id);
      rows.push({
        key: `cat-${id}`,
        title: meta.title,
        subtitle: meta.desc,
        icon: meta.icon,
        iconClass: meta.iconClass,
        badge: String(meta.count),
        badgeClass:
          id === 'projects'
            ? 'bg-primary-container text-on-primary-container'
            : id === 'themes'
              ? 'bg-secondary-container text-on-secondary-container'
              : 'bg-surface-container border border-outline text-on-surface-variant',
        kind: 'drill',
        drillTo: id,
        group: id,
        onRun: () => undefined,
      });
    }
    if (paletteConfig.workspace) {
      for (const row of workspaceRows) rows.push(row);
    }
    return rows;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeProject, lang, paletteConfig, projects, visibleBookmarks, workspaceRows, categoryItems]);

  const flatRows: ActionRow[] = useMemo(() => {
    if (!normalizedQuery) return [];
    const pool: ActionRow[] = [];
    for (const id of CATEGORY_ORDER) {
      if (!paletteConfig[id]) continue;
      pool.push(...categoryItems[id].filter((row) => row.group !== 'themes' || row.key !== 'theme-open-settings'));
    }
    if (paletteConfig.workspace) pool.push(...workspaceRows);
    const tokens = normalizedQuery.split(/\s+/).filter(Boolean);
    return pool
      .filter((row) => {
        const haystack = normalizeQuery(`${row.title} ${row.subtitle ?? ''} ${row.keywords ?? ''} ${row.tag ?? ''}`);
        return tokens.every((tk) => haystack.includes(tk));
      })
      .slice(0, 60);
  }, [categoryItems, normalizedQuery, paletteConfig, workspaceRows]);

  const themedView = view.type === 'themes' && !normalizedQuery;

  const rows: ActionRow[] = useMemo(() => {
    if (normalizedQuery) return flatRows;
    if (view.type === 'themes') return [];
    if (view.type === 'category') {
      if (view.id === 'themes') return [];
      return categoryItems[view.id];
    }
    return rootRows;
  }, [categoryItems, flatRows, normalizedQuery, rootRows, view]);

  useEffect(() => {
    setSelected(0);
  }, [normalizedQuery, view]);

  const safeSelected = rows.length === 0 ? 0 : Math.min(Math.max(0, selected), rows.length - 1);

  useEffect(() => {
    if (!launcherOpen || themedView || rows.length === 0) return;
    const el = listRef.current?.querySelector(`[data-palette-idx="${safeSelected}"]`);
    if (el instanceof HTMLElement) el.scrollIntoView({ block: 'nearest' });
  }, [launcherOpen, safeSelected, themedView, rows.length]);

  if (!launcherOpen) return null;

  const runRow = (row: ActionRow | undefined) => {
    if (!row) return;
    if (row.kind === 'drill' && row.drillTo) {
      if (row.drillTo === 'themes') {
        setView({ type: 'themes' });
        setQuery('');
        setSelected(0);
      } else {
        setView({ type: 'category', id: row.drillTo });
        setQuery('');
        setSelected(0);
      }
      return;
    }
    row.onRun();
  };

  const goBack = () => {
    if (query) {
      setQuery('');
      return;
    }
    if (view.type !== 'root') {
      setView({ type: 'root' });
      setSelected(0);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      if (query) setQuery('');
      else if (view.type !== 'root') setView({ type: 'root' });
      else close();
      return;
    }
    if (e.key === 'ArrowDown') {
      if (themedView) return;
      e.preventDefault();
      if (rows.length > 0) setSelected((s) => Math.min(rows.length - 1, Math.min(s, rows.length - 1) + 1));
      return;
    }
    if (e.key === 'ArrowUp') {
      if (themedView) return;
      e.preventDefault();
      if (rows.length > 0) setSelected((s) => Math.max(0, Math.min(s, rows.length - 1) - 1));
      return;
    }
    if (e.key === 'Tab') {
      if (themedView || rows.length === 0) return;
      e.preventDefault();
      setSelected((s) => (e.shiftKey ? Math.max(0, Math.min(s, rows.length - 1) - 1) : Math.min(rows.length - 1, Math.min(s, rows.length - 1) + 1)));
      return;
    }
    if (e.key === 'Enter') {
      if (themedView) return;
      e.preventDefault();
      runRow(rows[safeSelected]);
      return;
    }
    if (e.key === 'Backspace' && query === '' && view.type !== 'root') {
      e.preventDefault();
      setView({ type: 'root' });
      setSelected(0);
      return;
    }
    const backKey = lang === 'ar' ? 'ArrowRight' : 'ArrowLeft';
    const drillKey = lang === 'ar' ? 'ArrowLeft' : 'ArrowRight';
    if (e.key === backKey && query === '' && view.type !== 'root') {
      e.preventDefault();
      setView({ type: 'root' });
      setSelected(0);
      return;
    }
    if (e.key === drillKey && query === '' && !themedView) {
      const currentRow = rows[safeSelected];
      if (currentRow?.kind === 'drill') {
        e.preventDefault();
        runRow(currentRow);
      }
    }
  };

  // -------------------------------------------------------------------------
  // Rendering
  // -------------------------------------------------------------------------

  const renderRow = (row: ActionRow, idx: number) => {
    const isSelected = idx === safeSelected;
    const showRunIcon = row.kind !== 'drill' && !row.badge;
    return (
      <button
        key={row.key}
        type="button"
        data-palette-idx={idx}
        data-palette-row={row.key}
        onMouseEnter={() => setSelected(idx)}
        onClick={() => runRow(row)}
        className={`w-full px-gutter-md py-gutter-md rounded border text-on-surface flex items-center justify-between gap-gutter-md transition-colors duration-state-change cursor-pointer text-start ${
          isSelected
            ? 'bg-surface-container-high border-secondary'
            : 'bg-surface-container-low border-transparent hover:bg-surface-container-high hover:border-outline'
        }`}
      >
        <span className="flex items-center gap-gutter-md min-w-0">
          <span className="shrink-0 inline-flex items-center justify-center">
            {row.iconNode ?? <Icon name={row.icon ?? 'chevron_right'} className={`text-title-md ${row.iconClass ?? 'text-secondary'}`} />}
          </span>
          <span className="flex flex-col items-start text-start min-w-0">
            <span className="font-headline text-title-md text-on-surface truncate max-w-full">{row.title}</span>
            {row.subtitle ? (
              <span className="font-label text-label-sm text-on-surface-variant truncate max-w-full" dir={/^[A-Za-z0-9_\-.:/\\ ]+$/.test(row.subtitle) ? 'ltr' : undefined}>
                {row.subtitle}
              </span>
            ) : null}
          </span>
        </span>
        <span className="flex items-center gap-gutter-sm shrink-0">
          {row.badge !== undefined ? (
            <span
              className={`px-gutter-sm py-0.5 rounded-sm font-mono text-mono-sm tabular-nums ${
                row.badgeClass ?? 'bg-surface-container border border-outline text-on-surface-variant'
              }`}
              dir="ltr"
            >
              {row.badge}
            </span>
          ) : null}
          {normalizedQuery && row.tag ? (
            <span className="hidden sm:inline-block px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline font-mono text-mono-sm text-on-surface-variant whitespace-nowrap">
              {row.tag}
            </span>
          ) : null}
          {row.shortcut ? (
            <span className="hidden md:inline font-mono text-mono-sm text-on-surface-variant whitespace-nowrap" dir="ltr">
              {row.shortcut}
            </span>
          ) : null}
          {row.kind === 'drill' ? (
            <Icon name={lang === 'ar' ? 'chevron_left' : 'chevron_right'} className="text-title-md text-on-surface-variant" />
          ) : showRunIcon && isSelected ? (
            <Icon name="keyboard_return" className="text-title-md text-secondary" />
          ) : null}
        </span>
      </button>
    );
  };

  const submenuTitle =
    view.type === 'category'
      ? categoryMeta(view.id).title
      : view.type === 'themes'
        ? pick(lang, 'الثيمات والمظهر', 'Themes & Appearance')
        : '';

  const dualPresets = THEME_PRESETS.filter((p) => DUAL_THEME_IDS.includes(p.id));
  const countPill = themedView ? `6 / 6` : `${rows.length} / ${totalIndexed}`;

  return (
    <div
      className="fixed inset-0 z-[70] bg-surface/80 backdrop-blur-[3px] flex items-center justify-center p-gutter-lg overflow-y-auto"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close();
      }}
      onKeyDown={handleKeyDown}
    >
      <section
        role="dialog"
        aria-modal="true"
        aria-label={pick(lang, 'مشغّل الأوامر', 'Command Launcher')}
        className={`w-full ${themedView ? 'max-w-3xl' : 'max-w-xl'} my-auto rounded-md bg-surface-container border border-secondary overflow-hidden flex flex-col max-h-[88vh] animate-surface-enter`}
      >
        {/* Launcher titlebar */}
        <div className="px-gutter-lg py-gutter-sm bg-surface-container-low border-b border-outline flex items-center justify-between gap-gutter-md shrink-0">
          <div className="flex items-center gap-gutter-sm min-w-0">
            <span className="w-2.5 h-2.5 rounded-full bg-primary shrink-0" aria-hidden="true" />
            <span className="font-mono text-mono-sm text-secondary whitespace-nowrap" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
              {pick(lang, 'مشغّل مساحة العمل', '// WORKSPACE LAUNCHER')}
            </span>
          </div>
          <div className="flex items-center gap-gutter-sm shrink-0">
            <button
              type="button"
              onClick={() => {
                setQuery('');
                setView({ type: 'themes' });
                setSelected(0);
              }}
              className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant transition-colors duration-state-change cursor-pointer"
            >
              <Icon name="tune" className="text-label-md text-secondary" />
              <span className="font-mono text-mono-sm" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
                {pick(lang, 'تخصيص', 'Customize')}
              </span>
            </button>
            <span
              id="launcher-count-pill"
              dir="ltr"
              className="px-gutter-sm py-0.5 rounded-sm bg-surface-container-high border border-outline font-mono text-mono-sm text-on-surface-variant tabular-nums whitespace-nowrap"
            >
              {countPill}
            </span>
          </div>
        </div>

        {/* Search */}
        <div className="p-gutter-md border-b border-outline bg-surface-container-low shrink-0">
          <label className="flex items-center gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-surface border border-outline focus-within:border-secondary transition-colors duration-state-change">
            <span className="font-mono text-mono-md text-secondary" dir="ltr">&gt;</span>
            <input
              ref={inputRef}
              id="launcher-search"
              type="search"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                if (view.type !== 'root' && e.target.value.trim()) {
                  // Keep the view; flat search takes over while typing and returns on clear.
                }
              }}
              placeholder={pick(
                lang,
                `ابحث أو نفّذ أمرًا من ${totalIndexed} عنصرًا...`,
                `Search or run any of ${totalIndexed} actions...`,
              )}
              dir={lang === 'ar' ? 'rtl' : 'ltr'}
              className="w-full bg-transparent border-0 p-0 font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:ring-0 focus:outline-none"
              autoComplete="off"
              spellCheck={false}
            />
            {query ? (
              <button
                type="button"
                onClick={() => {
                  setQuery('');
                  inputRef.current?.focus();
                }}
                aria-label={pick(lang, 'مسح البحث', 'Clear search')}
                className="text-on-surface-variant hover:text-on-surface cursor-pointer"
              >
                <Icon name="close" className="text-label-lg" />
              </button>
            ) : null}
          </label>
        </div>

        {/* Submenu breadcrumb header */}
        {!normalizedQuery && (view.type === 'category' || view.type === 'themes') ? (
          <div className="px-gutter-lg py-gutter-sm bg-surface-container-high border-b border-outline flex items-center justify-between gap-gutter-md shrink-0">
            <button
              type="button"
              onClick={goBack}
              className="inline-flex items-center gap-gutter-xs text-secondary hover:text-on-surface transition-colors duration-state-change cursor-pointer"
            >
              <Icon name={lang === 'ar' ? 'arrow_forward' : 'arrow_back'} className="text-title-md" />
              <span className="font-label text-label-md">
                {pick(lang, 'العودة للقائمة الرئيسية', 'Back to main menu')}
              </span>
            </button>
            <span className="font-mono text-mono-sm text-primary truncate">{submenuTitle}</span>
          </div>
        ) : null}

        {/* Themes & Appearance panel */}
        {themedView ? (
          <div className="p-gutter-lg flex flex-col gap-gutter-lg overflow-y-auto">
            {/* Base Mode */}
            <div className="flex flex-wrap items-center justify-between gap-gutter-md p-gutter-md rounded bg-surface-container-low border border-outline">
              <div className="flex flex-col gap-gutter-xs">
                <span className="font-headline text-title-md text-on-surface">
                  {pick(lang, 'الوضع الأساسي (Base Mode)', 'Base Mode')}
                </span>
                <span className="font-label text-label-sm text-on-surface-variant">
                  {pick(
                    lang,
                    'بدّل بين الوضع الداكن والفاتح مع الحفاظ على الثيم المزدوج المختار',
                    'Switch between Dark and Light while keeping the selected Dual-Tone theme',
                  )}
                </span>
              </div>
              <div className="inline-flex items-center gap-gutter-xs p-1 rounded bg-surface border border-outline" role="group">
                <button
                  type="button"
                  id="mode-dark-btn"
                  aria-pressed={mode === 'dark'}
                  onClick={() => {
                    setMode('dark');
                    showInlineToast(pick(lang, 'الوضع: داكن', 'Base mode: DARK'));
                  }}
                  className={`inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm font-label text-label-sm transition-colors duration-state-change cursor-pointer ${
                    mode === 'dark'
                      ? 'bg-primary text-on-primary'
                      : 'bg-transparent text-on-surface-variant hover:text-on-surface'
                  }`}
                >
                  <Icon name="dark_mode" className="text-label-lg" />
                  <span>{pick(lang, 'الوضع الداكن — Dark', 'Dark mode')}</span>
                </button>
                <button
                  type="button"
                  id="mode-light-btn"
                  aria-pressed={mode === 'light'}
                  onClick={() => {
                    setMode('light');
                    showInlineToast(pick(lang, 'الوضع: فاتح', 'Base mode: LIGHT'));
                  }}
                  className={`inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm font-label text-label-sm transition-colors duration-state-change cursor-pointer ${
                    mode === 'light'
                      ? 'bg-primary text-on-primary'
                      : 'bg-transparent text-on-surface-variant hover:text-on-surface'
                  }`}
                >
                  <Icon name="light_mode" className="text-label-lg" />
                  <span>{pick(lang, 'الوضع الفاتح — Light', 'Light mode')}</span>
                </button>
              </div>
            </div>

            {/* Dual-Tone Theme Carousel */}
            <div className="flex flex-col gap-gutter-sm">
              <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
                <span className="font-label text-label-md text-on-surface">
                  {pick(lang, 'الثيمات المزدوجة (Dual-Tone Mix)', 'Dual-Tone Theme Mix')}
                </span>
                <span id="active-theme-label" className="font-mono text-mono-sm text-secondary" dir="ltr">
                  {themeLabel}
                </span>
              </div>
              <div id="theme-carousel" className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-gutter-md">
                {dualPresets.map((preset) => (
                  <ThemeMiniCard
                    key={preset.id}
                    preset={preset}
                    mode={mode}
                    lang={lang}
                    selected={themeId === preset.id}
                    onSelect={() => applyThemeWithToast(preset.id, preset.name)}
                  />
                ))}
                <MatrixMiniCard
                  selected={themeId === 'matrix'}
                  lang={lang}
                  onSelect={() => applyThemeWithToast('matrix', 'Classic Matrix')}
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-gutter-sm pt-gutter-xs border-t border-outline">
              <span className="font-mono text-mono-sm text-on-surface-variant">
                {pick(lang, 'الثيمات تُطبَّق مباشرة على كل النوافذ', 'Themes repaint the whole shell instantly')}
              </span>
              <button
                type="button"
                onClick={() => {
                  close();
                  setSettingsOpen(true);
                }}
                className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-secondary font-label text-label-md transition-colors duration-state-change cursor-pointer"
              >
                <Icon name="tune" className="text-label-lg text-secondary" />
                <span>{pick(lang, 'فتح الإعدادات الكاملة', 'Open full Settings')}</span>
              </button>
            </div>
          </div>
        ) : (
          <div ref={listRef} id="launcher-list" className="p-gutter-sm flex flex-col gap-gutter-xs overflow-y-auto">
            {rows.length === 0 ? (
              <div className="p-gutter-xl text-center flex flex-col items-center gap-gutter-sm">
                <Icon name="search_off" className="text-display-md text-on-surface-variant" />
                <span className="font-headline text-title-md text-on-surface">{pick(lang, 'لا توجد نتائج مطابقة', 'No matching commands')}</span>
                <span className="font-label text-label-sm text-on-surface-variant">
                  {normalizedQuery
                    ? pick(lang, 'جرّب كلمة أخرى أو امسح البحث للعودة للقائمة', 'Try another keyword or clear the search to go back')
                    : pick(lang, 'هذه الفئة فارغة حاليًا', 'This category is empty right now')}
                </span>
              </div>
            ) : (
              rows.map((row, idx) => {
                const prev = idx > 0 ? rows[idx - 1] : null;
                const showWorkspaceHeader =
                  row.group === 'workspace' && (!prev || prev.group !== 'workspace') && !normalizedQuery && view.type === 'root';
                return (
                  <div key={row.key} className="flex flex-col gap-gutter-xs">
                    {showWorkspaceHeader ? (
                      <div className="px-gutter-sm pt-gutter-sm pb-gutter-xs flex flex-wrap items-center gap-gutter-sm">
                        <Icon name="terminal" className="text-label-md text-primary" />
                        <span className="font-mono text-mono-sm text-primary" dir="ltr">
                          // WORKSPACE{activeProject ? ` · ${activeProject}` : ''}
                        </span>
                        <span className="font-label text-label-sm text-on-surface-variant">
                          {pick(lang, '— مساحة المشروع النشط', '— active project section')}
                        </span>
                      </div>
                    ) : null}
                    {renderRow(row, idx)}
                  </div>
                );
              })
            )}
          </div>
        )}

        {/* Inline action feedback toast */}
        {toast ? (
          <div id="launcher-toast" className="px-gutter-lg py-gutter-xs bg-primary-container border-t border-primary flex items-center justify-between gap-gutter-sm shrink-0">
            <span className="font-mono text-mono-sm text-on-primary-container truncate">{toast}</span>
            <span className="font-mono text-mono-sm text-on-primary-container shrink-0">OK</span>
          </div>
        ) : null}

        {/* Keybind footer */}
        <div className="px-gutter-lg py-gutter-sm bg-surface-container-low border-t border-outline flex flex-wrap items-center justify-between gap-gutter-md shrink-0">
          <div className="flex flex-wrap items-center gap-gutter-md">
            <span className="font-mono text-mono-sm text-on-surface-variant">↑↓ {pick(lang, 'تنقل', 'Navigate')}</span>
            <span className="font-mono text-mono-sm text-secondary">
              Enter {pick(lang, 'تشغيل / اختيار', 'Run / Select')}
            </span>
            <span className="font-mono text-mono-sm text-on-surface-variant">
              {lang === 'ar' ? '→ رجوع' : '← Back'}
            </span>
          </div>
          <span className="font-mono text-mono-sm text-on-surface-variant">Esc {pick(lang, 'إغلاق', 'Close')}</span>
        </div>
      </section>
    </div>
  );
}
