// Shared TypeScript contracts mirroring the Rust DTOs (serde camelCase).

export type ThemeId =
  | 'rasd-cyber'
  | 'tokyo-night'
  | 'nordic-frost'
  | 'gruvbox-forge'
  | 'rose-pine'
  | 'matrix';

export type ThemeMode = 'dark' | 'light';
export type Lang = 'ar' | 'en';
export type WorkspaceId = '1' | '2' | '3' | '4' | '5';

export const WORKSPACE_IDS: readonly WorkspaceId[] = ['1', '2', '3', '4', '5'];

export const TOKEN_NAMES = [
  'surface',
  'surface-container-low',
  'surface-container',
  'surface-container-high',
  'surface-container-highest',
  'on-surface',
  'on-surface-variant',
  'outline',
  'outline-variant',
  'primary',
  'on-primary',
  'primary-container',
  'on-primary-container',
  'secondary',
  'on-secondary',
  'secondary-container',
  'on-secondary-container',
  'error',
  'on-error',
  'error-container',
  'on-error-container',
  'warning',
  'on-warning',
  'success',
  'on-success',
] as const;

export type TokenName = (typeof TOKEN_NAMES)[number];

/** RGB channel triplets (`"17 23 32"`) consumed by Tailwind CSS variables. */
export type ThemeTokens = Record<TokenName, string>;

export interface ThemePreset {
  id: ThemeId;
  name: string;
  nameAr: string;
  pair: string;
  pairAr: string;
  c1: string;
  c2: string;
  darkBg: string;
  darkCard: string;
  darkBorder: string;
  darkText: string;
  lightBg: string;
  lightCard: string;
  lightBorder: string;
  lightText: string;
}

export interface AppliedTheme {
  themeId: ThemeId;
  mode: ThemeMode;
  customAccent: string | null;
  tokens: ThemeTokens;
  /** Secondary accent hex used for the R & S paths of the RASD wordmark. */
  c1: string;
  /** Primary accent hex used for the A & D paths of the RASD wordmark. */
  c2: string;
  label: string;
}

// ---------------------------------------------------------------------------
// IPC DTOs (src-tauri/src/commands/*)
// ---------------------------------------------------------------------------

export type ConfigMap = Record<string, unknown>;

export interface AppInfo {
  name: string;
  version: string;
  appDataDir: string;
  logRoot: string;
  configFile: string;
  dbFile: string;
  os: string;
  arch: string;
  customLogPath: string | null;
  tauri: boolean;
}

export interface DbStatus {
  dbPath: string;
  tables: string[];
  tableCount: number;
  journalMode: string;
  synchronous: number;
  busyTimeout: number;
  hasFilesFts: boolean;
  hasTaskFts: boolean;
  passwordEnabled: boolean;
}

export interface SystemSnapshot {
  os: string;
  arch: string;
  cpuCores: number;
  totalMemoryBytes: number;
  availableMemoryBytes: number;
  memoryPercent: number;
  onBattery: boolean;
  batteryPercent: number | null;
  cpuPercent: number | null;
  batterySaver: boolean;
  idleSeconds: number | null;
  capturedAt: string;
}

export interface KeyboardIndicators {
  language: string;
  capsLock: boolean;
}

export interface PrinterInfo {
  name: string;
  isDefault: boolean;
  status: string;
}

export interface ShortcutSpec {
  id: string;
  ctrl?: boolean;
  alt?: boolean;
  shift?: boolean;
  win?: boolean;
  key: string;
}

export interface ShortcutStatus {
  shortcut: string;
  active: boolean;
  error: string | null;
}

export type ToastKind = 'info' | 'success' | 'warning' | 'error';

export interface ToastItem {
  id: number;
  kind: ToastKind;
  message: string;
}

// ---------------------------------------------------------------------------
// Phase 2 DTOs — projects, workspace tools, bookmarks, backups
// ---------------------------------------------------------------------------

export interface ProjectSummary {
  project: string;
  path: string;
  fileCount: number;
  subfolderCount: number;
  latestMtime: number | null;
  latestMtimeLabel: string | null;
  createdAt: number | null;
  topTags: string[];
  favorite: boolean;
  lastVisit: string | null;
  coverPath: string | null;
  coverKind: 'custom' | 'fallback' | 'none' | string;
  coverFile: string | null;
}

export interface ProjectListResult {
  projects: ProjectSummary[];
  totalFiles: number;
  favoriteCount: number;
  logRoot: string;
  coversDir: string;
}

export interface ProjectCoverResult {
  project: string;
  coverPath: string;
  coverFile: string;
  created: string;
}

export interface HibernateResult {
  project: string;
  fromPath: string;
  toPath: string;
  hiddenName: string;
}

export interface DeleteFailure {
  project: string;
  error: string;
}

export interface DeleteResult {
  deleted: string[];
  failed: DeleteFailure[];
}

export interface RebaseReport {
  rebasedProjects: number;
  updatedFiles: number;
  updatedTags: number;
  updatedFavorites: number;
  updatedLinks: number;
  updatedHistory: number;
  skippedMissingProjects: string[];
}

export interface ChangeLogPathResult {
  logRoot: string;
  custom: boolean;
  report: RebaseReport;
}

export interface DirEntryInfo {
  name: string;
  rel: string;
  isDir: boolean;
  size: number;
  mtime: number | null;
  ext: string;
}

export interface FavoriteRow {
  path: string;
  kind: string;
  created: string;
}

export interface OpenHistoryRow {
  path: string;
  openedAt: string;
}

export interface ChangeRow {
  path: string;
  kind: string;
  changedAt: string;
}

export interface ActivityRow {
  action: string;
  details: string;
  path: string | null;
  occurredAt: string;
}

export interface RelationTreeInfo {
  treeId: string;
  name: string;
  description: string;
  updatedAt: string;
  nodeCount: number;
  edgeCount: number;
}

export interface FolderTagRow {
  path: string;
  tag: string;
  created: string;
}

export interface TrashRow {
  originalPath: string;
  binPath: string;
  deletedAt: string;
}

export interface ExtensionStat {
  ext: string;
  count: number;
  size: number;
}

export interface ProjectWorkspaceData {
  summary: ProjectSummary;
  folders: DirEntryInfo[];
  favorites: FavoriteRow[];
  recentOpens: OpenHistoryRow[];
  changes: ChangeRow[];
  activity: ActivityRow[];
  relations: RelationTreeInfo[];
  specialties: string[];
  folderTags: FolderTagRow[];
  trash: TrashRow[];
  extensionStats: ExtensionStat[];
  tags: string[];
}

export interface WorkspaceTool {
  id: number;
  project: string;
  title: string;
  kind: 'folder' | 'url' | 'app' | 'file' | 'command' | string;
  path: string;
}

export type BookmarkKind = 'url' | 'app' | 'folder';

export interface Bookmark {
  id: string;
  title: string;
  kind: BookmarkKind | string;
  target: string;
  icon: string;
  color: string;
  scope: string;
  createdAt: string;
  iconRoute: string | null;
}

export interface BackupEntry {
  name: string;
  path: string;
  kind: 'full' | 'project' | string;
  created: string;
  size: number;
  project: string | null;
}

// ---------------------------------------------------------------------------
// Phase 2 UI state — tabs, preferences, modals
// ---------------------------------------------------------------------------

export type TabKind = 'home' | 'project' | 'search' | 'newtab' | 'tool' | 'bookmark' | 'google';
export type GoogleHubKind = 'calendar' | 'keep';

export interface TabItem {
  id: string;
  kind: TabKind;
  title: string;
  /** Material symbol fallback icon. */
  icon?: string;
  /** Project name for `project` tabs. */
  project?: string;
  /** Optional initial subfolder relative path for `project` tabs opened on a folder. */
  initialRel?: string;
  /** URL / path / tool id for `tool` & `bookmark` tabs. */
  target?: string;
  toolKind?: string;
  bookmarkId?: string;
  /** Google Workspace Hub child webview for `google` tabs. */
  hubKind?: GoogleHubKind;
  /** Section inside a project tab (files, favorites, history, ...). */
  section?: string;
  pinned?: boolean;
  createdAt?: number;
}

export interface WorkspaceTabsData {
  tabs: Record<WorkspaceId, TabItem[]>;
  activeTabs: Record<WorkspaceId, string>;
}

export interface ClosedTabEntry {
  tab: TabItem;
  ws: WorkspaceId;
}

export type ExplorerStyle = 'miller' | 'classic';
export type MillerPreviewMode = 'floating' | 'docked';

export interface UiPrefs {
  explorerStyle: ExplorerStyle;
  millerColumnWidth: number;
  millerMaxColumns: number;
  millerPreviewMode: MillerPreviewMode;
  millerHoverPeek: boolean;
  reduceMotion: boolean;
  showBookmarksBar: boolean;
  openProjectInNewTab: boolean;
}

export interface PaletteSections {
  projects: boolean;
  apps: boolean;
  google: boolean;
  tabs: boolean;
  system: boolean;
  themes: boolean;
  workspace: boolean;
}

export type ModalId =
  | 'newProject'
  | 'worldMap'
  | 'logPath'
  | 'backup'
  | 'about'
  | 'security'
  | 'bookmarkEdit'
  | 'logMap'
  | 'relations'
  | 'quickPrint'
  | 'sync';

export type HomeFilter = 'all' | 'favorites' | 'recent' | 'new' | 'alpha';

// ---------------------------------------------------------------------------
// Phase 3 DTOs — Strata explorer, differential indexer, file operations
// ---------------------------------------------------------------------------

export interface ExplorerItem {
  id: string;
  path: string;
  rel: string;
  name: string;
  /** `file` | `folder` | `activity` | `recycle_item` */
  kind: string;
  isDir: boolean;
  ext: string;
  size: number;
  mtime: number | null;
  lastOpen: string | null;
  tags: string[];
  specialties: string[];
  favorite: boolean;
  indexed: boolean;
  childrenCount: number;
  isLinked: boolean;
  folderPath: string;
  activityId: number | null;
  action: string | null;
  details: string | null;
  occurredAt: string | null;
  originalPath: string | null;
  deletedAt: string | null;
  addedAt: string | null;
}

export interface RelatedCounts {
  incoming: number;
  outgoing: number;
  total: number;
}

export interface RelatedFile {
  path: string;
  name: string;
  rel: string;
  relationType: string;
  treeId: string;
  treeName: string;
  /** `incoming` | `outgoing` */
  direction: string;
  exists: boolean;
}

export interface RelatedTreeRef {
  treeId: string;
  treeName: string;
}

export interface ExplorerActivityRow {
  id: number;
  action: string;
  details: string;
  path: string;
  occurredAt: string;
}

export interface PreviewDetails {
  item: ExplorerItem;
  relatedCounts: RelatedCounts;
  relatedFiles: RelatedFile[];
  linkedTrees: RelatedTreeRef[];
  activityHistory: ExplorerActivityRow[];
  openCount: number;
  lastOpened: string | null;
  isCad: boolean;
  printable: boolean;
  exists: boolean;
  insideProject: boolean;
  canPreviewImage: boolean;
  canPreviewPdf: boolean;
  canPreviewText: boolean;
  canPreviewExcel: boolean;
  canPreviewWord: boolean;
  canPreviewVideo: boolean;
  videoStreamable: boolean;
  canPreviewArchive: boolean;
  folderChildren: number;
}

export interface ProjectMapNode {
  rel: string;
  name: string;
  depth: number;
  fileCount: number;
  folderCount: number;
  totalSize: number;
  directFiles: number;
  tags: string[];
  specialties: string[];
  linkedCount: number;
}

export interface ProjectMap {
  project: string;
  root: string;
  totalFiles: number;
  totalFolders: number;
  totalSize: number;
  nodes: ProjectMapNode[];
  tags: TagStat[];
  specialties: TagStat[];
}

export interface ExplorerOverview {
  project: string;
  root: string;
  indexedFiles: number;
  totalSize: number;
  folderCount: number;
  tags: TagStat[];
  specialties: TagStat[];
  folders: FolderEntry[];
  scanDone: boolean;
  relationTreeCount: number;
  viewState: ProjectViewState;
}

export interface TagStat {
  tag: string;
  count: number;
}

export interface FolderEntry {
  rel: string;
  name: string;
}

export interface FolderSpecialty {
  rel: string;
  name: string;
  tags: string[];
}

export interface FolderSpecialtiesMatrix {
  project: string;
  specialties: TagStat[];
  folders: FolderSpecialty[];
}

export interface ScanReport {
  project: string;
  root: string;
  scanned: number;
  added: number;
  modified: number;
  removed: number;
  errors: number;
  firstScan: boolean;
  durationMs: number;
}

export interface ScanProgress {
  project: string;
  root: string;
  scanned: number;
}

export interface WatchBatch {
  project: string;
  root: string;
  paths: string[];
  overflow: boolean;
  at: string;
}

export interface FilesChangedPayload {
  project: string;
  /** `scan` | `watch` */
  kind: string;
  report: ScanReport | null;
  paths: string[];
  at: string;
  error: string | null;
}

export interface ScanProgressPayload {
  project: string;
  root: string;
  scanned: number;
}

export interface FileOpOutcome {
  completed: number;
  failed: string[];
  paths: string[];
}

export interface RenameOutcome {
  oldPath: string;
  newPath: string;
  oldRel: string;
  newRel: string;
  oldName: string;
  newName: string;
  updatedRows: number;
}

export interface FavoriteOutcome {
  favorited: boolean;
  count: number;
}

export interface ProjectViewState {
  project: string;
  currentRel: string;
  mode: string;
  folderFilter: string;
  projectFilter: string;
  discipline: string;
  tagFilter: string;
  sortCol: string;
  sortDesc: boolean;
  columnWidths: string;
}

export interface ProjectViewStateInput {
  project: string;
  currentRel?: string | null;
  mode?: string | null;
  folderFilter?: string | null;
  projectFilter?: string | null;
  discipline?: string | null;
  tagFilter?: string | null;
  sortCol?: string | null;
  sortDesc?: boolean | null;
  columnWidths?: string | null;
}

// ---------------------------------------------------------------------------
// Phase 4 DTOs — instant search, Excel Fast View, previews, video, archives
// ---------------------------------------------------------------------------

export type SearchMode = 'all' | 'name' | 'path' | 'ext' | 'tag';

export interface SearchResult {
  path: string;
  rel: string;
  name: string;
  ext: string;
  size: number;
  /** Unix epoch seconds, or null when unknown. */
  mtime: number | null;
  favorite: boolean;
  isLinked: boolean;
  tags: string[];
}

export interface SearchResponse {
  query: string;
  mode: string;
  fileType: string;
  results: SearchResult[];
  total: number;
  truncated: boolean;
  elapsedMs: number;
  tokens: string[];
}

export interface ProjectSearchState {
  project: string;
  query: string;
  mode: string;
  fileType: string;
}

export interface SavedSearch {
  query: string;
  mode: string;
  created: string;
}

export interface SearchHistoryItem {
  query: string;
  mode: string;
  searchedAt: string;
}

// --- Excel Fast View -------------------------------------------------------

export interface ExcelSheetInfo {
  name: string;
  nonEmpty: boolean;
  rowCount: number;
  colCount: number;
}

export interface ExcelMerge {
  r1: number;
  c1: number;
  r2: number;
  c2: number;
}

export interface ExcelCell {
  /** Absolute 0-based row index. */
  r: number;
  /** Absolute 0-based column index. */
  c: number;
  /** `text` | `number` | `date` | `bool` | `error` */
  kind: string;
  /** Formatted display value. */
  value: string;
  /** Raw value for the formula bar / clipboard. */
  raw: string;
  /** `left` | `right` | `center` */
  align: string;
  numeric: number | null;
}

export interface ExcelRow {
  r: number;
  cells: ExcelCell[];
}

export interface ExcelPage {
  fileName: string;
  format: string;
  encoding: string | null;
  sheets: ExcelSheetInfo[];
  sheet: string;
  startRow: number;
  totalRows: number;
  totalCols: number;
  rows: ExcelRow[];
  merges: ExcelMerge[];
  colWidths: number[];
  frozenRows: number;
  frozenCols: number;
  hasMore: boolean;
}

// --- Word Fast Text --------------------------------------------------------

export interface DocBlock {
  /** `paragraph` | `heading` | `table` */
  kind: string;
  text: string;
  style: string | null;
  rows: string[][];
}

export interface WordText {
  blocks: DocBlock[];
  paragraphCount: number;
  tableCount: number;
  truncated: boolean;
  format: string;
}

// --- PDF / Images / Text / Office -----------------------------------------

export interface PdfPageRender {
  page: number;
  pageCount: number;
  width: number;
  height: number;
  dataUrl: string;
  maxSide: number;
  engine: string;
}

export interface ImagePreview {
  width: number;
  height: number;
  originalWidth: number;
  originalHeight: number;
  dataUrl: string;
  fileName: string;
  format: string;
  bytes: number;
}

export interface TextPreview {
  content: string;
  truncated: boolean;
  size: number;
  encoding: string;
  lines: number;
  fileName: string;
}

export interface OfficePdfResult {
  pdfPath: string;
  cacheKey: string;
  reused: boolean;
  bytes: number;
}

// --- Video -----------------------------------------------------------------

export interface VideoInfo {
  path: string;
  fileName: string;
  ext: string;
  size: number;
  mime: string;
  streamable: boolean;
}

// --- Archive Browser -------------------------------------------------------

export interface ArchiveEntry {
  index: number;
  path: string;
  name: string;
  parent: string;
  isDir: boolean;
  size: number;
  compressedSize: number;
  encrypted: boolean;
  modified: string | null;
}

export interface ArchiveListing {
  path: string;
  fileName: string;
  /** `zip` | `tar` | `tar.gz` | `gz` | `bz2` | `xz` | `7z` | `rar` | ... */
  format: string;
  entries: ArchiveEntry[];
  encrypted: boolean;
  totalUncompressed: number;
  usingCli: boolean;
  tool: string | null;
}

export interface ArchiveExtractResult {
  extracted: number;
  skipped: number;
  destDir: string;
  files: string[];
}

// --- Phase 5: High-Precision CAD Viewer -----------------------------------

export type CadBBox4 = [number, number, number, number];
export type CadPoint = [number, number];

export interface CadLayerDto {
  name: string;
  color: [number, number, number];
  hex: string;
  visible: boolean;
  frozen: boolean;
  off: boolean;
  locked: boolean;
  entityCount: number;
}

export interface CadViewportDto {
  id: number;
  layer: string;
  paperBbox: CadBBox4;
  modelBbox: CadBBox4;
  frozenLayers: string[];
  status: number;
}

export interface CadSpaceDto {
  name: string;
  paper: boolean;
  extents: CadBBox4 | null;
  viewports: CadViewportDto[];
  entityCount: number;
  viewportCount?: number;
}

export interface CadDocumentDto {
  path: string;
  sha1: string;
  name: string;
  ext: string;
  fromCache: boolean;
  converterUsed: string | null;
  layers: CadLayerDto[];
  spaces: CadSpaceDto[];
  defaultSpace: string;
  extents: CadBBox4 | null;
  blockInstanceCount: number;
  blockDefsUsed: number;
  entityCount: number;
  lodCount: number;
  unitScale: number;
  unitLabel: string;
}

export interface CadConverterMissingDto {
  path: string;
  name: string;
  sizeBytes: number;
  thumbnailDataUrl: string | null;
  configuredPath: string | null;
  detectedPath: string | null;
}

export type CadLoadState =
  | { status: 'ready'; document: CadDocumentDto }
  | { status: 'converterMissing'; missing: CadConverterMissingDto };

export interface WorldBounds {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

export interface CadViewportRequest {
  space: string | null;
  bounds: WorldBounds;
  visibleLayers: string[] | null;
  monochrome: boolean;
  showText: boolean;
  lod: boolean;
  unitsPerPx: number;
}

export interface CadSnapRequest {
  space: string | null;
  x: number;
  y: number;
  radius: number;
  visibleLayers: string[] | null;
}

export interface CadSnapResult {
  x: number;
  y: number;
  /** `endpoint` | `midpoint` | `center` */
  kind: string;
  layer: string;
}

export interface CadMarkup {
  id: string;
  /** `distance` | `area` | `polygon` | `cloud` | `note` */
  kind: string;
  space: string;
  points: CadPoint[];
  /** Recomputed length / area in drawing units (server-authoritative). */
  value: number | null;
  label: string;
  layer: string | null;
  createdAt: string;
}

export interface CadExportOptions {
  space: string | null;
  visibleLayers: string[] | null;
  /** `dark` | `light` | `blueprint` */
  background: string;
  monochrome: boolean;
  showText: boolean;
  extents: WorldBounds | null;
}

export interface CadExportResult {
  path: string;
  bytes: number;
  width: number;
  height: number;
  engine: string;
}

export interface CadFastPreview {
  path: string;
  name: string;
  sizeBytes: number;
  dataUrl: string | null;
  /** `vector` | `vector-cache` | `embedded` | `shell` | `none` */
  source: string;
  vector: boolean;
  elapsedMs: number;
}

export interface CadConverterCandidate {
  name: string;
  path: string;
  kind: string;
  exists: boolean;
  /** `configured` | `detected` */
  source: string;
}

export interface CadConverterStatus {
  configuredPath: string | null;
  detectedPath: string | null;
  effectivePath: string | null;
  converterKind: string | null;
  hasConverter: boolean;
  candidates: CadConverterCandidate[];
}

export interface CadPrewarmStatus {
  enabled: boolean;
  running: boolean;
  /** Selected effective mode: `eco` | `balanced` | `performance`. */
  mode: string;
  /** User setting: `auto` | `eco` | `balanced` | `performance`. */
  modeOverride: string;
  prewarmAllowed: boolean;
  pauseReasons: string[];
  viewerOpen: boolean;
  intervalMs: number;
  batchSize: number;
  maxConcurrent: number;
  lowImpact: boolean;
  candidateCount: number;
  warmedCount: number;
  failedCount: number;
  currentFile: string | null;
  lastWarmed: string | null;
  lastError: string | null;
  lastCheckedAt: string;
}

export interface CadWindowContext {
  label: string;
  path: string;
  sha1: string | null;
}

export interface CadOpenViewerResult {
  label: string;
  path: string;
  focused: boolean;
}

export type CadResourceMode = 'auto' | 'eco' | 'balanced' | 'performance';

// ===========================================================================
// Phase 6 — Spatial Log Map, Related Files Tree, Quick Print, Selective Sync
// ===========================================================================

// --- Spatial Log Map -------------------------------------------------------

export interface MapCounts {
  districts: number;
  sectors: number;
  blocks: number;
  subBlocks: number;
  files: number;
}

export interface MapDistrict {
  id: string;
  name: string;
  project: string;
  x: number;
  y: number;
  w: number;
  h: number;
  color: string;
  sectorCount: number;
  blockCount: number;
  subBlockCount: number;
  fileCount: number;
}

export interface MapSector {
  id: string;
  districtId: string;
  project: string;
  name: string;
  x: number;
  y: number;
  w: number;
  h: number;
  color: string;
  fileCount: number;
}

export interface MapBlock {
  id: string;
  districtId: string;
  sectorId: string;
  project: string;
  name: string;
  x: number;
  y: number;
  w: number;
  h: number;
  fileCount: number;
}

export interface MapSubBlock {
  id: string;
  districtId: string;
  sectorId: string;
  blockId: string;
  project: string;
  name: string;
  x: number;
  y: number;
  w: number;
  h: number;
  fileCount: number;
}

export interface MapBuilding {
  id: string;
  name: string;
  ext: string;
  /** `CAD` | `Excel` | `PDF` | `Word` | `Image` | `Other` */
  kind: string;
  color: string;
  fill: string;
  project: string;
  districtId: string;
  districtName: string;
  sectorId: string;
  sectorName: string;
  blockId: string;
  blockName: string;
  subBlockId: string;
  subBlockName: string;
  /** Absolute path on disk (empty/relative when unavailable). */
  path: string;
  relPath: string;
  size: number;
  modified: string;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface MapLayout {
  version: number;
  scope: string;
  project: string | null;
  worldW: number;
  worldH: number;
  districts: MapDistrict[];
  sectors: MapSector[];
  blocks: MapBlock[];
  subBlocks: MapSubBlock[];
  buildings: MapBuilding[];
  counts: MapCounts;
  generatedAt: string;
}

export interface LogMapChangedPayload {
  scope: string;
  project: string | null;
  paths: string[];
  at: string;
}

export type MapScope = 'global' | 'project';

// --- Related Files Dependency Tree ----------------------------------------

export interface RelationTypeMeta {
  key: string;
  label: string;
  color: string;
}

export interface RelationNodeDto {
  nodeId: string;
  treeId: string;
  filePath: string;
  relPath: string;
  absPath: string;
  name: string;
  ext: string;
  kind: string;
  label: string;
  note: string;
  x: number | null;
  y: number | null;
  level: number;
  missing: boolean;
  size: number | null;
  modified: string | null;
  inCount: number;
  outCount: number;
}

export interface RelationEdgeDto {
  edgeId: string;
  treeId: string;
  sourceId: string;
  targetId: string;
  relationType: string;
  note: string;
  color: string | null;
  typeKey: string;
  typeColor: string;
}

export interface RelationTreeDto {
  treeId: string;
  project: string;
  name: string;
  description: string;
  rootNodeId: string | null;
  layoutMode: string;
  createdAt: string;
  updatedAt: string;
  nodes: RelationNodeDto[];
  edges: RelationEdgeDto[];
  missingCount: number;
  isMerged: boolean;
}

export interface RecoveryReport {
  restoredTrees: number;
  restoredLinks: number;
  source: string;
}

export interface RelationsViewDto {
  project: string;
  trees: RelationTreeDto[];
  merged: RelationTreeDto;
  relationTypes: RelationTypeMeta[];
  recovered: RecoveryReport;
}

export interface ProjectFileEntry {
  rel: string;
  name: string;
  size: number;
  kind: string;
}

// --- Quick Print Suite -----------------------------------------------------

export interface CustomMargins {
  top: number;
  right: number;
  bottom: number;
  left: number;
}

export interface PrintOptions {
  printer: string | null;
  copies: number;
  collate: boolean;
  /** `all` | `current` | `custom` */
  pageRangeMode: string;
  currentPage: number;
  pageRangeCustom: string;
  /** `all` | `odd` | `even` */
  subset: string;
  reverseOrder: boolean;
  /** `simplex` | `long_edge` | `short_edge` */
  duplex: string;
  nUp: number;
  /** `default` | `A4` | `A3` | `A5` | `Letter` | `Legal` */
  paperSize: string;
  /** `portrait` | `landscape` */
  orientation: string;
  /** `color` | `grayscale` */
  colorMode: string;
  /** `fit` | `fill` | `actual` | `custom_scale` */
  fitMode: string;
  customScale: number;
  /** `default` | `normal` | `narrow` | `wide` | `none` | `custom` */
  margins: string;
  customMargins: CustomMargins;
  centerH: boolean;
  centerV: boolean;
  /** `active` | `all` */
  excelSheets: string;
  excelSheet: string | null;
  /** `fit_sheet` | `fit_all_cols` | `fit_all_rows` | `actual` */
  excelScaling: string;
  printGridlines: boolean;
  ignorePrintArea: boolean;
}

export interface MarginsMm {
  top: number;
  right: number;
  bottom: number;
  left: number;
}

export interface PagePlacement {
  sheet: number;
  side: number;
  slot: number;
  page: number | null;
  row: number;
  col: number;
}

export interface PrintPlan {
  fileCount: number;
  totalPages: number;
  selectedPages: number[];
  estimatedPages: boolean;
  nupCols: number;
  nupRows: number;
  duplexSides: number;
  sheetsPerCopy: number;
  copies: number;
  totalSheets: number;
  paperKey: string;
  paperWmm: number;
  paperHmm: number;
  landscape: boolean;
  margins: MarginsMm;
  grayscale: boolean;
  fitMode: string;
  scalePercent: number;
  collate: boolean;
  placements: PagePlacement[];
}

export interface PrintJobResult {
  /** `images` | `rendered_pdf` | `pdf_native` | `shell` | `cad` | `mixed` */
  mode: string;
  fileCount: number;
  plan: PrintPlan;
  notes: string[];
}

// --- Selective Backup & Smart Import --------------------------------------

export interface SyncExportOptions {
  includeTags: boolean;
  includeFavorites: boolean;
  includeSpecialties: boolean;
  includeRelations: boolean;
}

export interface ExportTreeFile {
  rel: string;
  name: string;
  size: number;
}

export interface ExportTreeProject {
  project: string;
  path: string;
  files: ExportTreeFile[];
  fileCount: number;
  totalSize: number;
}

export interface ExportTree {
  projects: ExportTreeProject[];
  totalFiles: number;
  totalSize: number;
  locked: boolean;
}

export interface ProjectSelection {
  project: string;
  files: string[];
}

export interface ExportSelection {
  projects: ProjectSelection[];
}

export interface SyncProgress {
  /** `compress` | `export` | `extract` | `done` ... */
  phase: string;
  project: string;
  current: number;
  total: number;
  file: string;
  percent: number;
}

export interface ExportResult {
  path: string;
  fileCount: number;
  projectCount: number;
  totalBytes: number;
  hasMetadata: boolean;
}

export interface MetaSummary {
  tags: number;
  favorites: number;
  specialties: number;
  relations: number;
}

export interface ImportFileInfo {
  rel: string;
  size: number;
  modified: string;
  /** `new` | `identical` | `different` | `newer_archive` | `newer_local` */
  status: string;
}

export interface ImportProjectInfo {
  project: string;
  targetExists: boolean;
  fileCount: number;
  totalBytes: number;
  hasMetadata: boolean;
  meta: MetaSummary;
  files: ImportFileInfo[];
}

export interface ImportInspection {
  zipPath: string;
  format: string;
  exportedAt: string;
  projects: ImportProjectInfo[];
  totalFiles: number;
  totalBytes: number;
  ignoredEntries: number;
}

export interface ImportOptions {
  /** `smart_merge` | `merge` | `overwrite` | `into_existing` */
  mode: string;
  targetProject: string | null;
}

export interface ImportProjectSelection {
  project: string;
  files: string[];
  includeMetadata: boolean;
}

export interface ImportSelection {
  projects: ImportProjectSelection[];
}

export interface ImportResult {
  projects: string[];
  imported: number;
  updated: number;
  skipped: number;
  metadataApplied: number;
  relationTreesImported: number;
}

export interface SyncProgressPayload extends SyncProgress {
  jobId: string;
}

export interface SyncRescanDonePayload {
  projects: string[];
}

// ---------------------------------------------------------------------------
// Phase 7 DTOs — profile/onboarding, Daily Quest HUD, sync modes, Google Hub,
// GitHub updater and tray/close flow (serde camelCase).
// ---------------------------------------------------------------------------

export type SyncMode = 'local' | 'ics' | 'google_oauth';

export interface ProfileDto {
  name: string | null;
  onboarded: boolean;
}

export interface QuestTask {
  id: string;
  title: string;
  project: string;
  urgent: boolean;
  done: boolean;
  /** `local` | `google` */
  source: string;
  remoteId: string | null;
  remoteListId: string | null;
  createdAt: string;
  completedAt: string | null;
  date: string;
}

export interface QuestCalendarEvent {
  id: string;
  title: string;
  location: string | null;
  startTime: string;
  endTime: string;
  startsAt: number;
  endsAt: number;
  allDay: boolean;
  /** `now` | `upcoming` | `done` */
  status: string;
  /** `ics` | `google` */
  source: string;
  date: string;
}

export interface QuestStateDto {
  date: string;
  tasks: QuestTask[];
  updatedAt: string;
  doneCount: number;
  totalCount: number;
  xp: number;
  xpGoal: number;
  syncMode: SyncMode | string;
  calendar: QuestCalendarEvent[];
  calendarSource: string;
  calendarUpdatedAt: string | null;
  calendarError: string | null;
  googleConnected: boolean;
  googleEmail: string | null;
  googleLastSyncAt: string | null;
  googleLastError: string | null;
  icsConfigured: boolean;
  icsUrl: string | null;
  icsCacheUpdatedAt: string | null;
}

export interface GoogleClientStatus {
  configured: boolean;
  clientId: string | null;
  source: string | null;
  savedAt: string | null;
  connected: boolean;
  email: string | null;
  connecting: boolean;
  syncMode: string;
}

export interface ReleaseAssetInfo {
  name: string;
  size: number;
  url: string;
  digest: string;
}

export interface ReleaseInfo {
  tag: string;
  version: string;
  name: string;
  body: string;
  notes: string;
  htmlUrl: string;
  publishedAt: string;
  asset: ReleaseAssetInfo | null;
}

export interface PendingUpdate {
  installer: string;
  mode: string;
  tag: string;
  targetDir: string;
  exePath: string;
  queuedAt: string;
  sha256: string;
  size: number;
}

export interface UpdateCheckDto {
  currentVersion: string;
  available: boolean;
  release: ReleaseInfo | null;
  snoozed: boolean;
  snoozedUntil: number | null;
  checkedAt: number;
}

export interface UpdaterStateDto {
  currentVersion: string;
  release: ReleaseInfo | null;
  snoozedUntil: number | null;
  snoozeActive: boolean;
}

export interface UpdateDownloadDto {
  release: ReleaseInfo;
  pending: PendingUpdate;
  mode: string;
}

export interface UpdateProgressPayload {
  tag: string;
  downloaded: number;
  total: number;
  percent: number;
}

export interface CloseRequestedPayload {
  busyTasks: string[];
}

export interface GoogleHubStatus {
  desktop: boolean;
  visibleKind: string | null;
  created: string[];
  profileDir: string | null;
}

export interface HubBounds {
  x: number;
  y: number;
  width: number;
  height: number;
}
