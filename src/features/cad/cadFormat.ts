// CAD measurement math + human-readable formatting shared by the canvas
// overlay, markup log and inline readouts.

import type { CadPoint } from '../../lib/types';

export interface DistanceMeasure {
  length: number;
  dx: number;
  dy: number;
  /** degrees, world counter-clockwise from +X */
  angleDeg: number;
}

export function measureDistance(a: CadPoint, b: CadPoint): DistanceMeasure {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  return {
    length: Math.hypot(dx, dy),
    dx,
    dy,
    angleDeg: (Math.atan2(dy, dx) * 180) / Math.PI,
  };
}

/** Absolute shoelace area for any polygon with at least 3 vertices. */
export function measurePolygonArea(points: CadPoint[]): number {
  if (points.length < 3) return 0;
  let sum = 0;
  for (let i = 0; i < points.length; i += 1) {
    const a = points[i];
    const b = points[(i + 1) % points.length];
    sum += a[0] * b[1] - b[0] * a[1];
  }
  return Math.abs(sum) * 0.5;
}

/** Total perimeter (or open polyline length when closed=false) in drawing units. */
export function measurePolygonPerimeter(points: CadPoint[], closed = true): number {
  if (points.length < 2) return 0;
  let total = 0;
  const limit = closed ? points.length : points.length - 1;
  for (let i = 0; i < limit; i += 1) {
    const a = points[i];
    const b = points[(i + 1) % points.length];
    total += Math.hypot(b[0] - a[0], b[1] - a[1]);
  }
  return total;
}

export function polygonCentroid(points: CadPoint[]): CadPoint {
  if (points.length === 0) return [0, 0];
  if (points.length < 3) {
    let sx = 0;
    let sy = 0;
    for (const p of points) {
      sx += p[0];
      sy += p[1];
    }
    return [sx / points.length, sy / points.length];
  }
  let area2 = 0;
  let cx = 0;
  let cy = 0;
  for (let i = 0; i < points.length; i += 1) {
    const a = points[i];
    const b = points[(i + 1) % points.length];
    const cross = a[0] * b[1] - b[0] * a[1];
    area2 += cross;
    cx += (a[0] + b[0]) * cross;
    cy += (a[1] + b[1]) * cross;
  }
  if (Math.abs(area2) < 1e-12) {
    let sx = 0;
    let sy = 0;
    for (const p of points) {
      sx += p[0];
      sy += p[1];
    }
    return [sx / points.length, sy / points.length];
  }
  return [cx / (3 * area2), cy / (3 * area2)];
}

function trimNumber(value: number, digits: number): string {
  if (!Number.isFinite(value)) return '0';
  const fixed = value.toFixed(digits);
  if (!fixed.includes('.')) return fixed;
  return fixed.replace(/\.?0+$/, '');
}

function formatValue(value: number, digits: number): string {
  if (!Number.isFinite(value)) return '0';
  const abs = Math.abs(value);
  if (abs !== 0 && (abs >= 1e9 || abs < 1e-4)) return value.toExponential(2);
  return trimNumber(value, digits);
}

function unitScaleOrOne(unitScale: number): number {
  return Number.isFinite(unitScale) && unitScale > 0 ? unitScale : 1;
}

/**
 * Formats a length from drawing units. When the drawing declares a real unit
 * label (e.g. `mm`), the value is converted to meters via `unitScale` and shown
 * adaptively (`µm`/`mm`/`m`/`km`). Unitless drawings show `u`.
 */
export function formatLength(rawUnits: number, unitLabel: string, unitScale: number): string {
  const value = Number.isFinite(rawUnits) ? rawUnits : 0;
  if (!unitLabel.trim()) {
    return `${formatValue(value, 2)} u`;
  }
  const meters = value * unitScaleOrOne(unitScale);
  const abs = Math.abs(meters);
  if (abs === 0) return '0 m';
  if (abs < 0.001) return `${formatValue(meters * 1e6, 2)} µm`;
  if (abs < 1) return `${formatValue(meters * 1000, 2)} mm`;
  if (abs < 1000) return `${formatValue(meters, 3)} m`;
  return `${formatValue(meters / 1000, 3)} km`;
}

/** Formats an area from squared drawing units, adaptive between mm² and m². */
export function formatArea(rawUnits2: number, unitLabel: string, unitScale: number): string {
  const value = Number.isFinite(rawUnits2) ? rawUnits2 : 0;
  if (!unitLabel.trim()) {
    return `${formatValue(value, 2)} u²`;
  }
  const scale = unitScaleOrOne(unitScale);
  const squareMeters = value * scale * scale;
  const abs = Math.abs(squareMeters);
  if (abs === 0) return '0 m²';
  if (abs < 0.01) return `${formatValue(squareMeters * 1e6, 1)} mm²`;
  if (abs < 10000) return `${formatValue(squareMeters, 2)} m²`;
  return `${formatValue(squareMeters / 10000, 2)} ha`;
}

export function formatCoordinate(value: number): string {
  return formatValue(value, 2);
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 B';
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let value = bytes / 1024;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return `${trimNumber(value, value >= 100 ? 0 : value >= 10 ? 1 : 2)} ${units[index]}`;
}

export function errorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message;
  if (typeof error === 'string' && error.trim()) return error;
  if (error && typeof error === 'object' && 'message' in error) {
    const msg = (error as { message?: unknown }).message;
    if (typeof msg === 'string' && msg.trim()) return msg;
  }
  try {
    const raw = JSON.stringify(error);
    if (raw && raw !== '{}') return raw;
  } catch {
    // fall through to generic text
  }
  return 'Unknown error';
}

export function fileNameOf(path: string): string {
  const parts = path.replace(/[\\/]+$/, '').split(/[\\/]/);
  return parts[parts.length - 1] || path;
}

export function baseNameNoExt(name: string): string {
  const idx = name.lastIndexOf('.');
  return idx > 0 ? name.slice(0, idx) : name;
}

export function orientationLabel(angleDeg: number): string {
  // Nearest 45° compass label for quick distance readouts.
  const labels = ['E', 'NE', 'N', 'NW', 'W', 'SW', 'S', 'SE'];
  const normalized = ((angleDeg % 360) + 360) % 360;
  return labels[Math.round(normalized / 45) % 8];
}

export function formatClockTime(iso: string, lang: 'ar' | 'en'): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat(lang === 'ar' ? 'ar-EG' : 'en-GB', {
      hour: '2-digit',
      minute: '2-digit',
    }).format(date);
  } catch {
    return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
  }
}
