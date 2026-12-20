// Small pure formatting helpers shared across the Phase 2 UI.

export function formatInt(value: number | null | undefined): string {
  const n = typeof value === 'number' && Number.isFinite(value) ? value : 0;
  return new Intl.NumberFormat('en-US').format(n);
}

export function formatBytes(bytes: number | null | undefined): string {
  const n = typeof bytes === 'number' && Number.isFinite(bytes) ? Math.max(0, bytes) : 0;
  if (n < 1024) return `${n} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let value = n / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value >= 100 ? 0 : value >= 10 ? 1 : 2)} ${units[unit]}`;
}

/** Formats a Unix timestamp in seconds as `YYYY-MM-DD` (local time). */
export function formatUnixDate(secs: number | null | undefined): string {
  if (typeof secs !== 'number' || !Number.isFinite(secs) || secs <= 0) return '—';
  const d = new Date(secs * 1000);
  if (Number.isNaN(d.getTime())) return '—';
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

/** Returns the `YYYY-MM-DD` prefix of a backend timestamp string, or `—`. */
export function formatStampDate(stamp: string | null | undefined): string {
  if (!stamp) return '—';
  const trimmed = stamp.trim();
  if (!trimmed) return '—';
  return trimmed.length >= 10 ? trimmed.slice(0, 10) : trimmed;
}

export function formatStampDateTime(stamp: string | null | undefined): string {
  if (!stamp) return '—';
  const trimmed = stamp.trim();
  if (!trimmed) return '—';
  return trimmed.length >= 16 ? trimmed.slice(0, 16) : trimmed;
}

/** Strips Windows verbatim path prefix (`\\?\` / `\\?\UNC\`) for clean UI display. */
export function displayPath(raw: string | null | undefined): string {
  if (!raw) return '';
  if (raw.startsWith('\\\\?\\UNC\\')) {
    return `\\\\${raw.slice('\\\\?\\UNC\\'.length)}`;
  }
  if (raw.startsWith('\\\\?\\')) {
    return raw.slice('\\\\?\\'.length);
  }
  return raw;
}
