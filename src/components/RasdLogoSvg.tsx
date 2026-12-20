// Iconic 2-color pixel-block RASD wordmark — the exact 4-path SVG from the Stitch design.
// R & S use theme `c1` (Secondary), A & D use theme `c2` (Primary); both update live on
// theme switches because the theme engine writes `--rasd-c1` / `--rasd-c2` on :root.

import type { CSSProperties } from 'react';

export interface RasdLogoSvgProps {
  /** Secondary accent hex (R & S paths). Falls back to `var(--rasd-c1)`. */
  c1?: string;
  /** Primary accent hex (A & D paths). Falls back to `var(--rasd-c2)`. */
  c2?: string;
  className?: string;
  title?: string;
}

export function RasdLogoSvg({ c1, c2, className, title = 'RASD' }: RasdLogoSvgProps) {
  const fillC1: CSSProperties = { fill: c1 ?? 'var(--rasd-c1)' };
  const fillC2: CSSProperties = { fill: c2 ?? 'var(--rasd-c2)' };

  return (
    <svg
      viewBox="0 0 260 72"
      className={className ?? 'w-14 h-4 shrink-0'}
      role="img"
      aria-label={title}
      focusable="false"
    >
      <title>{title}</title>
      {/* R */}
      <path
        d="M8 8 H48 V20 H56 V36 H48 V42 H56 V64 H42 V44 H22 V64 H8 Z M22 20 V32 H42 V20 Z"
        style={fillC1}
      />
      {/* A */}
      <path
        d="M72 16 H80 V8 H108 V16 H116 V64 H102 V44 H86 V64 H72 Z M86 20 V32 H102 V20 Z"
        style={fillC2}
      />
      {/* S */}
      <path
        d="M132 16 H140 V8 H176 V20 H146 V30 H172 V38 H180 V56 H172 V64 H132 V52 H164 V42 H138 V34 H132 Z"
        style={fillC1}
      />
      {/* D */}
      <path
        d="M196 8 H236 V16 H244 V56 H236 V64 H196 Z M210 20 V52 H230 V20 Z"
        style={fillC2}
      />
    </svg>
  );
}

export default RasdLogoSvg;
