// URL builders for the `rasd-thumb://` custom protocol (covers, project images,
// cached native bookmark icons and website favicons). In the plain browser preview
// (no Tauri runtime) these return `null` so callers fall back to gradients/SVGs.

import { isTauri } from './bridge';
import type { Bookmark, ProjectSummary } from './types';

/** Base URL for the custom protocol; Windows WebView2 needs the `http://<scheme>.localhost` form. */
export function thumbBase(): string | null {
  if (!isTauri()) return null;
  const ua = typeof navigator !== 'undefined' ? navigator.userAgent : '';
  if (/windows/i.test(ua)) return 'http://rasd-thumb.localhost';
  return 'rasd-thumb://localhost';
}

/** Builds a `rasd-thumb` URL for a `/cover|/icon|/favicon|/file` route. */
export function thumbUrl(route: string | null | undefined): string | null {
  if (!route) return null;
  const base = thumbBase();
  if (!base) return null;
  const clean = route.startsWith('/') ? route : `/${route}`;
  return `${base}${clean}`;
}

/** Cover route for a project summary: custom copy in `.project_covers` or fallback image. */
export function coverRoute(p: Pick<ProjectSummary, 'coverKind' | 'coverFile' | 'coverPath'>): string | null {
  if (p.coverKind === 'custom' && p.coverFile) {
    return `/cover/${encodeURIComponent(p.coverFile)}`;
  }
  if (p.coverKind === 'fallback' && p.coverPath) {
    return `/file/${encodeURIComponent(p.coverPath)}`;
  }
  return null;
}

/** Resolved image URL for a project cover, or `null` when no cover is available. */
export function projectCoverUrl(p: Pick<ProjectSummary, 'coverKind' | 'coverFile' | 'coverPath'>): string | null {
  return thumbUrl(coverRoute(p));
}

/** Resolved image URL for a project image given its absolute path. */
export function projectFileUrl(path: string): string | null {
  return thumbUrl(`/file/${encodeURIComponent(path)}`);
}

/** Resolved image URL for a bookmark's cached native icon / favicon. */
export function bookmarkIconUrl(b: Pick<Bookmark, 'iconRoute'>): string | null {
  return thumbUrl(b.iconRoute);
}

/** Deterministic gradient pair for cover-less project cards (theme-aware via CSS vars). */
export function coverGradient(seed: string): { from: string; to: string; hue: number } {
  let hash = 0;
  for (let i = 0; i < seed.length; i += 1) {
    hash = (hash * 31 + seed.charCodeAt(i)) >>> 0;
  }
  const hue = hash % 360;
  const hue2 = (hue + 48) % 360;
  return {
    hue,
    from: `hsl(${hue} 62% 34%)`,
    to: `hsl(${hue2} 70% 22%)`,
  };
}
