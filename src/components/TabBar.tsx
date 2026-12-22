// Browser-style tab bar for the active workspace: pinned icon-only tabs first,
// regular tabs with icons + close, drag reorder, middle-click close, right-click
// context menu, "+" new tab and reopen-closed button.

import { useState } from 'react';
import { pick } from '../lib/i18n';
import type { TabItem } from '../lib/types';
import { useAppStore } from '../stores/app';
import { usePhase6Store } from '../stores/phase6Store';
import { tabDisplayTitle, useTabsStore } from '../stores/tabsStore';
import { ContextMenu, type ContextMenuItem } from './ContextMenu';
import { Icon } from './Icon';

interface MenuState {
  x: number;
  y: number;
  tabId: string;
}

export function TabBar() {
  const lang = useAppStore((s) => s.lang);
  const activeWs = useAppStore((s) => s.activeWs);
  const tabs = useTabsStore((s) => s.tabs[activeWs]);
  const activeTabId = useTabsStore((s) => s.activeTabs[activeWs]);
  const closedCount = useTabsStore((s) => s.closed.length);
  const activateTab = useTabsStore((s) => s.activateTab);
  const closeTab = useTabsStore((s) => s.closeTab);
  const closeOtherTabs = useTabsStore((s) => s.closeOtherTabs);
  const openNewTab = useTabsStore((s) => s.openNewTab);
  const reopenClosed = useTabsStore((s) => s.reopenClosed);
  const reorderTabs = useTabsStore((s) => s.reorderTabs);
  const togglePinTab = useTabsStore((s) => s.togglePinTab);

  const [dragId, setDragId] = useState<string | null>(null);
  const [dragOverId, setDragOverId] = useState<string | null>(null);
  const [menu, setMenu] = useState<MenuState | null>(null);

  const pinnedTabs = tabs.filter((t) => t.pinned);
  const normalTabs = tabs.filter((t) => !t.pinned);
  const activeTab = tabs.find((t) => t.id === activeTabId) ?? null;
  const activeProject = activeTab?.kind === 'project' ? activeTab.project ?? null : null;
  const toolClass =
    'no-drag inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:bg-surface-container hover:text-on-surface transition-colors duration-state-change cursor-pointer shrink-0';

  const menuItems = (tabId: string): ContextMenuItem[] => {
    const tab = tabs.find((t) => t.id === tabId);
    if (!tab) return [];
    const isHome = tab.kind === 'home';
    const isPinned = Boolean(tab.pinned);
    const hasOtherCloseable = tabs.some((t) => t.id !== tab.id && !t.pinned && t.kind !== 'home');
    const items: ContextMenuItem[] = [];
    if (!isHome) {
      items.push({
        label: isPinned ? pick(lang, 'إلغاء التثبيت', 'Unpin tab') : pick(lang, 'تثبيت التابة', 'Pin tab'),
        icon: 'push_pin',
        onClick: () => togglePinTab(activeWs, tab.id),
      });
      items.push({
        label: pick(lang, 'تكرار', 'Duplicate'),
        icon: 'content_copy',
        onClick: () => {
          activateTab(tab.id);
          // Run after activation so duplicateActive clones this specific tab.
          window.setTimeout(() => useTabsStore.getState().duplicateActive(), 0);
        },
      });
    }
    items.push({
      label: pick(lang, 'إغلاق', 'Close'),
      icon: 'close',
      danger: true,
      disabled: isHome || isPinned,
      dividerBefore: items.length > 0,
      onClick: () => closeTab(tab.id),
    });
    if (!isHome) {
      items.push({
        label: pick(lang, 'إغلاق الباقي', 'Close others'),
        icon: 'tab_close',
        disabled: !hasOtherCloseable,
        onClick: () => closeOtherTabs(tab.id),
      });
    }
    return items;
  };

  const handleDragStart = (e: React.DragEvent<HTMLDivElement>, tab: TabItem) => {
    setDragId(tab.id);
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', tab.id);
  };

  const handleDrop = (e: React.DragEvent<HTMLDivElement>, target: TabItem) => {
    e.preventDefault();
    const fromId = dragId ?? e.dataTransfer.getData('text/plain');
    if (fromId && fromId !== target.id) reorderTabs(fromId, target.id);
    setDragId(null);
    setDragOverId(null);
  };

  const renderPinned = (tab: TabItem) => {
    const active = tab.id === activeTabId;
    const label = tabDisplayTitle(tab, lang);
    const isHome = tab.kind === 'home';
    return (
      <div
        key={tab.id}
        role="tab"
        aria-selected={active}
        title={label}
        aria-label={label}
        draggable={!isHome}
        onDragStart={(e) => handleDragStart(e, tab)}
        onDragOver={(e) => {
          e.preventDefault();
          if (dragOverId !== tab.id) setDragOverId(tab.id);
        }}
        onDragLeave={() => setDragOverId((cur) => (cur === tab.id ? null : cur))}
        onDrop={(e) => handleDrop(e, tab)}
        onClick={() => activateTab(tab.id)}
        onContextMenu={(e) => {
          e.preventDefault();
          if (!isHome) setMenu({ x: e.clientX, y: e.clientY, tabId: tab.id });
        }}
        className={`no-drag inline-flex items-center justify-center gap-1 h-7 rounded-sm border shrink-0 cursor-pointer transition-colors duration-state-change select-none ${
          isHome ? 'w-8' : 'px-gutter-sm max-w-[150px]'
        } ${
          active
            ? 'bg-surface-container-high border-outline-variant text-primary'
            : 'bg-surface-container-low border-outline text-on-surface-variant hover:bg-surface-container hover:text-on-surface'
        } ${dragOverId === tab.id ? 'ring-1 ring-secondary' : ''} ${dragId === tab.id ? 'opacity-50' : ''}`}
      >
        <Icon name={tab.icon || (isHome ? 'terminal' : 'tab')} className="text-label-lg shrink-0" />
        {!isHome ? (
          <>
            <span className="font-label text-label-sm whitespace-nowrap truncate">{label}</span>
            <Icon name="push_pin" className="text-[12px] text-primary shrink-0" />
          </>
        ) : null}
      </div>
    );
  };

  const renderTab = (tab: TabItem) => {
    const active = tab.id === activeTabId;
    const label = tabDisplayTitle(tab, lang);
    const closeable = !tab.pinned && tab.kind !== 'home';
    return (
      <div
        key={tab.id}
        role="tab"
        aria-selected={active}
        title={label}
        draggable={tab.kind !== 'home'}
        onDragStart={(e) => handleDragStart(e, tab)}
        onDragOver={(e) => {
          e.preventDefault();
          if (dragOverId !== tab.id) setDragOverId(tab.id);
        }}
        onDragLeave={() => setDragOverId((cur) => (cur === tab.id ? null : cur))}
        onDrop={(e) => handleDrop(e, tab)}
        onClick={() => activateTab(tab.id)}
        onAuxClick={(e) => {
          if (e.button === 1) {
            e.preventDefault();
            closeTab(tab.id);
          }
        }}
        onContextMenu={(e) => {
          e.preventDefault();
          setMenu({ x: e.clientX, y: e.clientY, tabId: tab.id });
        }}
        className={`no-drag inline-flex items-center gap-gutter-sm px-gutter-md py-1 rounded-sm border shrink-0 cursor-pointer transition-colors duration-state-change select-none ${
          active
            ? 'bg-surface-container-high border-outline-variant text-on-surface'
            : 'bg-surface-container-low border-outline text-on-surface-variant hover:bg-surface-container hover:text-on-surface'
        } ${dragOverId === tab.id ? 'ring-1 ring-secondary' : ''} ${dragId === tab.id ? 'opacity-50' : ''}`}
      >
        <Icon
          name={tab.icon || (tab.kind === 'project' ? 'architecture' : tab.kind === 'home' ? 'terminal' : 'tab')}
          className={`text-label-lg ${active ? 'text-primary' : 'text-secondary'}`}
        />
        <span className="font-label text-label-md whitespace-nowrap max-w-[170px] truncate">{label}</span>
        {closeable ? (
          <button
            type="button"
            aria-label={`${pick(lang, 'إغلاق', 'Close')} ${label}`}
            onClick={(e) => {
              e.stopPropagation();
              closeTab(tab.id);
            }}
            className="inline-flex items-center justify-center w-4 h-4 rounded-sm text-on-surface-variant hover:bg-surface-container-highest hover:text-on-surface cursor-pointer"
          >
            <Icon name="close" className="text-label-sm" />
          </button>
        ) : null}
      </div>
    );
  };

  return (
    <div className="flex items-center gap-gutter-sm px-gutter-lg py-gutter-xs bg-surface border-b border-outline overflow-x-auto">
      {pinnedTabs.length > 0 ? (
        <div className="flex items-center gap-gutter-xs pe-gutter-sm border-e border-outline shrink-0">
          {pinnedTabs.map(renderPinned)}
        </div>
      ) : null}

      <div className="flex items-center gap-gutter-xs flex-1 min-w-0">
        <div role="tablist" aria-label={pick(lang, 'تبويبات مساحة العمل', 'Workspace tabs')} className="flex items-center gap-gutter-xs">
          {normalTabs.map(renderTab)}
        </div>

        <button
          type="button"
          aria-label={pick(lang, 'تبويب جديد', 'New tab')}
          title={`${pick(lang, 'تبويب جديد', 'New tab')} (Ctrl+T)`}
          onClick={() => openNewTab()}
          className="no-drag inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:bg-surface-container hover:text-on-surface transition-colors duration-state-change cursor-pointer shrink-0"
        >
          <Icon name="add" className="text-title-md" />
        </button>

        <div className="ms-auto flex items-center gap-0.5 shrink-0">
          <button
            type="button"
            aria-label={pick(lang, 'الخريطة اللوغاريتمية المكانية', 'Spatial Log Map')}
            title={`${pick(lang, 'الخريطة اللوغاريتمية المكانية', 'Spatial Log Map')} (Ctrl+M / F9)`}
            onClick={() => usePhase6Store.getState().openLogMap()}
            className={toolClass}
          >
            <Icon name="map" className="text-label-lg" />
          </button>
          <button
            type="button"
            aria-label={pick(lang, 'الطباعة السريعة', 'Quick Print')}
            title={`${pick(lang, 'الطباعة السريعة', 'Quick Print')} (Ctrl+P)`}
            onClick={() =>
              usePhase6Store.getState().openQuickPrint({ project: activeProject, paths: [], currentPage: 1 })
            }
            className={toolClass}
          >
            <Icon name="print" className="text-label-lg" />
          </button>
          <button
            type="button"
            aria-label={pick(lang, 'شجرة الملفات المرتبطة', 'Related Files Tree')}
            title={pick(lang, 'شجرة الملفات المرتبطة', 'Related Files Tree')}
            onClick={() => {
              if (activeProject) usePhase6Store.getState().openRelations({ project: activeProject });
              else
                useAppStore
                  .getState()
                  .pushToast('info', pick(lang, 'افتح تبويب مشروع أولًا.', 'Open a project tab first.'));
            }}
            className={toolClass}
          >
            <Icon name="account_tree" className="text-label-lg" />
          </button>
          <button
            type="button"
            aria-label={pick(lang, 'النسخ الاحتياطي الانتقائي والاستيراد الذكي', 'Selective Backup & Smart Import')}
            title={pick(lang, 'النسخ الاحتياطي الانتقائي والاستيراد الذكي', 'Selective Backup & Smart Import')}
            onClick={() => usePhase6Store.getState().openSync('export', activeProject)}
            className={toolClass}
          >
            <Icon name="swap_vert" className="text-label-lg" />
          </button>
        </div>

        <button
          type="button"
          aria-label={pick(lang, 'إعادة فتح تبويب مغلق', 'Reopen closed tab')}
          title={`${pick(lang, 'إعادة فتح تبويب مغلق', 'Reopen closed tab')} (Ctrl+Shift+T)`}
          onClick={() => reopenClosed()}
          disabled={closedCount === 0}
          className={`no-drag ms-1 inline-flex items-center gap-gutter-xs px-gutter-sm h-7 rounded-sm border shrink-0 transition-colors duration-state-change ${
            closedCount === 0
              ? 'border-transparent text-on-surface-variant/40 cursor-default'
              : 'border-outline bg-surface-container-low text-on-surface-variant hover:text-on-surface hover:border-outline-variant cursor-pointer'
          }`}
        >
          <Icon name="undo" className="text-label-lg" />
          <span className="font-mono text-mono-sm tnum">{closedCount}</span>
        </button>
      </div>

      {menu ? (
        <ContextMenu x={menu.x} y={menu.y} items={menuItems(menu.tabId)} onClose={() => setMenu(null)} />
      ) : null}
    </div>
  );
}
