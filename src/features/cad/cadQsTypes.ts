// TypeScript DTOs for the CAD Block QS Engine, Select Similar, Auto-Legend
// matching, multi-format schedule export, and Layout/Model Raster Images.

import type { CadBBox4, CadPoint } from '../../lib/types';

export interface CadWorldBoundsInput {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

export interface CadPickBlockRequest {
  space?: string | null;
  x: number;
  y: number;
  tolerance: number;
  visibleLayers?: string[] | null;
}

export interface CadPickedBlockDto {
  id: number;
  blockName: string;
  layer: string;
  layerColor: string;
  insertPt: CadPoint;
  bbox: CadBBox4;
  scale: [number, number];
  rotationDeg: number;
  attribs: Array<[string, string]>;
  totalInSpace: number;
}

export interface CadSelectSimilarRequest {
  space?: string | null;
  blockName: string;
  layerFilter?: string | null;
  bounds?: CadWorldBoundsInput | null;
  visibleLayers?: string[] | null;
}

export interface CadBlockHighlightDto {
  id: number;
  insertPt: CadPoint;
  bbox: CadBBox4;
  layer: string;
}

export interface CadSelectSimilarResult {
  blockName: string;
  layerFilter: string | null;
  count: number;
  instances: CadBlockHighlightDto[];
}

export interface CadBlockScheduleRequest {
  space?: string | null;
  groupByLayer: boolean;
  bounds?: CadWorldBoundsInput | null;
  visibleLayers?: string[] | null;
}

export interface CadBlockScheduleRowDto {
  key: string;
  blockName: string;
  customName: string;
  layer: string;
  layerColor: string;
  qty: number;
  thumbnailDataUrl: string | null;
  legendMatched: boolean;
  sampleAttribs: Array<[string, string]>;
}

export interface CadBlockScheduleResult {
  space: string;
  totalBlocks: number;
  totalInstances: number;
  rows: CadBlockScheduleRowDto[];
}

export interface CadLegendMatchDto {
  blockName: string;
  description: string;
  modelQty: number;
  sourceSpace: string;
}

export interface CadLegendMatchResult {
  matchedCount: number;
  matches: CadLegendMatchDto[];
  unmatchedBlocks: string[];
}

export interface CadQsExportRow {
  blockName: string;
  customName: string;
  layer: string;
  qty: number;
  include: boolean;
  thumbnailDataUrl?: string | null;
}

export interface CadQsExportRequest {
  format: 'xlsx' | 'pdf' | 'png';
  title?: string;
  lang?: string;
  rows: CadQsExportRow[];
  outputPath?: string | null;
}

export interface CadSpaceImageDto {
  origin: CadPoint;
  uVec: CadPoint;
  vVec: CadPoint;
  clipPts: CadPoint[];
  dataUrl: string;
  pixelWidth: number;
  pixelHeight: number;
  bbox: CadBBox4;
  layer: string;
}
