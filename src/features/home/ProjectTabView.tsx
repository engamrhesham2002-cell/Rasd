// Project workspace tab — thin wrapper around the Phase 3 Strata File Explorer.
// All data comes from the real Rust core (`bridge.explorer`): parallel indexer,
// debounced watcher, atomic file operations, internal Recycle Bin, multi-tags,
// folder specialties, collections, preview and project map.

import { StrataExplorer } from '../explorer/StrataExplorer';

export interface ProjectTabViewProps {
  project: string;
}

export function ProjectTabView({ project }: ProjectTabViewProps) {
  return <StrataExplorer project={project} />;
}
