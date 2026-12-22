// Decoder for the flat little-endian `RASD` viewport frame produced by
// `rasd-core::cad::viewport_buffer` and returned from `cad_viewport_buffer`.
//
// Layout:
//   "RASD" | u32 version=2 | f64 origin_x | f64 origin_y
//   | u32 polyline_count | u32 shape_count | u32 point_count | u32 text_count
//   polylines: [u32 flags (bit0 closed, bit1 filled) | u32 0x00RRGGBB | u32 npts
//               | npts * (f32 x, f32 y)]
//   shapes:    [u32 color | f32 cx | f32 cy | f32 r | f32 start_rad | f32 sweep_rad]
//   points:    [u32 color | f32 x | f32 y]
//   texts:     [u32 color | f32 x | f32 y | f32 height | f32 rotation_rad
//               | u32 align (bits 0..8 hAlign, bits 8..16 vAlign)
//               | u32 byte_len | UTF-8 bytes]
//
// Coordinates are relative to the viewport center (`origin_x`, `origin_y`) and
// are shifted back to world coordinates while decoding.

export const CAD_FRAME_MAGIC = 'RASD';
export const CAD_FRAME_VERSION = 2;
export const CAD_FRAME_HEADER_BYTES = 40;

export type CadBufferInput = ArrayBuffer | Uint8Array | number[];

export interface CadPolylinePrim {
  /** bit 0 = closed, bit 1 = filled */
  flags: number;
  /** packed 0x00RRGGBB */
  color: number;
  /** flat [x0, y0, x1, y1, ...] in world coordinates */
  points: number[];
  closed: boolean;
  filled: boolean;
}

export interface CadShapePrim {
  color: number;
  cx: number;
  cy: number;
  r: number;
  /** radians, counter-clockwise start angle in world coordinates */
  start: number;
  /** radians, counter-clockwise sweep */
  sweep: number;
}

export interface CadPointPrim {
  color: number;
  x: number;
  y: number;
}

export interface CadTextPrim {
  color: number;
  x: number;
  y: number;
  /** world units (cap height) */
  height: number;
  /** radians, counter-clockwise in world coordinates */
  rotation: number;
  /** 0 = Left, 1 = Center, 2 = Right */
  hAlign: number;
  /** 0 = Baseline, 1 = Bottom, 2 = Middle, 3 = Top */
  vAlign: number;
  text: string;
}

export interface CadFrame {
  originX: number;
  originY: number;
  polylines: CadPolylinePrim[];
  shapes: CadShapePrim[];
  points: CadPointPrim[];
  texts: CadTextPrim[];
}

export function emptyCadFrame(originX = 0, originY = 0): CadFrame {
  return {
    originX,
    originY,
    polylines: [],
    shapes: [],
    points: [],
    texts: [],
  };
}

export function packedRgb(color: number): [number, number, number] {
  return [(color >> 16) & 0xff, (color >> 8) & 0xff, color & 0xff];
}

function toBytes(input: CadBufferInput): Uint8Array {
  if (input instanceof Uint8Array) return input;
  if (input instanceof ArrayBuffer) return new Uint8Array(input);
  if (Array.isArray(input)) return Uint8Array.from(input);
  throw new Error('Unsupported CAD viewport frame payload.');
}

/**
 * Decodes one `RASD` viewport frame. Throws a descriptive error when the
 * payload is truncated, uses another version, or carries inconsistent counts.
 */
export function decodeCadFrame(input: CadBufferInput): CadFrame {
  const bytes = toBytes(input);
  if (bytes.byteLength < CAD_FRAME_HEADER_BYTES) {
    throw new Error('CAD viewport frame is truncated (header).');
  }
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);

  // "RASD" little-endian bytes.
  if (
    bytes[0] !== 0x52 ||
    bytes[1] !== 0x41 ||
    bytes[2] !== 0x53 ||
    bytes[3] !== 0x44
  ) {
    throw new Error('CAD viewport frame has an invalid magic header.');
  }
  const version = view.getUint32(4, true);
  if (version !== CAD_FRAME_VERSION) {
    throw new Error(`Unsupported CAD viewport frame version: ${version}.`);
  }

  const originX = view.getFloat64(8, true);
  const originY = view.getFloat64(16, true);
  const polylineCount = view.getUint32(24, true);
  const shapeCount = view.getUint32(28, true);
  const pointCount = view.getUint32(32, true);
  const textCount = view.getUint32(36, true);

  // Each primitive has a fixed minimum byte size; reject forged counts before
  // allocating arrays so a corrupt frame cannot exhaust memory.
  let offset = CAD_FRAME_HEADER_BYTES;
  const ensure = (need: number, what: string): void => {
    if (!Number.isFinite(need) || need < 0 || offset + need > bytes.byteLength) {
      throw new Error(`CAD viewport frame is truncated (${what}).`);
    }
  };

  const polylines: CadPolylinePrim[] = [];
  if (polylineCount > Math.floor((bytes.byteLength - offset) / 12)) {
    throw new Error('CAD viewport frame has an invalid polyline count.');
  }
  for (let i = 0; i < polylineCount; i += 1) {
    ensure(12, 'polyline header');
    const flags = view.getUint32(offset, true);
    offset += 4;
    const color = view.getUint32(offset, true);
    offset += 4;
    const npts = view.getUint32(offset, true);
    offset += 4;
    if (npts < 2 || npts > Math.floor((bytes.byteLength - offset) / 8)) {
      throw new Error('CAD viewport frame has an invalid polyline point count.');
    }
    ensure(npts * 8, 'polyline points');
    const points = new Array<number>(npts * 2);
    for (let p = 0; p < npts; p += 1) {
      const x = view.getFloat32(offset, true) + originX;
      offset += 4;
      const y = view.getFloat32(offset, true) + originY;
      offset += 4;
      points[p * 2] = x;
      points[p * 2 + 1] = y;
    }
    polylines.push({
      flags,
      color,
      points,
      closed: (flags & 1) !== 0,
      filled: (flags & 2) !== 0,
    });
  }

  const shapes: CadShapePrim[] = [];
  if (shapeCount > Math.floor((bytes.byteLength - offset) / 24)) {
    throw new Error('CAD viewport frame has an invalid shape count.');
  }
  for (let i = 0; i < shapeCount; i += 1) {
    ensure(24, 'shape');
    const color = view.getUint32(offset, true);
    offset += 4;
    const cx = view.getFloat32(offset, true) + originX;
    offset += 4;
    const cy = view.getFloat32(offset, true) + originY;
    offset += 4;
    const r = view.getFloat32(offset, true);
    offset += 4;
    const start = view.getFloat32(offset, true);
    offset += 4;
    const sweep = view.getFloat32(offset, true);
    offset += 4;
    shapes.push({ color, cx, cy, r, start, sweep });
  }

  const points: CadPointPrim[] = [];
  if (pointCount > Math.floor((bytes.byteLength - offset) / 12)) {
    throw new Error('CAD viewport frame has an invalid point count.');
  }
  for (let i = 0; i < pointCount; i += 1) {
    ensure(12, 'point');
    const color = view.getUint32(offset, true);
    offset += 4;
    const x = view.getFloat32(offset, true) + originX;
    offset += 4;
    const y = view.getFloat32(offset, true) + originY;
    offset += 4;
    points.push({ color, x, y });
  }

  const texts: CadTextPrim[] = [];
  if (textCount > Math.floor((bytes.byteLength - offset) / 28)) {
    throw new Error('CAD viewport frame has an invalid text count.');
  }
  const decoder = new TextDecoder('utf-8', { fatal: false });
  for (let i = 0; i < textCount; i += 1) {
    ensure(28, 'text header');
    const color = view.getUint32(offset, true);
    offset += 4;
    const x = view.getFloat32(offset, true) + originX;
    offset += 4;
    const y = view.getFloat32(offset, true) + originY;
    offset += 4;
    const height = view.getFloat32(offset, true);
    offset += 4;
    const rotation = view.getFloat32(offset, true);
    offset += 4;
    const align = view.getUint32(offset, true);
    offset += 4;
    const hAlign = align & 0xff;
    const vAlign = (align >> 8) & 0xff;
    const byteLen = view.getUint32(offset, true);
    offset += 4;
    if (byteLen > bytes.byteLength - offset) {
      throw new Error('CAD viewport frame is truncated (text bytes).');
    }
    const text = decoder.decode(bytes.subarray(offset, offset + byteLen));
    offset += byteLen;
    texts.push({ color, x, y, height, rotation, hAlign, vAlign, text });
  }

  return { originX, originY, polylines, shapes, points, texts };
}
