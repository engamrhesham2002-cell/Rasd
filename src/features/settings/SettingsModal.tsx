// Settings Modal — two tabs matching the Phase 2 spec:
// 1) Appearance & Language: AR/EN, Dark/Light, 5 Dual-Tone cards + Matrix, custom
//    accent picker, Explorer Style (Miller vs Classic), Miller options (hidden in
//    Classic), Profile & Quest Sync slot (Phase 7) and Clear All Relations.
// 2) Workspace Launcher: Game-Style Keybinding Recorder, launcher section toggles
//    (`quick_palette_config_v1`), open-in-new-tab, bookmarks bar, Security shortcut,
//    Reset Defaults and Preview Now. Every control performs a real action.

import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { bridge } from '../../lib/bridge';
import { pick } from '../../lib/i18n';
import {
  DUAL_THEME_IDS,
  THEME_PRESETS,
  getThemePreset,
  isHexColor,
  normalizeHex,
} from '../../lib/theme';
import type { ExplorerStyle, MillerPreviewMode, PaletteSections } from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { usePrefsStore } from '../../stores/prefsStore';
import { Icon } from '../../components/Icon';
import { MatrixMiniCard, ThemeMiniCard } from '../../components/ThemeMiniCard';
import { QuestSyncPanel } from '../quest-hud/QuestSyncPanel';
import { KeybindingRecorder } from './KeybindingRecorder';

type SettingsTab = 'appearance' | 'workspace';

const EXPLORER_STYLES: ReadonlyArray<{ id: ExplorerStyle; ar: string; en: string; descAr: string; descEn: string; icon: string }> = [
  {
    id: 'miller',
    ar: 'أعمدة ستراتا (Miller)',
    en: 'Strata Miller Columns',
    descAr: 'أعمدة هرمية متتالية مع معاينة فورية',
    descEn: 'Cascading hierarchical columns with instant preview',
    icon: 'view_week',
  },
  {
    id: 'classic',
    ar: 'المستكشف الكلاسيكي',
    en: 'Classic Explorer',
    descAr: 'قائمة ملفات تقليدية بعمود واحد',
    descEn: 'Traditional single-pane file list',
    icon: 'view_list',
  },
];

const PREVIEW_MODES: ReadonlyArray<{ id: MillerPreviewMode; ar: string; en: string; icon: string }> = [
  {
    id: 'floating',
    ar: 'معاينة سريعة عائمة (Space)',
    en: 'Floating Space Quick-Look',
    icon: 'preview',
  },
  {
    id: 'docked',
    ar: 'لوحة جانبية مثبتة',
    en: 'Docked Right Pane',
    icon: 'view_sidebar',
  },
];

const MAX_COLUMN_OPTIONS = [3, 4, 5, 6] as const;

const PALETTE_SECTIONS: ReadonlyArray<{
  key: keyof PaletteSections;
  icon: string;
  ar: string;
  en: string;
  descAr: string;
  descEn: string;
}> = [
  {
    key: 'projects',
    icon: 'workspace_premium',
    ar: 'المشاريع',
    en: 'Projects',
    descAr: 'فتح المشاريع مباشرة من الجذر',
    descEn: 'Open projects straight from the root',
  },
  {
    key: 'apps',
    icon: 'apps',
    ar: 'التطبيقات والإشارات',
    en: 'Apps & Bookmarks',
    descAr: 'الإشارات العامة وإشارات المشروع النشط',
    descEn: 'Global and active-project bookmarks',
  },
  {
    key: 'google',
    icon: 'public',
    ar: 'أدوات جوجل',
    en: 'Google Tools',
    descAr: 'روابط أدوات جوجل السريعة',
    descEn: 'Quick Google tool links',
  },
  {
    key: 'tabs',
    icon: 'tab',
    ar: 'التبويبات والعرض',
    en: 'Tabs & View',
    descAr: 'إدارة التبويبات وأوامر العرض',
    descEn: 'Tab management and view actions',
  },
  {
    key: 'system',
    icon: 'settings',
    ar: 'النظام والتخزين',
    en: 'System & Storage',
    descAr: 'النسخ الاحتياطي ومسار الحفظ والإعدادات',
    descEn: 'Backups, LOG path and settings',
  },
  {
    key: 'themes',
    icon: 'palette',
    ar: 'التخصيص والثيمات',
    en: 'Themes & Appearance',
    descAr: 'الثيمات المزدوجة والوضع واللغة',
    descEn: 'Dual-tone themes, mode and language',
  },
  {
    key: 'workspace',
    icon: 'terminal',
    ar: 'قسم المشروع النشط',
    en: 'Active Project Workspace',
    descAr: 'أدوات المشروع النشط في جذر المشغّل',
    descEn: 'Active project tools at the launcher root',
  },
];

function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

function Section({
  icon,
  title,
  subtitle,
  right,
  tone = 'default',
  children,
}: {
  icon: string;
  title: string;
  subtitle?: string;
  right?: ReactNode;
  tone?: 'default' | 'danger';
  children: ReactNode;
}) {
  return (
    <section
      className={`shrink-0 rounded-md border overflow-hidden ${
        tone === 'danger' ? 'border-error bg-error-container/10' : 'border-outline bg-surface-container-low'
      }`}
    >
      <header
        className={`px-gutter-md py-gutter-sm border-b flex flex-wrap items-center justify-between gap-gutter-sm ${
          tone === 'danger' ? 'border-error/50 bg-error-container/20' : 'border-outline bg-surface-container'
        }`}
      >
        <div className="flex items-center gap-gutter-sm min-w-0">
          <Icon
            name={icon}
            className={`text-title-md shrink-0 ${tone === 'danger' ? 'text-error' : 'text-secondary'}`}
          />
          <div className="flex flex-col min-w-0">
            <h3 className={`font-headline text-title-md ${tone === 'danger' ? 'text-error' : 'text-on-surface'}`}>
              {title}
            </h3>
            {subtitle ? (
              <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr">
                {subtitle}
              </span>
            ) : null}
          </div>
        </div>
        {right}
      </header>
      <div className="p-gutter-md flex flex-col gap-gutter-md">{children}</div>
    </section>
  );
}

function ToggleRow({
  icon,
  title,
  description,
  checked,
  onChange,
  disabled = false,
  accent = 'primary',
}: {
  icon: string;
  title: string;
  description?: string;
  checked: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
  accent?: 'primary' | 'secondary' | 'warning';
}) {
  const activeBg =
    accent === 'secondary'
      ? 'bg-secondary border-secondary'
      : accent === 'warning'
        ? 'bg-warning border-warning'
        : 'bg-primary border-primary';
  const activeKnob =
    accent === 'secondary' ? 'bg-on-secondary' : accent === 'warning' ? 'bg-on-warning' : 'bg-on-primary';
  return (
    <div className="px-gutter-md py-gutter-sm rounded-md bg-surface-container border border-outline flex items-center justify-between gap-gutter-md">
      <div className="flex items-start gap-gutter-sm min-w-0">
        <Icon name={icon} className="text-title-md text-secondary shrink-0 mt-0.5" />
        <div className="flex flex-col gap-0.5 min-w-0">
          <span className="font-label text-label-md text-on-surface">{title}</span>
          {description ? (
            <span className="font-label text-label-sm text-on-surface-variant">{description}</span>
          ) : null}
        </div>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={title}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className={`relative inline-flex items-center w-10 h-5 rounded-full border shrink-0 transition-colors duration-state-change cursor-pointer disabled:opacity-50 disabled:cursor-default ${
          checked ? activeBg : 'bg-surface-container-highest border-outline-variant'
        }`}
      >
        <span
          aria-hidden="true"
          className={`absolute top-1/2 -translate-y-1/2 w-3.5 h-3.5 rounded-full transition-all duration-state-change ${
            checked ? activeKnob : 'bg-on-surface-variant'
          }`}
          style={{ insetInlineStart: checked ? 'calc(100% - 1.125rem)' : '0.125rem' }}
        />
      </button>
    </div>
  );
}

export function SettingsModal() {
  const lang = useAppStore((s) => s.lang);
  const setLang = useAppStore((s) => s.setLang);
  const mode = useAppStore((s) => s.mode);
  const setMode = useAppStore((s) => s.setMode);
  const themeId = useAppStore((s) => s.themeId);
  const setTheme = useAppStore((s) => s.setTheme);
  const customAccent = useAppStore((s) => s.customAccent);
  const setCustomAccent = useAppStore((s) => s.setCustomAccent);
  const c1 = useAppStore((s) => s.c1);
  const c2 = useAppStore((s) => s.c2);
  const themeLabel = useAppStore((s) => s.themeLabel);
  const setSettingsOpen = useAppStore((s) => s.setSettingsOpen);
  const setLauncherOpen = useAppStore((s) => s.setLauncherOpen);
  const setModal = useAppStore((s) => s.setModal);
  const pushToast = useAppStore((s) => s.pushToast);

  const uiPrefs = usePrefsStore((s) => s.uiPrefs);
  const paletteConfig = usePrefsStore((s) => s.paletteConfig);
  const setUiPref = usePrefsStore((s) => s.setUiPref);
  const setPaletteSection = usePrefsStore((s) => s.setPaletteSection);
  const resetUiPrefs = usePrefsStore((s) => s.resetUiPrefs);
  const resetPaletteConfig = usePrefsStore((s) => s.resetPaletteConfig);

  const [tab, setTab] = useState<SettingsTab>('appearance');
  const [accentDraft, setAccentDraft] = useState('');
  const [accentError, setAccentError] = useState<string | null>(null);
  const [confirmClearRelations, setConfirmClearRelations] = useState(false);
  const [clearingRelations, setClearingRelations] = useState(false);

  const preset = getThemePreset(themeId);
  const effectiveAccent = customAccent ?? preset.c2;

  useEffect(() => {
    setAccentDraft(effectiveAccent);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [customAccent, preset.id, preset.c2]);

  const close = () => setSettingsOpen(false);

  const applyAccentDraft = (e?: FormEvent) => {
    e?.preventDefault();
    const raw = accentDraft.trim();
    if (!isHexColor(raw)) {
      setAccentError(pick(lang, 'أدخل لونًا سداسيًا صحيحًا مثل #10B981.', 'Enter a valid 6-digit hex color like #10B981.'));
      return;
    }
    const normalized = normalizeHex(raw);
    setAccentError(null);
    setCustomAccent(normalized);
    setAccentDraft(normalized);
    pushToast('success', pick(lang, `تم تطبيق اللون المميز ${normalized}`, `Custom accent ${normalized} applied`));
  };

  const clearAccent = () => {
    setAccentError(null);
    setCustomAccent(null);
    pushToast('info', pick(lang, 'تمت إزالة اللون المميز — عاد لون الثيم الأساسي', 'Custom accent removed — theme accent restored'));
  };

  const clearAllRelations = async () => {
    if (clearingRelations) return;
    setClearingRelations(true);
    try {
      const count = await bridge.projects.clearAllRelations();
      setConfirmClearRelations(false);
      pushToast(
        'success',
        pick(lang, `تم مسح جميع علاقات الملفات (${count})`, `All file relations cleared (${count})`),
      );
    } catch (e) {
      pushToast('error', `${pick(lang, 'تعذّر مسح العلاقات', 'Could not clear relations')}: ${errorText(e)}`);
    } finally {
      setClearingRelations(false);
    }
  };

  const resetDefaults = () => {
    resetUiPrefs();
    resetPaletteConfig();
    pushToast(
      'success',
      pick(
        lang,
        'تمت استعادة الإعدادات الافتراضية للواجهة والمستكشف والمشغّل',
        'UI, explorer and launcher settings restored to defaults',
      ),
    );
  };

  const previewNow = () => {
    setSettingsOpen(false);
    setLauncherOpen(true);
  };

  const millerVisible = uiPrefs.explorerStyle === 'miller';
  const dualPresets = THEME_PRESETS.filter((p) => DUAL_THEME_IDS.includes(p.id));

  return (
    <div
      className="fixed inset-0 z-[80] bg-surface/80 backdrop-blur-[2px] flex items-center justify-center p-gutter-lg"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <section
        role="dialog"
        aria-modal="true"
        aria-label={pick(lang, 'الإعدادات', 'Settings')}
        className="w-full max-w-4xl max-h-[92vh] rounded-md bg-surface-container border border-secondary overflow-hidden flex flex-col animate-surface-enter"
      >
        {/* Header */}
        <header className="px-gutter-lg py-gutter-md bg-surface-container-low border-b border-outline flex items-center justify-between gap-gutter-md shrink-0">
          <div className="flex items-center gap-gutter-sm min-w-0">
            <span className="w-2.5 h-2.5 rounded-full bg-primary shrink-0" aria-hidden="true" />
            <Icon name="settings" className="text-title-md text-secondary shrink-0" />
            <div className="flex flex-col min-w-0">
              <h2 className="font-headline text-title-md text-on-surface truncate">
                {pick(lang, 'الإعدادات', 'Settings')}
              </h2>
              <span className="font-mono text-mono-sm text-on-surface-variant truncate" dir="ltr">
                settings --appearance --workspace
              </span>
            </div>
          </div>
          <button
            type="button"
            onClick={close}
            aria-label={pick(lang, 'إغلاق الإعدادات', 'Close settings')}
            className="inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface transition-colors duration-state-change cursor-pointer shrink-0"
          >
            <Icon name="close" className="text-title-md" />
          </button>
        </header>

        {/* Tabs */}
        <div
          role="tablist"
          aria-label={pick(lang, 'أقسام الإعدادات', 'Settings tabs')}
          className="px-gutter-lg py-gutter-sm bg-surface-container-low border-b border-outline flex flex-wrap items-center gap-gutter-xs shrink-0"
        >
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'appearance'}
            onClick={() => setTab('appearance')}
            className={`inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm border font-label text-label-md transition-colors duration-state-change cursor-pointer ${
              tab === 'appearance'
                ? 'bg-primary text-on-primary border-primary'
                : 'bg-surface-container border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
            }`}
          >
            <Icon name="palette" className="text-label-lg" />
            <span>{pick(lang, 'المظهر واللغة', 'Appearance & Language')}</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'workspace'}
            onClick={() => setTab('workspace')}
            className={`inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm border font-label text-label-md transition-colors duration-state-change cursor-pointer ${
              tab === 'workspace'
                ? 'bg-primary text-on-primary border-primary'
                : 'bg-surface-container border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
            }`}
          >
            <Icon name="keyboard" className="text-label-lg" />
            <span>{pick(lang, 'قائمة مساحة العمل', 'Workspace Launcher')}</span>
          </button>
        </div>

        {/* Body */}
        <div className="p-gutter-lg min-h-0 overflow-y-auto flex-1 flex flex-col gap-gutter-lg">
          {tab === 'appearance' ? (
            <>
              {/* Language */}
              <Section
                icon="translate"
                title={pick(lang, 'اللغة والاتجاه', 'Language & Direction')}
                subtitle="i18n --instant --rtl-ltr"
              >
                <div className="grid grid-cols-2 gap-gutter-sm">
                  {(['ar', 'en'] as const).map((code) => {
                    const active = lang === code;
                    return (
                      <button
                        key={code}
                        type="button"
                        onClick={() => setLang(code)}
                        aria-pressed={active}
                        className={`px-gutter-md py-gutter-sm rounded-md border flex items-center justify-between gap-gutter-sm transition-colors duration-state-change cursor-pointer ${
                          active
                            ? 'bg-primary-container text-on-primary-container border-primary'
                            : 'bg-surface-container border-outline text-on-surface hover:border-outline-variant'
                        }`}
                      >
                        <span className="flex items-center gap-gutter-sm">
                          <Icon name={code === 'ar' ? 'language' : 'translate'} className="text-title-md" />
                          <span className="font-label text-label-md">
                            {code === 'ar'
                              ? pick(lang, 'العربية (RTL)', 'Arabic (RTL)')
                              : pick(lang, 'الإنجليزية (LTR)', 'English (LTR)')}
                          </span>
                        </span>
                        {active ? <Icon name="check_circle" filled className="text-title-md text-primary" /> : null}
                      </button>
                    );
                  })}
                </div>
              </Section>

              {/* Base mode */}
              <Section
                icon="brightness_6"
                title={pick(lang, 'الوضع الأساسي', 'Base Mode')}
                subtitle="theme --mode dark|light"
              >
                <div className="grid grid-cols-2 gap-gutter-sm">
                  {(['dark', 'light'] as const).map((m) => {
                    const active = mode === m;
                    return (
                      <button
                        key={m}
                        type="button"
                        onClick={() => setMode(m)}
                        aria-pressed={active}
                        className={`px-gutter-md py-gutter-sm rounded-md border flex items-center justify-between gap-gutter-sm transition-colors duration-state-change cursor-pointer ${
                          active
                            ? 'bg-primary-container text-on-primary-container border-primary'
                            : 'bg-surface-container border-outline text-on-surface hover:border-outline-variant'
                        }`}
                      >
                        <span className="flex items-center gap-gutter-sm">
                          <Icon name={m === 'dark' ? 'dark_mode' : 'light_mode'} className="text-title-md" />
                          <span className="font-label text-label-md">
                            {m === 'dark' ? pick(lang, 'داكن', 'Dark') : pick(lang, 'فاتح', 'Light')}
                          </span>
                        </span>
                        {active ? <Icon name="check_circle" filled className="text-title-md text-primary" /> : null}
                      </button>
                    );
                  })}
                </div>
              </Section>

              {/* Theme carousel */}
              <Section
                icon="palette"
                title={pick(lang, 'الثيمات المزدوجة', 'Dual-Tone Themes')}
                subtitle="theme --presets 5 + matrix"
                right={
                  <span
                    className="hidden sm:inline-flex items-center gap-1.5 px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline font-mono text-mono-sm text-on-surface-variant max-w-[280px] truncate"
                    dir="ltr"
                    title={themeLabel}
                  >
                    <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: c1 }} />
                    <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: c2 }} />
                    <span className="truncate">{themeLabel}</span>
                  </span>
                }
              >
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-gutter-sm">
                  {dualPresets.map((p) => (
                    <ThemeMiniCard
                      key={p.id}
                      preset={p}
                      mode={mode}
                      selected={themeId === p.id}
                      lang={lang}
                      onSelect={() => setTheme(p.id)}
                    />
                  ))}
                  <MatrixMiniCard
                    selected={themeId === 'matrix'}
                    lang={lang}
                    onSelect={() => setTheme('matrix')}
                  />
                </div>
                <span className="font-label text-label-sm text-on-surface-variant">
                  {pick(
                    lang,
                    'كل بطاقة تعرض الثيم كما سيظهر فعليًا في الوضع الداكن أو الفاتح — التغيير فوري على كامل الواجهة.',
                    'Each card previews the palette exactly as it renders in Dark or Light — changes repaint the whole shell instantly.',
                  )}
                </span>
              </Section>

              {/* Custom accent */}
              <Section
                icon="colorize"
                title={pick(lang, 'اللون المميز المخصص', 'Custom Accent Color')}
                subtitle="theme --accent #RRGGBB"
              >
                <form onSubmit={applyAccentDraft} className="flex flex-col gap-gutter-sm">
                  <div className="flex flex-wrap items-center gap-gutter-sm">
                    <label className="inline-flex items-center gap-gutter-xs">
                      <span className="sr-only">{pick(lang, 'اختيار اللون', 'Pick color')}</span>
                      <input
                        type="color"
                        value={effectiveAccent}
                        onChange={(e) => {
                          const val = e.target.value;
                          setAccentDraft(val);
                          setAccentError(null);
                          setCustomAccent(val);
                        }}
                        className="w-11 h-9 rounded-sm bg-surface-container border border-outline cursor-pointer p-0.5"
                      />
                    </label>
                    <div className="flex items-center gap-gutter-xs flex-1 min-w-[200px] rounded bg-surface border border-outline px-gutter-sm focus-within:border-secondary">
                      <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
                        HEX
                      </span>
                      <input
                        type="text"
                        value={accentDraft}
                        onChange={(e) => {
                          setAccentDraft(e.target.value);
                          if (accentError) setAccentError(null);
                        }}
                        placeholder="#10B981"
                        maxLength={7}
                        spellCheck={false}
                        autoComplete="off"
                        dir="ltr"
                        aria-label={pick(lang, 'قيمة اللون HEX', 'Hex color value')}
                        className="flex-1 min-w-0 bg-transparent border-0 p-0 py-gutter-xs font-mono text-mono-md text-on-surface placeholder:text-on-surface-variant focus:outline-none focus:ring-0"
                      />
                    </div>
                    <button
                      type="submit"
                      className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer"
                    >
                      <Icon name="check" className="text-label-lg" />
                      <span>{pick(lang, 'تطبيق اللون', 'Apply accent')}</span>
                    </button>
                    {customAccent ? (
                      <button
                        type="button"
                        onClick={clearAccent}
                        className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-outline text-on-surface hover:border-error hover:text-error font-label text-label-md transition-colors duration-state-change cursor-pointer"
                      >
                        <Icon name="format_color_reset" className="text-label-lg" />
                        <span>{pick(lang, 'إزالة اللون المخصص', 'Remove custom accent')}</span>
                      </button>
                    ) : null}
                  </div>

                  {accentError ? (
                    <div
                      className="px-gutter-sm py-gutter-xs rounded-sm bg-error-container/40 border border-error font-label text-label-sm text-on-error-container flex items-start gap-gutter-xs"
                      role="alert"
                    >
                      <Icon name="error" className="text-title-md text-error shrink-0" />
                      <span>{accentError}</span>
                    </div>
                  ) : null}

                  <div className="flex flex-wrap items-center gap-gutter-sm font-mono text-mono-sm text-on-surface-variant">
                    <span className="inline-flex items-center gap-gutter-xs">
                      <span
                        className="w-4 h-4 rounded-sm border border-outline"
                        style={{ backgroundColor: c1 }}
                      />
                      c1 {c1}
                    </span>
                    <span className="inline-flex items-center gap-gutter-xs">
                      <span
                        className="w-4 h-4 rounded-sm border border-outline"
                        style={{ backgroundColor: c2 }}
                      />
                      c2 {c2}
                    </span>
                    <span>
                      {customAccent
                        ? pick(lang, 'لون مخصص مُفعّل (مع ضبط التباين تلقائيًا)', 'Custom accent active (contrast auto-clamped)')
                        : pick(lang, 'يُستخدم لون الثيم الأساسي', 'Using the theme accent')}
                    </span>
                  </div>
                </form>
              </Section>

              {/* Explorer style */}
              <Section
                icon="account_tree"
                title={pick(lang, 'نمط المستكشف', 'Explorer Style')}
                subtitle="explorer --style miller|classic"
              >
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-gutter-sm">
                  {EXPLORER_STYLES.map((opt) => {
                    const active = uiPrefs.explorerStyle === opt.id;
                    return (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setUiPref('explorerStyle', opt.id)}
                        aria-pressed={active}
                        className={`p-gutter-md rounded-md border flex items-start gap-gutter-sm text-start transition-colors duration-state-change cursor-pointer ${
                          active
                            ? 'bg-primary-container text-on-primary-container border-primary'
                            : 'bg-surface-container border-outline text-on-surface hover:border-outline-variant'
                        }`}
                      >
                        <Icon name={opt.icon} className="text-title-md shrink-0 mt-0.5" />
                        <span className="flex flex-col gap-0.5 min-w-0 flex-1">
                          <span className="font-label text-label-md">{pick(lang, opt.ar, opt.en)}</span>
                          <span className="font-label text-label-sm opacity-80">
                            {pick(lang, opt.descAr, opt.descEn)}
                          </span>
                        </span>
                        {active ? <Icon name="check_circle" filled className="text-title-md shrink-0" /> : null}
                      </button>
                    );
                  })}
                </div>
              </Section>

              {/* Miller settings — hidden in Classic Explorer */}
              {millerVisible ? (
                <Section
                  icon="view_week"
                  title={pick(lang, 'إعدادات أعمدة Miller', 'Miller Columns Settings')}
                  subtitle="explorer --miller"
                >
                  {/* Column width */}
                  <div className="flex flex-col gap-gutter-xs">
                    <div className="flex items-center justify-between gap-gutter-sm">
                      <label htmlFor="miller-col-width" className="font-label text-label-md text-on-surface">
                        {pick(lang, 'عرض العمود', 'Column Width')}
                      </label>
                      <span className="font-mono text-mono-md text-secondary tnum" dir="ltr">
                        {uiPrefs.millerColumnWidth}px
                      </span>
                    </div>
                    <input
                      id="miller-col-width"
                      type="range"
                      min={300}
                      max={900}
                      step={10}
                      value={uiPrefs.millerColumnWidth}
                      onChange={(e) => setUiPref('millerColumnWidth', Number(e.target.value))}
                      className="w-full accent-[rgb(var(--color-primary))] cursor-pointer"
                    />
                    <div className="flex items-center justify-between font-mono text-mono-sm text-on-surface-variant" dir="ltr">
                      <span>300px</span>
                      <span>900px</span>
                    </div>
                  </div>

                  {/* Max visible columns */}
                  <div className="flex flex-col gap-gutter-xs">
                    <span className="font-label text-label-md text-on-surface">
                      {pick(lang, 'أقصى عدد أعمدة مرئية', 'Max Visible Columns')}
                    </span>
                    <div className="flex flex-wrap items-center gap-gutter-xs">
                      {MAX_COLUMN_OPTIONS.map((n) => {
                        const active = uiPrefs.millerMaxColumns === n;
                        return (
                          <button
                            key={n}
                            type="button"
                            onClick={() => setUiPref('millerMaxColumns', n)}
                            aria-pressed={active}
                            className={`w-12 py-gutter-xs rounded-sm border font-mono text-mono-md tnum transition-colors duration-state-change cursor-pointer ${
                              active
                                ? 'bg-primary text-on-primary border-primary'
                                : 'bg-surface-container border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
                            }`}
                            dir="ltr"
                          >
                            {n}
                          </button>
                        );
                      })}
                      <span className="font-label text-label-sm text-on-surface-variant">
                        {pick(lang, 'من 3 إلى 6 أعمدة', 'From 3 to 6 columns')}
                      </span>
                    </div>
                  </div>

                  {/* Preview mode */}
                  <div className="flex flex-col gap-gutter-xs">
                    <span className="font-label text-label-md text-on-surface">
                      {pick(lang, 'وضع المعاينة', 'Preview Mode')}
                    </span>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-gutter-sm">
                      {PREVIEW_MODES.map((opt) => {
                        const active = uiPrefs.millerPreviewMode === opt.id;
                        return (
                          <button
                            key={opt.id}
                            type="button"
                            onClick={() => setUiPref('millerPreviewMode', opt.id)}
                            aria-pressed={active}
                            className={`px-gutter-md py-gutter-sm rounded-md border flex items-center justify-between gap-gutter-sm transition-colors duration-state-change cursor-pointer ${
                              active
                                ? 'bg-primary-container text-on-primary-container border-primary'
                                : 'bg-surface-container border-outline text-on-surface hover:border-outline-variant'
                            }`}
                          >
                            <span className="flex items-center gap-gutter-sm min-w-0">
                              <Icon name={opt.icon} className="text-title-md shrink-0" />
                              <span className="font-label text-label-md truncate" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
                                {pick(lang, opt.ar, opt.en)}
                              </span>
                            </span>
                            {active ? <Icon name="check_circle" filled className="text-title-md shrink-0" /> : null}
                          </button>
                        );
                      })}
                    </div>
                  </div>

                  <div className="flex flex-col gap-gutter-sm">
                    <ToggleRow
                      icon="mouse"
                      title={pick(lang, 'معاينة المجلدات عند التحويم', 'Hover Folder Peeking')}
                      description={pick(
                        lang,
                        'إظهار محتويات المجلد الموجود تحت المؤشر تلقائيًا.',
                        'Peek at the folder under the pointer automatically.',
                      )}
                      checked={uiPrefs.millerHoverPeek}
                      onChange={(next) => setUiPref('millerHoverPeek', next)}
                    />
                  </div>
                </Section>
              ) : null}

              {/* Motion & accessibility — always visible in both Miller & Classic modes */}
              <Section
                icon="animation"
                title={pick(lang, 'الحركة وإمكانية الوصول', 'Motion & Accessibility')}
                subtitle="ui --reduce-motion"
              >
                <ToggleRow
                  icon="animation"
                  title={pick(lang, 'تقليل الحركة', 'Reduce Motion')}
                  description={pick(
                    lang,
                    'تعطيل حركات الواجهة وتخطي عرض إقلاع Matrix تلقائيًا.',
                    'Disable UI motion and skip the Matrix boot overlay automatically.',
                  )}
                  checked={uiPrefs.reduceMotion}
                  onChange={(next) => setUiPref('reduceMotion', next)}
                  accent="secondary"
                />
              </Section>

              {/* Profile & Quest sync: local / ICS / Google OAuth modes */}
              <Section
                icon="sync"
                title={pick(lang, 'الملف الشخصي ومزامنة المهام', 'Profile & Quest Sync')}
                subtitle="local | ics | google_oauth"
                right={
                  <span className="px-gutter-sm py-0.5 rounded-sm bg-secondary-container text-on-secondary-container border border-secondary font-mono text-mono-sm" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
                    {pick(lang, 'مزامنة // المهام', 'SYNC // HUD')}
                  </span>
                }
              >
                <QuestSyncPanel />
              </Section>

              {/* Danger zone — Clear All Relations */}
              <Section
                icon="delete_sweep"
                title={pick(lang, 'منطقة الخطر', 'Danger Zone')}
                subtitle="relations --clear-all"
                tone="danger"
              >
                {!confirmClearRelations ? (
                  <div className="flex flex-wrap items-center justify-between gap-gutter-md">
                    <div className="flex items-start gap-gutter-sm min-w-0 flex-1">
                      <Icon name="hub" className="text-title-md text-error shrink-0 mt-0.5" />
                      <div className="flex flex-col gap-0.5 min-w-0">
                        <span className="font-label text-label-md text-on-surface">
                          {pick(lang, 'مسح كل العلاقات', 'Clear All Relations')}
                        </span>
                        <span className="font-label text-label-sm text-on-surface-variant">
                          {pick(
                            lang,
                            'حذف جميع أشجار العلاقات والروابط بين الملفات في كل المشاريع نهائيًا. لا يمكن التراجع.',
                            'Permanently delete every relation tree and file link across all projects. This cannot be undone.',
                          )}
                        </span>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => setConfirmClearRelations(true)}
                      className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-error text-error hover:bg-error hover:text-on-error font-label text-label-md transition-colors duration-state-change cursor-pointer shrink-0"
                    >
                      <Icon name="delete_sweep" className="text-label-lg" />
                      <span>{pick(lang, 'مسح كل العلاقات', 'Clear All Relations')}</span>
                    </button>
                  </div>
                ) : (
                  <div className="px-gutter-sm py-gutter-sm rounded-sm bg-error-container/30 border border-error flex flex-wrap items-center justify-between gap-gutter-sm">
                    <span className="font-label text-label-sm text-on-error-container flex items-start gap-gutter-xs">
                      <Icon name="warning" className="text-title-md text-error shrink-0" />
                      <span>
                        {pick(
                          lang,
                          'سيتم حذف جميع العلاقات في كل المشاريع نهائيًا. هل أنت متأكد؟',
                          'Every relation in every project will be permanently deleted. Are you sure?',
                        )}
                      </span>
                    </span>
                    <span className="flex items-center gap-gutter-xs shrink-0">
                      <button
                        type="button"
                        disabled={clearingRelations}
                        onClick={() => void clearAllRelations()}
                        className="inline-flex items-center gap-gutter-xs px-gutter-md py-0.5 rounded-sm bg-error text-on-error hover:bg-error/85 font-label text-label-sm transition-colors duration-state-change cursor-pointer disabled:opacity-50"
                      >
                        <Icon name={clearingRelations ? 'hourglass_top' : 'delete_forever'} className="text-label-md" />
                        <span>
                          {clearingRelations
                            ? pick(lang, 'جارٍ المسح...', 'Clearing...')
                            : pick(lang, 'تأكيد المسح النهائي', 'Confirm permanent clear')}
                        </span>
                      </button>
                      <button
                        type="button"
                        disabled={clearingRelations}
                        onClick={() => setConfirmClearRelations(false)}
                        className="px-gutter-md py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface font-label text-label-sm cursor-pointer disabled:opacity-50"
                      >
                        {pick(lang, 'إلغاء', 'Cancel')}
                      </button>
                    </span>
                  </div>
                )}
              </Section>
            </>
          ) : (
            <>
              {/* Keybinding recorder */}
              <Section
                icon="keyboard"
                title={pick(lang, 'مسجّل اختصارات المشغّل', 'Launcher Keybinding Recorder')}
                subtitle="shortcut --global-hook --game-style"
                right={
                  <button
                    type="button"
                    onClick={() => setModal('security')}
                    className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary font-label text-label-sm transition-colors duration-state-change cursor-pointer"
                  >
                    <Icon name="shield" className="text-label-md text-secondary" />
                    <span>{pick(lang, 'حماية البرنامج', 'Security & Password')}</span>
                  </button>
                }
              >
                <KeybindingRecorder />
              </Section>

              {/* Launcher sections visibility */}
              <Section
                icon="view_agenda"
                title={pick(lang, 'أقسام مشغّل الأوامر', 'Launcher Sections Visibility')}
                subtitle="quick_palette_config_v1"
              >
                <div className="flex flex-col gap-gutter-sm">
                  {PALETTE_SECTIONS.map((sec) => (
                    <ToggleRow
                      key={sec.key}
                      icon={sec.icon}
                      title={pick(lang, sec.ar, sec.en)}
                      description={pick(lang, sec.descAr, sec.descEn)}
                      checked={paletteConfig[sec.key]}
                      onChange={(next) => setPaletteSection(sec.key, next)}
                    />
                  ))}
                </div>
              </Section>

              {/* Tabs & UI behaviour */}
              <Section
                icon="tab"
                title={pick(lang, 'سلوك التبويبات والواجهة', 'Tabs & UI Behaviour')}
                subtitle="ui_prefs_v1"
              >
                <div className="flex flex-col gap-gutter-sm">
                  <ToggleRow
                    icon="open_in_new"
                    title={pick(lang, 'فتح المشروع في تبويب جديد دائمًا', 'Always open projects in a new tab')}
                    description={pick(
                      lang,
                      'عند التفعيل يُفتح كل مشروع في تبويب مستقل بدل استبدال التبويب النشط.',
                      'When enabled, every project opens in its own tab instead of replacing the active tab.',
                    )}
                    checked={uiPrefs.openProjectInNewTab}
                    onChange={(next) => setUiPref('openProjectInNewTab', next)}
                  />
                  <ToggleRow
                    icon="bookmarks"
                    title={pick(lang, 'إظهار شريط الإشارات', 'Show bookmarks bar')}
                    description={pick(lang, 'اختصار التبديل: Ctrl+Shift+B', 'Toggle shortcut: Ctrl+Shift+B')}
                    checked={uiPrefs.showBookmarksBar}
                    onChange={(next) => setUiPref('showBookmarksBar', next)}
                    accent="secondary"
                  />
                </div>
              </Section>
            </>
          )}
        </div>

        {/* Footer */}
        <footer className="px-gutter-lg py-gutter-md bg-surface-container-low border-t border-outline flex flex-wrap items-center justify-end gap-gutter-sm shrink-0">
          <button
            type="button"
            onClick={resetDefaults}
            className="me-auto inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-outline text-on-surface hover:border-warning hover:text-warning font-label text-label-md transition-colors duration-state-change cursor-pointer"
          >
            <Icon name="restart_alt" className="text-label-lg" />
            <span>{pick(lang, 'استعادة الافتراضيات', 'Reset Defaults')}</span>
          </button>
          <button
            type="button"
            onClick={close}
            className="px-gutter-md py-gutter-xs rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-outline-variant font-label text-label-md transition-colors duration-state-change cursor-pointer"
          >
            {pick(lang, 'إغلاق', 'Close')}
          </button>
          <button
            type="button"
            onClick={previewNow}
            className="inline-flex items-center gap-gutter-xs px-gutter-lg py-gutter-xs rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer"
          >
            <Icon name="play_arrow" className="text-label-lg" />
            <span>{pick(lang, 'معاينة الآن', 'Preview Now')}</span>
          </button>
        </footer>
      </section>
    </div>
  );
}
