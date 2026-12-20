// RASD theme engine — Base Mode (dark | light) × 5 Dual-Tone Omarchy themes + Classic Matrix
// + custom accent color with automatic WCAG luminance contrast clamping (`readableAccent`).
//
// All tokens are written to :root as RGB channel triplets (`"r g b"`) so Tailwind's
// `rgb(var(--color-*) / <alpha-value>)` mapping repaints the whole shell instantly.

import { bridge, isTauri } from './bridge';
import type { AppliedTheme, ThemeId, ThemeMode, ThemePreset, ThemeTokens } from './types';

let iconSyncTimer: number | null = null;
let lastSyncedIconSig = '';

function scheduleThemeAppIconSync(
  themeId: ThemeId,
  mode: ThemeMode,
  c1: string,
  c2: string,
  bg: string,
): void {
  if (typeof window === 'undefined' || !isTauri()) return;
  const themeKey = `${themeId}_${mode}_${c1.replace('#', '')}_${c2.replace('#', '')}`.toLowerCase();
  const sig = `${themeKey}|${bg.toUpperCase()}`;
  if (sig === lastSyncedIconSig) return;
  if (iconSyncTimer !== null) {
    window.clearTimeout(iconSyncTimer);
  }
  iconSyncTimer = window.setTimeout(() => {
    iconSyncTimer = null;
    if (sig === lastSyncedIconSig) return;
    lastSyncedIconSig = sig;
    void bridge.platform.setThemeAppIcon(themeKey, c1, c2, bg).catch(() => {
      // Reset signature on transient failure so a subsequent change can retry.
      if (lastSyncedIconSig === sig) lastSyncedIconSig = '';
    });
  }, 180);
}

export const THEME_PRESETS: readonly ThemePreset[] = [
  {
    id: 'rasd-cyber',
    name: 'RASD Cyber',
    nameAr: 'راصد سايبر',
    pair: 'Cyan + Emerald',
    pairAr: 'سماوي + زمردي',
    c1: '#06B6D4',
    c2: '#10B981',
    darkBg: '#0B0F14',
    darkCard: '#111720',
    darkBorder: '#1E293B',
    darkText: '#EEF1F8',
    lightBg: '#F1F5F9',
    lightCard: '#FFFFFF',
    lightBorder: '#CBD5E1',
    lightText: '#0F172A',
  },
  {
    id: 'tokyo-night',
    name: 'Tokyo Night',
    nameAr: 'طوكيو نايت',
    pair: 'Blue + Violet',
    pairAr: 'أزرق + بنفسجي',
    c1: '#3B82F6',
    c2: '#A855F7',
    darkBg: '#0D1117',
    darkCard: '#151B26',
    darkBorder: '#242E42',
    darkText: '#E2E8F0',
    lightBg: '#F3F4F8',
    lightCard: '#FFFFFF',
    lightBorder: '#CBD5E1',
    lightText: '#1E1B4B',
  },
  {
    id: 'nordic-frost',
    name: 'Nordic Frost',
    nameAr: 'نورديك فروست',
    pair: 'Sky + Mint',
    pairAr: 'سماوي + نعناعي',
    c1: '#38BDF8',
    c2: '#2DD4BF',
    darkBg: '#0B1218',
    darkCard: '#121D26',
    darkBorder: '#1E3240',
    darkText: '#E6F4F9',
    lightBg: '#F0F7FA',
    lightCard: '#FFFFFF',
    lightBorder: '#BAE6FD',
    lightText: '#0C4A6E',
  },
  {
    id: 'gruvbox-forge',
    name: 'Gruvbox Forge',
    nameAr: 'جروفبوكس فورج',
    pair: 'Amber + Coral',
    pairAr: 'كهرماني + مرجاني',
    c1: '#F59E0B',
    c2: '#F97316',
    darkBg: '#12100E',
    darkCard: '#1B1714',
    darkBorder: '#332B24',
    darkText: '#FEF3C7',
    lightBg: '#FAF6F0',
    lightCard: '#FFFFFF',
    lightBorder: '#FDE68A',
    lightText: '#451A03',
  },
  {
    id: 'rose-pine',
    name: 'Rosé Pine',
    nameAr: 'روز باين',
    pair: 'Rose + Gold',
    pairAr: 'وردي + ذهبي',
    c1: '#F43F5E',
    c2: '#EAB308',
    darkBg: '#120D14',
    darkCard: '#1B141E',
    darkBorder: '#36263D',
    darkText: '#FFE4E6',
    lightBg: '#FAF4F6',
    lightCard: '#FFFFFF',
    lightBorder: '#FECDD3',
    lightText: '#4C0519',
  },
  {
    id: 'matrix',
    name: 'Matrix Classic',
    nameAr: 'ماتريكس الكلاسيكي',
    pair: 'Matrix Green + Cyan',
    pairAr: 'أخضر ماتريكس + سماوي',
    c1: '#00E5FF',
    c2: '#00FF66',
    darkBg: '#070A0E',
    darkCard: '#0A1210',
    darkBorder: '#123326',
    darkText: '#D7FFE6',
    lightBg: '#EEF7F1',
    lightCard: '#FFFFFF',
    lightBorder: '#A7D7BC',
    lightText: '#04231A',
  },
] as const;

export const DUAL_THEME_IDS: readonly ThemeId[] = [
  'rasd-cyber',
  'tokyo-night',
  'nordic-frost',
  'gruvbox-forge',
  'rose-pine',
];

export const ALL_THEME_IDS: readonly ThemeId[] = [...DUAL_THEME_IDS, 'matrix'];

const FALLBACK_PRESET = THEME_PRESETS[0] as ThemePreset;

export function getThemePreset(id: string | null | undefined): ThemePreset {
  return THEME_PRESETS.find((t) => t.id === id) ?? FALLBACK_PRESET;
}

export function isThemeId(id: unknown): id is ThemeId {
  return typeof id === 'string' && THEME_PRESETS.some((t) => t.id === id);
}

// ---------------------------------------------------------------------------
// Color math (sRGB, WCAG 2.x relative luminance)
// ---------------------------------------------------------------------------

export interface Rgb {
  r: number;
  g: number;
  b: number;
}

export function normalizeHex(input: string): string {
  let hex = input.trim().replace(/^#/, '');
  if (hex.length === 3) {
    hex = hex
      .split('')
      .map((ch) => ch + ch)
      .join('');
  }
  if (!/^[0-9a-fA-F]{6}$/.test(hex)) return '#000000';
  return `#${hex.toUpperCase()}`;
}

export function isHexColor(input: unknown): input is string {
  return typeof input === 'string' && /^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(input.trim());
}

export function hexToRgb(hex: string): Rgb {
  const h = normalizeHex(hex).slice(1);
  return {
    r: parseInt(h.slice(0, 2), 16),
    g: parseInt(h.slice(2, 4), 16),
    b: parseInt(h.slice(4, 6), 16),
  };
}

export function rgbToHex({ r, g, b }: Rgb): string {
  const clamp = (v: number) => Math.max(0, Math.min(255, Math.round(v)));
  return `#${[clamp(r), clamp(g), clamp(b)]
    .map((v) => v.toString(16).padStart(2, '0'))
    .join('')
    .toUpperCase()}`;
}

export function rgbToChannels(rgb: Rgb): string {
  const clamp = (v: number) => Math.max(0, Math.min(255, Math.round(v)));
  return `${clamp(rgb.r)} ${clamp(rgb.g)} ${clamp(rgb.b)}`;
}

export function mixHex(a: string, b: string, t: number): string {
  const ca = hexToRgb(a);
  const cb = hexToRgb(b);
  const k = Math.max(0, Math.min(1, t));
  return rgbToHex({
    r: ca.r + (cb.r - ca.r) * k,
    g: ca.g + (cb.g - ca.g) * k,
    b: ca.b + (cb.b - ca.b) * k,
  });
}

function linearize(channel: number): number {
  const c = channel / 255;
  return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
}

/** WCAG relative luminance in [0, 1]. */
export function relativeLuminance(hex: string): number {
  const { r, g, b } = hexToRgb(hex);
  return 0.2126 * linearize(r) + 0.7152 * linearize(g) + 0.0722 * linearize(b);
}

/** WCAG contrast ratio in [1, 21]. */
export function contrastRatio(a: string, b: string): number {
  const la = relativeLuminance(a);
  const lb = relativeLuminance(b);
  const lighter = Math.max(la, lb);
  const darker = Math.min(la, lb);
  return (lighter + 0.05) / (darker + 0.05);
}

/**
 * Luminance contrast clamping: returns `accent` when it already reaches `minContrast`
 * against `bg`; otherwise progressively mixes it toward white (dark backgrounds) or
 * black (light backgrounds) until the WCAG ratio is satisfied.
 */
export function readableAccent(bgHex: string, accentHex: string, minContrast = 4.5): string {
  const bg = normalizeHex(bgHex);
  const accent = normalizeHex(accentHex);
  if (contrastRatio(bg, accent) >= minContrast) return accent;
  const darkBg = relativeLuminance(bg) < 0.4;
  const toward = darkBg ? '#FFFFFF' : '#000000';
  for (let t = 0.04; t <= 1.0001; t += 0.04) {
    const candidate = mixHex(accent, toward, t);
    if (contrastRatio(bg, candidate) >= minContrast) return candidate;
  }
  return toward;
}

/** Picks the most readable foreground (near-white or deep ink) for an accent background. */
export function bestTextOn(bgHex: string, deepInk?: string): string {
  const bg = normalizeHex(bgHex);
  const light = '#FFFFFF';
  const ink = deepInk ?? mixHex(bg, '#000000', 0.86);
  return contrastRatio(bg, light) >= contrastRatio(bg, ink) ? light : ink;
}

// ---------------------------------------------------------------------------
// Token builder
// ---------------------------------------------------------------------------

function exactCyberDark(): Record<string, string> {
  return {
    surface: '#0B0F14',
    'surface-container-low': '#0E131A',
    'surface-container': '#111720',
    'surface-container-high': '#161E29',
    'surface-container-highest': '#1D2735',
    'on-surface': '#EEF1F8',
    'on-surface-variant': '#94A3B8',
    outline: '#1E293B',
    'outline-variant': '#2B394D',
    primary: '#10B981',
    'on-primary': '#002113',
    'primary-container': '#003824',
    'on-primary-container': '#6FFBBE',
    secondary: '#06B6D4',
    'on-secondary': '#001F26',
    'secondary-container': '#003640',
    'on-secondary-container': '#ACEDFF',
    error: '#FF5449',
    'on-error': '#410002',
    warning: '#F59E0B',
    'on-warning': '#1F1400',
    success: '#10B981',
    'on-success': '#002113',
  };
}

/** Builds the full hex palette for a theme/mode/accent-combination. */
export function buildPalette(
  themeId: ThemeId,
  mode: ThemeMode,
  customAccent: string | null = null,
): Record<string, string> {
  const preset = getThemePreset(themeId);
  const accent = customAccent && isHexColor(customAccent) ? normalizeHex(customAccent) : null;

  if (preset.id === 'rasd-cyber' && mode === 'dark' && !accent) {
    const pal = exactCyberDark();
    return {
      ...pal,
      'error-container': mixHex(pal.surface, pal.error, 0.24),
      'on-error-container': readableAccent(mixHex(pal.surface, pal.error, 0.24), mixHex(pal.error, '#FFFFFF', 0.5), 4.5),
    };
  }

  const isDark = mode === 'dark';
  const surface = isDark ? preset.darkBg : preset.lightBg;
  const card = isDark ? preset.darkCard : preset.lightCard;
  const border = isDark ? preset.darkBorder : preset.lightBorder;
  const text = isDark ? preset.darkText : preset.lightText;

  const containerLow = isDark ? mixHex(surface, card, 0.55) : mixHex(surface, card, 0.55);
  const containerHigh = isDark ? mixHex(card, text, 0.045) : mixHex(card, text, 0.045);
  const containerHighest = isDark ? mixHex(card, text, 0.09) : mixHex(card, text, 0.09);
  const onSurfaceVariant = isDark ? mixHex(text, surface, 0.38) : mixHex(text, surface, 0.4);
  const outline = border;
  const outlineVariant = isDark ? mixHex(border, text, 0.14) : mixHex(border, text, 0.18);

  // Accent tokens: clamp accent luminance against the surface so text/icons stay legible.
  const primaryRaw = accent ?? preset.c2;
  const secondaryRaw = preset.c1;
  const primary = readableAccent(surface, primaryRaw, isDark ? 4.0 : 4.0);
  const secondary = readableAccent(surface, secondaryRaw, isDark ? 4.0 : 4.0);

  const onPrimary = bestTextOn(primary, isDark ? '#02150D' : undefined);
  const onSecondary = bestTextOn(secondary, isDark ? '#03161B' : undefined);

  const primaryContainer = isDark ? mixHex(surface, primary, 0.26) : mixHex(surface, primary, 0.16);
  const onPrimaryContainer = isDark
    ? readableAccent(primaryContainer, mixHex(primary, '#FFFFFF', 0.42), 4.5)
    : readableAccent(primaryContainer, mixHex(primary, '#000000', 0.35), 4.5);

  const secondaryContainer = isDark ? mixHex(surface, secondary, 0.26) : mixHex(surface, secondary, 0.16);
  const onSecondaryContainer = isDark
    ? readableAccent(secondaryContainer, mixHex(secondary, '#FFFFFF', 0.42), 4.5)
    : readableAccent(secondaryContainer, mixHex(secondary, '#000000', 0.35), 4.5);

  const error = isDark ? '#FF5449' : '#D92D20';
  const onError = bestTextOn(error, isDark ? '#3B0400' : undefined);
  const errorContainer = mixHex(surface, error, isDark ? 0.24 : 0.14);
  const onErrorContainer = isDark
    ? readableAccent(errorContainer, mixHex(error, '#FFFFFF', 0.5), 4.5)
    : readableAccent(errorContainer, mixHex(error, '#000000', 0.3), 4.5);

  const warning = isDark ? '#F59E0B' : '#B45309';
  const onWarning = bestTextOn(warning, isDark ? '#1F1400' : undefined);
  const success = isDark ? '#10B981' : '#047857';
  const onSuccess = bestTextOn(success, isDark ? '#002113' : undefined);

  return {
    surface,
    'surface-container-low': containerLow,
    'surface-container': card,
    'surface-container-high': containerHigh,
    'surface-container-highest': containerHighest,
    'on-surface': text,
    'on-surface-variant': onSurfaceVariant,
    outline,
    'outline-variant': outlineVariant,
    primary,
    'on-primary': onPrimary,
    'primary-container': primaryContainer,
    'on-primary-container': onPrimaryContainer,
    secondary,
    'on-secondary': onSecondary,
    'secondary-container': secondaryContainer,
    'on-secondary-container': onSecondaryContainer,
    error,
    'on-error': onError,
    'error-container': errorContainer,
    'on-error-container': onErrorContainer,
    warning,
    'on-warning': onWarning,
    success,
    'on-success': onSuccess,
  };
}

/** Converts the hex palette into CSS-variable channel triplets. */
export function buildTokens(
  themeId: ThemeId,
  mode: ThemeMode,
  customAccent: string | null = null,
): ThemeTokens {
  const palette = buildPalette(themeId, mode, customAccent);
  const out = {} as ThemeTokens;
  for (const [key, hex] of Object.entries(palette)) {
    out[key as keyof ThemeTokens] = rgbToChannels(hexToRgb(hex));
  }
  return out;
}

/** Applies the theme to the document root and returns the resolved theme state. */
export function applyThemeToDocument(
  themeId: ThemeId,
  mode: ThemeMode,
  customAccent: string | null = null,
): AppliedTheme {
  const preset = getThemePreset(themeId);
  const palette = buildPalette(themeId, mode, customAccent);
  const tokens = buildTokens(themeId, mode, customAccent);
  const c1 = palette.secondary;
  const c2 = palette.primary;

  const root = document.documentElement;
  for (const [key, channels] of Object.entries(tokens)) {
    root.style.setProperty(`--color-${key}`, channels);
  }
  root.style.setProperty('--rasd-c1', c1);
  root.style.setProperty('--rasd-c2', c2);
  root.dataset.rasdTheme = themeId;
  root.dataset.rasdMode = mode;

  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', palette.surface);

  scheduleThemeAppIconSync(themeId, mode, c1, c2, palette.surface);

  const label = mode === 'dark' ? 'Dark' : 'Light';
  return {
    themeId,
    mode,
    customAccent,
    tokens,
    c1,
    c2,
    label: `${preset.name} (${preset.pair}) · ${label}`,
  };
}
