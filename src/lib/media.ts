// URL builders for the `rasd-media://` custom protocol (HTTP Range streaming for
// videos, cached ffmpeg posters and extracted archive temp files). Mirrors the
// `rasd-thumb://` base logic: Windows WebView2 needs `http://<scheme>.localhost`.
// Outside Tauri (plain browser preview) these return `null`.

import { isTauri } from './bridge';

/** Base URL for the media protocol, or `null` outside Tauri. */
export function mediaBase(): string | null {
  if (!isTauri()) return null;
  const ua = typeof navigator !== 'undefined' ? navigator.userAgent : '';
  if (/windows/i.test(ua)) return 'http://rasd-media.localhost';
  return 'rasd-media://localhost';
}

/** Builds a `rasd-media` URL for a route such as `/video/...` or `/poster/...`. */
export function mediaUrl(route: string | null | undefined): string | null {
  if (!route) return null;
  const base = mediaBase();
  if (!base) return null;
  const clean = route.startsWith('/') ? route : `/${route}`;
  return `${base}${clean}`;
}

/** Route for streaming a video/audio file by absolute path (`/video/<encoded>`). */
export function videoRoute(absPath: string): string {
  return `/video/${encodeURIComponent(absPath)}`;
}

/** Route for a cached ffmpeg poster file name (`/poster/<file>`). */
export function posterRoute(fileName: string): string {
  return `/poster/${encodeURIComponent(fileName)}`;
}

/** Resolved stream URL for a video/audio file, or `null` outside Tauri. */
export function videoStreamUrl(absPath: string): string | null {
  return mediaUrl(videoRoute(absPath));
}

/** Resolved poster URL for a cached poster file, or `null` outside Tauri. */
export function posterUrl(fileName: string): string | null {
  return mediaUrl(posterRoute(fileName));
}

/** Joins an extraction destination folder with an archive-relative (`/`) path. */
export function joinExtracted(destDir: string, rel: string): string {
  const base = destDir.replace(/[\\/]+$/, '');
  const segs = rel
    .replace(/\\/g, '/')
    .replace(/^\/+|\/+$/g, '')
    .split('/')
    .filter(Boolean);
  if (!segs.length) return base;
  const sep = base.includes('\\') ? '\\' : '/';
  return `${base}${sep}${segs.join(sep)}`;
}

/** Lower-cased extension without the leading dot. */
export function extOf(nameOrPath: string): string {
  const clean = nameOrPath.trim().toLowerCase();
  const base = clean.replace(/^.*[\\/]/, '');
  const idx = base.lastIndexOf('.');
  if (idx <= 0) return '';
  return base.slice(idx + 1);
}
