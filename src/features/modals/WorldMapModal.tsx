// Global Projects World Map modal (shared across all 5 workspaces): a live SVG
// constellation of every indexed project with a selectable node, per-project detail
// panel, open / open-in-new-tab / favorite actions and a readable project index.

import { useMemo, useState } from 'react';
import { formatInt } from '../../lib/format';
import { pick } from '../../lib/i18n';
import type { ProjectSummary } from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { useProjectsStore } from '../../stores/projectsStore';
import { useTabsStore } from '../../stores/tabsStore';
import { Icon } from '../../components/Icon';
import { Modal } from '../../components/Modal';

const MAP_W = 1000;
const MAP_H = 560;
const CX = MAP_W / 2;
const CY = MAP_H / 2;

interface NodePos {
  project: ProjectSummary;
  x: number;
  y: number;
  r: number;
}

function layoutNodes(projects: ProjectSummary[]): NodePos[] {
  const sorted = [...projects].sort((a, b) => {
    const fav = Number(b.favorite) - Number(a.favorite);
    if (fav !== 0) return fav;
    return a.project.localeCompare(b.project);
  });
  const total = sorted.length;
  if (total === 0) return [];
  const innerCount = Math.min(total, Math.min(6, Math.max(1, Math.ceil(total * 0.35))));
  const outerCount = total - innerCount;
  const out: NodePos[] = [];
  sorted.forEach((project, i) => {
    const weight = 8 + Math.min(10, Math.round(Math.sqrt(project.fileCount + 1) * 1.6));
    if (i < innerCount) {
      const angle = -Math.PI / 2 + (i / innerCount) * Math.PI * 2;
      const rx = 190;
      const ry = 128;
      out.push({ project, x: CX + Math.cos(angle) * rx, y: CY + Math.sin(angle) * ry, r: weight });
    } else {
      const j = i - innerCount;
      const angle = -Math.PI / 2 + ((j + 0.5) / Math.max(1, outerCount)) * Math.PI * 2;
      const rx = 405;
      const ry = 232;
      out.push({ project, x: CX + Math.cos(angle) * rx, y: CY + Math.sin(angle) * ry, r: weight });
    }
  });
  return out;
}

function truncateLabel(name: string, max = 14): string {
  return name.length > max ? `${name.slice(0, max - 1)}…` : name;
}

export function WorldMapModal() {
  const lang = useAppStore((s) => s.lang);
  const setModal = useAppStore((s) => s.setModal);
  const pushToast = useAppStore((s) => s.pushToast);

  const projects = useProjectsStore((s) => s.projects);
  const totalFiles = useProjectsStore((s) => s.totalFiles);
  const favoriteCount = useProjectsStore((s) => s.favoriteCount);
  const toggleFavorite = useProjectsStore((s) => s.toggleFavorite);

  const openProject = useTabsStore((s) => s.openProject);
  const activeWs = useAppStore((s) => s.activeWs);

  const [selectedName, setSelectedName] = useState<string | null>(null);

  const close = () => setModal(null);

  const nodes = useMemo(() => layoutNodes(projects), [projects]);
  const selected = useMemo(() => {
    const hit = projects.find((p) => p.project === selectedName);
    return hit ?? projects[0] ?? null;
  }, [projects, selectedName]);

  const topTags = useMemo(() => {
    const counts = new Map<string, number>();
    for (const p of projects) {
      for (const tag of p.topTags) counts.set(tag, (counts.get(tag) ?? 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 10);
  }, [projects]);

  const scanLogs = useMemo(() => {
    const maxFiles = projects.reduce((m, p) => Math.max(m, p.fileCount), 0) || 1;
    return [...projects].sort((a, b) => b.fileCount - a.fileCount).slice(0, 5).map((p) => ({
      ...p,
      pct: Math.max(4, Math.round((p.fileCount / maxFiles) * 100)),
    }));
  }, [projects]);

  const open = (project: ProjectSummary, newTab: boolean) => {
    openProject(project.project, { newTab });
    pushToast(
      'info',
      pick(
        lang,
        `تم فتح «${project.project}» في مساحة العمل ${activeWs}`,
        `Opened "${project.project}" in workspace ${activeWs}`,
      ),
    );
    close();
  };

  return (
    <Modal
      title={pick(lang, 'خريطة عالم المشاريع', 'Projects World Map')}
      subtitle="global --all-workspaces --live"
      icon="public"
      iconClass="text-secondary"
      onClose={close}
      maxWidthClass="max-w-5xl"
      footer={
        <>
          <button
            type="button"
            onClick={() => setModal('newProject')}
            className="me-auto inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer"
          >
            <Icon name="add" className="text-label-lg" />
            <span>{pick(lang, 'مشروع جديد', 'New project')}</span>
          </button>
          <button
            type="button"
            onClick={close}
            className="px-gutter-md py-gutter-xs rounded-sm bg-surface-container-high border border-outline text-on-surface hover:border-outline-variant font-label text-label-md transition-colors duration-state-change cursor-pointer"
          >
            {pick(lang, 'إغلاق', 'Close')}
          </button>
        </>
      }
    >
      {/* Summary strip */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-gutter-sm">
        <div className="px-gutter-md py-gutter-sm rounded-md bg-surface-container-low border border-outline flex flex-col gap-0.5">
          <span className="font-label text-label-sm text-on-surface-variant">{pick(lang, 'المشاريع', 'Projects')}</span>
          <span className="font-mono text-headline-md text-primary tnum" dir="ltr">
            {formatInt(projects.length)}
          </span>
        </div>
        <div className="px-gutter-md py-gutter-sm rounded-md bg-surface-container-low border border-outline flex flex-col gap-0.5">
          <span className="font-label text-label-sm text-on-surface-variant">{pick(lang, 'الملفات المفهرسة', 'Indexed Files')}</span>
          <span className="font-mono text-headline-md text-secondary tnum" dir="ltr">
            {formatInt(totalFiles)}
          </span>
        </div>
        <div className="px-gutter-md py-gutter-sm rounded-md bg-surface-container-low border border-outline flex flex-col gap-0.5">
          <span className="font-label text-label-sm text-on-surface-variant">{pick(lang, 'المفضلة', 'Favorites')}</span>
          <span className="font-mono text-headline-md text-warning tnum" dir="ltr">
            {formatInt(favoriteCount)}
          </span>
        </div>
        <div className="px-gutter-md py-gutter-sm rounded-md bg-surface-container-low border border-outline flex flex-col gap-0.5">
          <span className="font-label text-label-sm text-on-surface-variant">{pick(lang, 'الوسوم', 'Tags')}</span>
          <span className="font-mono text-headline-md text-on-surface tnum" dir="ltr">
            {formatInt(topTags.length)}
          </span>
        </div>
      </div>

      {projects.length === 0 ? (
        <div className="p-gutter-xl rounded-md bg-surface-container-low border border-dashed border-outline-variant flex flex-col items-center gap-gutter-sm text-center">
          <Icon name="public_off" className="text-display-md text-on-surface-variant" />
          <h3 className="font-headline text-title-md text-on-surface">
            {pick(lang, 'خريطة العالم فارغة — لا توجد مشاريع بعد', 'The world map is empty — no projects yet')}
          </h3>
          <span className="font-label text-label-md text-on-surface-variant max-w-xl">
            {pick(
              lang,
              'أنشئ أول مشروع داخل مجلد LOG وستظهر عقدته هنا مع اتصالاته ووسومه وتفاصيله.',
              'Create your first project inside LOG and its node will appear here with its connections, tags and details.',
            )}
          </span>
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-[1fr_280px] gap-gutter-md items-start">
          {/* SVG constellation */}
          <div className="rounded-md bg-surface-container-low border border-outline overflow-hidden relative">
            <div className="px-gutter-md py-gutter-xs bg-surface-container border-b border-outline flex items-center justify-between gap-gutter-sm">
              <span className="font-mono text-mono-sm text-secondary" dir="ltr">
                root@rasd:~$ map --global --nodes {projects.length}
              </span>
              <div className="flex items-center gap-gutter-sm font-mono text-mono-sm text-on-surface-variant" dir="ltr">
                <span className="inline-flex items-center gap-gutter-xs">
                  <span className="w-2 h-2 rounded-full bg-primary" /> favorite
                </span>
                <span className="inline-flex items-center gap-gutter-xs">
                  <span className="w-2 h-2 rounded-full bg-secondary" /> project
                </span>
              </div>
            </div>

            <svg
              viewBox={`0 0 ${MAP_W} ${MAP_H}`}
              className="w-full h-auto block select-none"
              role="img"
              aria-label={pick(lang, 'خريطة عالم المشاريع', 'Projects World Map')}
            >
              <defs>
                <radialGradient id="rasd-map-glow" cx="50%" cy="50%" r="50%">
                  <stop offset="0%" stopColor="rgb(var(--color-secondary))" stopOpacity="0.22" />
                  <stop offset="55%" stopColor="rgb(var(--color-secondary))" stopOpacity="0.05" />
                  <stop offset="100%" stopColor="rgb(var(--color-secondary))" stopOpacity="0" />
                </radialGradient>
              </defs>
              <rect x="0" y="0" width={MAP_W} height={MAP_H} fill="rgb(var(--color-surface-container-low))" />
              <circle cx={CX} cy={CY} r="420" fill="url(#rasd-map-glow)" />
              {/* Orbit rings */}
              <ellipse cx={CX} cy={CY} rx="190" ry="128" fill="none" stroke="rgb(var(--color-outline))" strokeDasharray="4 6" />
              <ellipse cx={CX} cy={CY} rx="405" ry="232" fill="none" stroke="rgb(var(--color-outline))" strokeDasharray="4 8" />
              <line x1="40" y1={CY} x2="960" y2={CY} stroke="rgb(var(--color-outline))" strokeOpacity="0.5" strokeDasharray="2 8" />
              <line x1={CX} y1="28" x2={CX} y2={MAP_H - 28} stroke="rgb(var(--color-outline))" strokeOpacity="0.5" strokeDasharray="2 8" />

              {/* Links to the RASD hub */}
              {nodes.map((n) => {
                const isSel = selected?.project === n.project.project;
                return (
                  <line
                    key={`link-${n.project.project}`}
                    x1={CX}
                    y1={CY}
                    x2={n.x}
                    y2={n.y}
                    stroke={n.project.favorite ? 'rgb(var(--color-primary))' : 'rgb(var(--color-secondary))'}
                    strokeOpacity={isSel ? 0.85 : 0.22}
                    strokeWidth={isSel ? 2 : 1}
                  />
                );
              })}

              {/* Hub */}
              <g>
                <circle cx={CX} cy={CY} r="42" fill="rgb(var(--color-surface-container))" stroke="rgb(var(--color-secondary))" strokeWidth="2" />
                <circle cx={CX} cy={CY} r="30" fill="none" stroke="rgb(var(--color-primary))" strokeOpacity="0.5" strokeDasharray="3 4" />
                <text x={CX} y={CY - 2} textAnchor="middle" fill="rgb(var(--color-on-surface))" fontSize="15" fontWeight="700" fontFamily="JetBrains Mono, monospace">
                  RASD
                </text>
                <text x={CX} y={CY + 14} textAnchor="middle" fill="rgb(var(--color-secondary))" fontSize="10" fontFamily="JetBrains Mono, monospace">
                  {projects.length} nodes
                </text>
              </g>

              {/* Project nodes */}
              {nodes.map((n) => {
                const p = n.project;
                const isSel = selected?.project === p.project;
                const color = p.favorite ? 'rgb(var(--color-primary))' : 'rgb(var(--color-secondary))';
                const labelY = n.y < CY ? n.y - n.r - 10 : n.y + n.r + 16;
                const labelAnchor = n.x > CX + 180 ? 'end' : n.x < CX - 180 ? 'start' : 'middle';
                return (
                  <g
                    key={`node-${p.project}`}
                    role="button"
                    tabIndex={0}
                    aria-label={`${p.project} — ${p.fileCount} files`}
                    onClick={() => setSelectedName(p.project)}
                    onDoubleClick={() => open(p, false)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        setSelectedName(p.project);
                      }
                    }}
                    className="cursor-pointer"
                  >
                    {p.favorite ? <circle cx={n.x} cy={n.y} r={n.r + 9} fill="none" stroke={color} strokeOpacity="0.45" /> : null}
                    {isSel ? <circle cx={n.x} cy={n.y} r={n.r + 5} fill="none" stroke="rgb(var(--color-on-surface))" strokeWidth="1.5" /> : null}
                    <circle
                      cx={n.x}
                      cy={n.y}
                      r={n.r}
                      fill={p.favorite ? 'rgb(var(--color-primary-container))' : 'rgb(var(--color-surface-container-high))'}
                      stroke={color}
                      strokeWidth={isSel ? 2.5 : 1.5}
                    />
                    <text
                      x={n.x}
                      y={n.y + 4}
                      textAnchor="middle"
                      fill={p.favorite ? 'rgb(var(--color-on-primary-container))' : 'rgb(var(--color-on-surface))'}
                      fontSize="11"
                      fontWeight="700"
                      fontFamily="JetBrains Mono, monospace"
                    >
                      {p.fileCount > 999 ? `${Math.round(p.fileCount / 100) / 10}k` : p.fileCount}
                    </text>
                    <text
                      x={n.x}
                      y={labelY}
                      textAnchor={labelAnchor}
                      fill="rgb(var(--color-on-surface))"
                      fontSize="12"
                      fontWeight={isSel ? 700 : 500}
                      fontFamily="IBM Plex Sans Arabic, sans-serif"
                    >
                      {truncateLabel(p.project)}
                    </text>
                  </g>
                );
              })}
            </svg>

            <div className="px-gutter-md py-gutter-xs bg-surface-container border-t border-outline font-mono text-mono-sm text-on-surface-variant flex flex-wrap items-center justify-between gap-gutter-sm">
              <span>{pick(lang, 'انقر عقدة لتحديد المشروع، وانقر مرتين لفتحه', 'Click a node to select, double-click to open')}</span>
              <span dir="ltr">size ∝ fileCount</span>
            </div>
          </div>

          {/* Side panel: selected project + index */}
          <div className="flex flex-col gap-gutter-sm">
            {selected ? (
              <article className="p-gutter-md rounded-md bg-surface-container-low border border-secondary flex flex-col gap-gutter-sm">
                <div className="flex items-start justify-between gap-gutter-sm">
                  <div className="flex flex-col min-w-0">
                    <span className="font-mono text-mono-sm text-secondary" dir="ltr">
                      // SELECTED NODE
                    </span>
                    <h3 className="font-headline text-title-md text-on-surface break-words">{selected.project}</h3>
                  </div>
                  <button
                    type="button"
                    onClick={() => void toggleFavorite(selected.project)}
                    title={selected.favorite ? pick(lang, 'إزالة من المفضلة', 'Remove from favorites') : pick(lang, 'إضافة للمفضلة', 'Add to favorites')}
                    aria-label={selected.favorite ? pick(lang, 'إزالة من المفضلة', 'Remove from favorites') : pick(lang, 'إضافة للمفضلة', 'Add to favorites')}
                    className={`inline-flex items-center justify-center w-8 h-8 rounded-sm border shrink-0 transition-colors duration-state-change cursor-pointer ${
                      selected.favorite ? 'border-warning text-warning bg-warning/10' : 'border-outline text-on-surface-variant hover:text-warning'
                    }`}
                  >
                    <Icon name="star" filled={selected.favorite} className="text-title-md" />
                  </button>
                </div>

                <span className="font-mono text-mono-sm text-on-surface-variant break-all" dir="ltr" title={selected.path}>
                  {selected.path}
                </span>

                <div className="grid grid-cols-2 gap-gutter-xs font-mono text-mono-sm">
                  <div className="px-gutter-sm py-gutter-xs rounded-sm bg-surface-container border border-outline flex flex-col">
                    <span className="text-on-surface-variant text-[10px] uppercase">{pick(lang, 'ملفات', 'Files')}</span>
                    <span className="text-primary tnum" dir="ltr">{formatInt(selected.fileCount)}</span>
                  </div>
                  <div className="px-gutter-sm py-gutter-xs rounded-sm bg-surface-container border border-outline flex flex-col">
                    <span className="text-on-surface-variant text-[10px] uppercase">{pick(lang, 'مجلدات', 'Folders')}</span>
                    <span className="text-secondary tnum" dir="ltr">{formatInt(selected.subfolderCount)}</span>
                  </div>
                </div>

                {selected.topTags.length > 0 ? (
                  <div className="flex flex-wrap gap-gutter-xs">
                    {selected.topTags.slice(0, 6).map((tag) => (
                      <span key={tag} className="px-gutter-xs py-0.5 rounded-sm bg-surface-container border border-outline font-mono text-mono-sm text-secondary" dir="auto">
                        #{tag}
                      </span>
                    ))}
                  </div>
                ) : null}

                <div className="flex flex-wrap items-center gap-gutter-xs pt-gutter-xs border-t border-outline">
                  <button
                    type="button"
                    onClick={() => open(selected, false)}
                    className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-md transition-colors duration-state-change cursor-pointer"
                  >
                    <Icon name="folder_open" className="text-label-lg" />
                    <span>{pick(lang, 'فتح', 'Open')}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => open(selected, true)}
                    className="inline-flex items-center gap-gutter-xs px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-outline text-on-surface hover:border-secondary font-label text-label-md transition-colors duration-state-change cursor-pointer"
                  >
                    <Icon name="open_in_new" className="text-label-lg text-secondary" />
                    <span>{pick(lang, 'تبويب جديد', 'New tab')}</span>
                  </button>
                </div>
              </article>
            ) : null}

            <article className="p-gutter-md rounded-md bg-surface-container-low border border-outline flex flex-col gap-gutter-sm">
              <span className="font-mono text-mono-sm text-secondary" dir="ltr">
                // PROJECT INDEX
              </span>
              <div className="flex flex-col gap-gutter-xs max-h-52 overflow-y-auto pe-1">
                {nodes.map((n) => {
                  const p = n.project;
                  const isSel = selected?.project === p.project;
                  return (
                    <button
                      key={`idx-${p.project}`}
                      type="button"
                      onClick={() => setSelectedName(p.project)}
                      onDoubleClick={() => open(p, false)}
                      className={`w-full px-gutter-sm py-gutter-xs rounded-sm border flex items-center justify-between gap-gutter-sm text-start transition-colors duration-state-change cursor-pointer ${
                        isSel
                          ? 'bg-surface-container-high border-secondary text-on-surface'
                          : 'bg-surface-container border-transparent text-on-surface-variant hover:text-on-surface hover:border-outline'
                      }`}
                    >
                      <span className="flex items-center gap-gutter-xs min-w-0">
                        <Icon
                          name={p.favorite ? 'star' : 'architecture'}
                          filled={p.favorite}
                          className={`text-label-md shrink-0 ${p.favorite ? 'text-warning' : 'text-secondary'}`}
                        />
                        <span className="font-label text-label-sm truncate" dir="auto">
                          {p.project}
                        </span>
                      </span>
                      <span className="font-mono text-mono-sm tnum shrink-0" dir="ltr">
                        {formatInt(p.fileCount)}
                      </span>
                    </button>
                  );
                })}
              </div>
            </article>

            {scanLogs.length > 0 ? (
              <article className="p-gutter-md rounded-md bg-surface-container-low border border-outline flex flex-col gap-gutter-xs">
                <span className="font-mono text-mono-sm text-secondary" dir="ltr">
                  // LARGEST PROJECTS
                </span>
                {scanLogs.map((p) => (
                  <div key={`scan-${p.project}`} className="flex flex-col gap-[3px]">
                    <div className="flex items-center justify-between font-mono text-mono-sm">
                      <span className="text-on-surface truncate" dir="auto">{p.project}</span>
                      <span className="text-on-surface-variant tnum shrink-0" dir="ltr">{formatInt(p.fileCount)}</span>
                    </div>
                    <div className="w-full h-1.5 rounded-full bg-surface-container-highest overflow-hidden">
                      <div className="h-full bg-primary rounded-full" style={{ width: `${p.pct}%` }} />
                    </div>
                  </div>
                ))}
              </article>
            ) : null}

            {topTags.length > 0 ? (
              <article className="p-gutter-md rounded-md bg-surface-container-low border border-outline flex flex-col gap-gutter-xs">
                <span className="font-mono text-mono-sm text-secondary" dir="ltr">
                  // TAG CLOUD
                </span>
                <div className="flex flex-wrap gap-gutter-xs">
                  {topTags.map(([tag, count]) => (
                    <span key={`cloud-${tag}`} className="inline-flex items-center gap-1 px-gutter-sm py-0.5 rounded-full bg-surface-container border border-outline font-label text-label-sm text-on-surface" dir="auto">
                      #{tag}
                      <span className="font-mono text-mono-sm text-on-surface-variant tnum" dir="ltr">{count}</span>
                    </span>
                  ))}
                </div>
              </article>
            ) : null}
          </div>
        </div>
      )}
    </Modal>
  );
}
