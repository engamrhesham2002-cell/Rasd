// Omarchy Dual-Tone mini-window preview card used by the launcher Theme Carousel and
// the Settings → Appearance tab. Shows the palette exactly as it renders in Dark or Light.

import { pick } from '../lib/i18n';
import type { Lang, ThemeMode, ThemePreset } from '../lib/types';
import { RasdLogoSvg } from './RasdLogoSvg';

export interface ThemeMiniCardProps {
  preset: ThemePreset;
  mode: ThemeMode;
  selected: boolean;
  lang: Lang;
  onSelect: () => void;
}

export function ThemeMiniCard({ preset, mode, selected, lang, onSelect }: ThemeMiniCardProps) {
  const isDark = mode === 'dark';
  const bg = isDark ? preset.darkBg : preset.lightBg;
  const cardBg = isDark ? preset.darkCard : preset.lightCard;
  const defaultBorder = isDark ? preset.darkBorder : preset.lightBorder;
  const textCol = isDark ? preset.darkText : preset.lightText;
  const borderCol = selected ? preset.c1 : defaultBorder;

  return (
    <button
      type="button"
      onClick={onSelect}
      aria-pressed={selected}
      style={{ backgroundColor: bg, borderColor: borderCol }}
      className={`p-gutter-sm rounded-md border flex flex-col gap-gutter-sm text-start transition-all duration-state-change cursor-pointer hover:-translate-y-[1px] ${
        selected ? 'ring-1 ring-offset-0' : ''
      }`}
    >
      <div
        style={{ backgroundColor: cardBg, borderColor: borderCol }}
        className="w-full rounded-sm border p-gutter-sm flex flex-col gap-gutter-xs"
      >
        <div className="flex items-center justify-between">
          <RasdLogoSvg c1={preset.c1} c2={preset.c2} className="w-12 h-3.5" title={preset.name} />
          <span style={{ backgroundColor: preset.c2 }} className="w-2 h-2 rounded-full" aria-hidden="true" />
        </div>
        <div className="flex items-center gap-gutter-xs" aria-hidden="true">
          <span style={{ backgroundColor: preset.c1 }} className="h-1.5 flex-1 rounded-full" />
          <span style={{ backgroundColor: preset.c2 }} className="h-1.5 w-6 rounded-full" />
        </div>
      </div>
      <div className="flex items-center justify-between w-full px-gutter-xs gap-gutter-xs" dir="ltr">
        <span style={{ color: textCol }} className="font-mono text-mono-sm font-semibold truncate">
          {preset.name}
        </span>
        <span style={{ color: selected ? preset.c1 : textCol, opacity: selected ? 1 : 0.72 }} className="font-mono text-mono-sm shrink-0">
          {selected ? pick(lang, 'نشط', 'ACTIVE') : preset.pair}
        </span>
      </div>
    </button>
  );
}

export interface MatrixMiniCardProps {
  selected: boolean;
  lang: Lang;
  onSelect: () => void;
}

/** Legacy Classic Matrix preview card (dark void + matrix green + cyan). */
export function MatrixMiniCard({ selected, lang, onSelect }: MatrixMiniCardProps) {
  const c1 = '#00E5FF';
  const c2 = '#00FF66';
  const borderCol = selected ? c2 : '#173A2A';
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-pressed={selected}
      style={{ backgroundColor: '#070A0E', borderColor: borderCol }}
      className="p-gutter-sm rounded-md border flex flex-col gap-gutter-sm text-start transition-all duration-state-change cursor-pointer hover:-translate-y-[1px]"
    >
      <div
        style={{ backgroundColor: '#0A1014', borderColor: borderCol }}
        className="w-full rounded-sm border p-gutter-sm flex flex-col gap-gutter-xs"
      >
        <div className="flex items-center justify-between">
          <RasdLogoSvg c1={c1} c2={c2} className="w-12 h-3.5" title="Classic Matrix" />
          <span style={{ backgroundColor: c2 }} className="w-2 h-2 rounded-full" aria-hidden="true" />
        </div>
        <div className="flex items-center gap-gutter-xs font-mono text-[9px] leading-none" style={{ color: c2 }} dir="ltr">
          <span className="opacity-80">01001</span>
          <span className="flex-1 h-1.5 rounded-full" style={{ backgroundColor: c2 }} />
          <span className="opacity-60">RASD</span>
        </div>
      </div>
      <div className="flex items-center justify-between w-full px-gutter-xs gap-gutter-xs" dir="ltr">
        <span style={{ color: '#00FF66' }} className="font-mono text-mono-sm font-semibold truncate">
          Classic Matrix
        </span>
        <span style={{ color: selected ? c1 : '#5C8F7A' }} className="font-mono text-mono-sm shrink-0">
          {selected ? pick(lang, 'نشط', 'ACTIVE') : pick(lang, 'المصفوفة', 'Matrix')}
        </span>
      </div>
    </button>
  );
}
