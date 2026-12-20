// Full-screen Matrix boot overlay: RASD token rain on a <canvas> + a 1200ms progress
// card. Skippable at any time (Esc/Enter handled globally in App); Reduce Motion skips
// it automatically before it ever mounts.

import { useEffect, useRef } from 'react';
import { pick } from '../../lib/i18n';
import { useAppStore } from '../../stores/app';
import { Icon } from '../../components/Icon';

export const MATRIX_BOOT_MS = 1200;
const TOKENS_AR = ['R', 'A', 'S', 'D', 'RASD', 'راصد', '0', '1', '>', '_'] as const;
const TOKENS_EN = ['R', 'A', 'S', 'D', 'RASD', '0', '1', '>', '_'] as const;

interface Column {
  y: number;
  speed: number;
  tokenIndex: number;
}

interface MatrixBootOverlayProps {
  /** Called exactly once when the 1200ms boot completes. */
  onFinish: () => void;
}

function readCssColor(varName: string, fallback: string): string {
  try {
    const raw = getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
    if (!raw) return fallback;
    // Raw hex (--rasd-c1/c2) is used directly; RGB triplets are wrapped.
    if (raw.startsWith('#')) return raw;
    const parts = raw.split(/\s+/).filter(Boolean);
    if (parts.length === 3) return `rgb(${parts[0]}, ${parts[1]}, ${parts[2]})`;
    return raw;
  } catch {
    return fallback;
  }
}

export function MatrixBootOverlay({ onFinish }: MatrixBootOverlayProps) {
  const lang = useAppStore((s) => s.lang);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const barRef = useRef<HTMLDivElement | null>(null);
  const subRef = useRef<HTMLParagraphElement | null>(null);
  const finishedRef = useRef(false);
  const onFinishRef = useRef(onFinish);
  onFinishRef.current = onFinish;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) {
      onFinishRef.current();
      return;
    }

    const c1 = readCssColor('--rasd-c1', '#06B6D4');
    const c2 = readCssColor('--rasd-c2', '#10B981');
    const bright = readCssColor('--color-on-surface', '#EEF1F8');
    const surfaceRaw = getComputedStyle(document.documentElement).getPropertyValue('--color-surface').trim() || '11 15 20';
    const surfaceParts = surfaceRaw.split(/\s+/).filter(Boolean);
    const surface = surfaceParts.length === 3 ? `rgb(${surfaceParts[0]}, ${surfaceParts[1]}, ${surfaceParts[2]})` : '#0B0F14';
    const trail = `rgba(${surfaceParts[0] ?? 11}, ${surfaceParts[1] ?? 15}, ${surfaceParts[2] ?? 20}, 0.18)`;

    const tokens = lang === 'ar' ? TOKENS_AR : TOKENS_EN;
    const fontSize = 18;
    const loadingText = pick(
      lang,
      'تحميل المشاريع وخريطة LOG // جاهز',
      'LOADING PROJECTS & LOG MAP // READY',
    );

    let columns: Column[] = [];
    let raf = 0;
    let startTime = performance.now();
    let reached60 = false;

    const resize = () => {
      canvas.width = window.innerWidth;
      canvas.height = window.innerHeight;
      const colCount = Math.ceil(canvas.width / (fontSize * 1.15));
      columns = [];
      for (let i = 0; i < colCount; i += 1) {
        columns.push({
          y: Math.random() * -40,
          speed: 1.4 + Math.random() * 2.2,
          tokenIndex: Math.floor(Math.random() * tokens.length),
        });
      }
      ctx.fillStyle = surface;
      ctx.fillRect(0, 0, canvas.width, canvas.height);
    };

    const finish = () => {
      if (finishedRef.current) return;
      finishedRef.current = true;
      cancelAnimationFrame(raf);
      window.removeEventListener('resize', resize);
      onFinishRef.current();
    };

    resize();

    const drawFrame = (now: number) => {
      const elapsed = now - startTime;
      const pct = Math.min(100, Math.round((elapsed / MATRIX_BOOT_MS) * 100));
      if (barRef.current) barRef.current.style.width = `${pct}%`;
      if (!reached60 && pct > 60) {
        reached60 = true;
        if (subRef.current) subRef.current.textContent = loadingText;
      }

      ctx.fillStyle = trail;
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.font = `700 ${fontSize}px "JetBrains Mono", monospace`;
      ctx.textBaseline = 'alphabetic';

      for (let i = 0; i < columns.length; i += 1) {
        const col = columns[i];
        const x = i * (fontSize * 1.15);
        const char = tokens[col.tokenIndex % tokens.length];
        const yPos = col.y * fontSize;

        ctx.fillStyle = bright;
        ctx.fillText(char, x, yPos);

        ctx.fillStyle = i % 3 === 0 ? c1 : c2;
        ctx.fillText(tokens[(col.tokenIndex + 1) % tokens.length], x, yPos - fontSize);

        col.y += col.speed;
        col.tokenIndex += 1;
        if (yPos > canvas.height && Math.random() > 0.92) {
          col.y = 0;
        }
      }

      if (elapsed >= MATRIX_BOOT_MS) {
        if (barRef.current) barRef.current.style.width = '100%';
        finish();
        return;
      }
      raf = requestAnimationFrame(drawFrame);
    };

    raf = requestAnimationFrame(drawFrame);
    window.addEventListener('resize', resize);

    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener('resize', resize);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div id="matrix-overlay" className="fixed inset-0 z-[90] bg-surface flex items-center justify-center" role="status" aria-live="polite">
      <canvas ref={canvasRef} id="matrix-canvas" className="absolute inset-0 w-full h-full block" />
      <div className="relative z-10 max-w-md w-full mx-gutter-lg p-gutter-xl rounded-md bg-surface-container/95 border border-primary flex flex-col items-center gap-gutter-md text-center">
        <Icon name="terminal" className="text-primary text-display-md" />
        <h2 id="matrix-status-title" className="font-headline text-headline-lg text-on-surface">
          {pick(lang, 'جارٍ تهيئة راصد...', 'INITIALIZING RASD...')}
        </h2>
        <p ref={subRef} id="matrix-status-sub" className="font-mono text-mono-md text-primary" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
          {pick(lang, 'جارٍ تحميل الوحدات الأساسية...', 'LOADING CORE MODULES...')}
        </p>
        <div className="w-full h-2 rounded-full bg-surface-container-highest overflow-hidden border border-outline">
          <div ref={barRef} id="matrix-progress-bar" className="h-full bg-primary transition-all duration-surface-enter" style={{ width: '0%' }} />
        </div>
        <span className="font-mono text-mono-sm text-on-surface-variant">
          {pick(lang, 'Esc / Enter — تخطي', 'Esc / Enter — skip')}
        </span>
      </div>
    </div>
  );
}
