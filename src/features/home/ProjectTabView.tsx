// Project workspace tab — thin wrapper around the Phase 3 Strata File Explorer.
// All data comes from the real Rust core (`bridge.explorer`): parallel indexer,
// debounced watcher, atomic file operations, internal Recycle Bin, multi-tags,
// folder specialties, collections, preview and project map.

import { useAppStore } from '../../stores/app';
import { useTabsStore } from '../../stores/tabsStore';
import { StrataExplorer } from '../explorer/StrataExplorer';

export interface ProjectTabViewProps {
  project: string;
  initialRel?: string;
}

export function ProjectTabView({ project, initialRel }: ProjectTabViewProps) {
  const activeWs = useAppStore((s) => s.activeWs);
  const tabInitialRel = useTabsStore((s) => {
    const list = s.tabs[activeWs] ?? [];
    const active = list.find((t) => t.id === s.activeTabs[activeWs]);
    return active?.kind === 'project' && active.project === project ? active.initialRel : undefined;
  });

  return <StrataExplorer project={project} initialRel={initialRel ?? tabInitialRel} />;
}
