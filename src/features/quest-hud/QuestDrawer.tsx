// 3. Daily Quest & task management side drawer (Stitch quest-drawer):
// header `DAILY_QUEST // HUD` + count badge + XP bar, quick-add with project
// dropdown & urgent flag, today's schedule (up to 5 events with refresh and
// Open Calendar) and the checklist with per-task toggle/delete.

import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { pick } from '../../lib/i18n';
import type { Lang, QuestCalendarEvent } from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { useProjectsStore } from '../../stores/projectsStore';
import { useQuestStore } from '../../stores/questStore';
import { useTabsStore } from '../../stores/tabsStore';
import { Icon } from '../../components/Icon';

const GENERAL_PROJECT = 'عام';
const MAX_SCHEDULE_EVENTS = 5;

function eventStatusLabel(ev: QuestCalendarEvent, lang: Lang): string {
  if (ev.allDay) return pick(lang, 'طوال اليوم', 'All day');
  if (ev.status === 'now') return pick(lang, 'الآن', 'Now');
  if (ev.status === 'done') return pick(lang, 'انتهى', 'Done');
  return ev.startTime || '—';
}

export function QuestDrawer() {
  const lang = useAppStore((s) => s.lang);
  const drawerOpen = useQuestStore((s) => s.drawerOpen);
  const state = useQuestStore((s) => s.state);
  const pendingIds = useQuestStore((s) => s.pendingIds);
  const adding = useQuestStore((s) => s.adding);
  const closeDrawer = useQuestStore((s) => s.closeDrawer);
  const addTask = useQuestStore((s) => s.addTask);
  const toggleTask = useQuestStore((s) => s.toggleTask);
  const deleteTask = useQuestStore((s) => s.deleteTask);
  const clearCompleted = useQuestStore((s) => s.clearCompleted);
  const refreshCalendar = useQuestStore((s) => s.refreshCalendar);
  const projects = useProjectsStore((s) => s.projects);
  const openGoogleHubTab = useTabsStore((s) => s.openGoogleHubTab);

  const [title, setTitle] = useState('');
  const [project, setProject] = useState(GENERAL_PROJECT);
  const [urgent, setUrgent] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [clearing, setClearing] = useState(false);

  const projectOptions = useMemo(() => {
    const names = projects.map((p) => p.project).filter((n) => n && n !== GENERAL_PROJECT);
    return [...names, GENERAL_PROJECT];
  }, [projects]);

  // Reset transient calendar busy flag if the drawer re-opens after unmount safety.
  useEffect(() => {
    if (!drawerOpen) {
      setRefreshing(false);
      setClearing(false);
    }
  }, [drawerOpen]);

  if (!drawerOpen) return null;

  const tasks = state?.tasks ?? [];
  const doneCount = state?.doneCount ?? 0;
  const totalCount = state?.totalCount ?? 0;
  const xp = state?.xp ?? 0;
  const xpGoal = state?.xpGoal ?? 0;
  const xpPercent = xpGoal > 0 ? Math.min(100, Math.max(0, (xp / xpGoal) * 100)) : 0;
  const events = (state?.calendar ?? []).slice(0, MAX_SCHEDULE_EVENTS);
  const sourceLabel =
    state?.calendarSource === 'google'
      ? 'Google Calendar'
      : state?.calendarSource === 'ics'
        ? 'ICS'
        : pick(lang, 'غير مفعّل', 'Not connected');

  const submitTask = async (e: FormEvent) => {
    e.preventDefault();
    if (adding) return;
    const ok = await addTask(title, project, urgent);
    if (ok) {
      setTitle('');
      setUrgent(false);
    }
  };

  const handleRefresh = async () => {
    if (refreshing) return;
    setRefreshing(true);
    try {
      await refreshCalendar();
    } finally {
      setRefreshing(false);
    }
  };

  const handleClear = async () => {
    if (clearing || doneCount === 0) return;
    setClearing(true);
    try {
      await clearCompleted();
    } finally {
      setClearing(false);
    }
  };

  const handleOpenCalendar = () => {
    openGoogleHubTab('calendar');
    closeDrawer();
  };

  const emptyScheduleHint =
    state?.syncMode === 'local'
      ? pick(
          lang,
          'وضع المزامنة الحالي محلي — اختر ICS أو Google من الإعدادات لعرض جدول اليوم.',
          "Local sync mode is active — choose ICS or Google in Settings to show today's schedule.",
        )
      : state?.syncMode === 'ics' && !state?.icsConfigured
        ? pick(lang, 'أضف رابط تقويم ICS من الإعدادات.', 'Add an ICS calendar URL from Settings.')
        : pick(lang, 'لا توجد مواعيد اليوم.', 'No events scheduled today.');

  return (
    <>
      <div
        className="fixed inset-0 z-40 bg-surface/60"
        aria-hidden="true"
        onClick={closeDrawer}
      />
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={pick(lang, 'إدارة مهام اليوم والجدول الهندسي', "Manage today's tasks and schedule")}
        className="fixed inset-y-0 end-0 z-50 w-full sm:w-96 max-w-full bg-surface-container border-s border-outline flex flex-col justify-between animate-surface-enter"
        data-quest-drawer="true"
      >
        <div className="flex flex-col min-h-0 flex-1">
          {/* Drawer header */}
          <div className="flex items-center justify-between px-gutter-lg py-gutter-md border-b border-outline bg-surface-container-low shrink-0">
            <div className="flex items-center gap-gutter-sm min-w-0">
              <Icon name="checklist" className="text-headline-md text-secondary shrink-0" />
              <div className="flex flex-col min-w-0">
                <h2 className="font-title text-title-md text-on-surface truncate">
                  {pick(lang, 'مهام اليوم والجدول', "Today's Tasks & Schedule")}
                </h2>
                <span className="font-mono text-mono-sm text-on-surface-variant" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
                  {pick(lang, 'المهام اليومية', 'DAILY QUESTS')}
                </span>
              </div>
            </div>
            <div className="flex items-center gap-gutter-sm shrink-0">
              <span
                className="font-mono text-mono-sm px-gutter-sm py-0.5 rounded-sm bg-primary-container text-on-primary-container tnum"
                dir="ltr"
              >
                {doneCount}/{totalCount}
              </span>
              <button
                type="button"
                onClick={closeDrawer}
                aria-label={pick(lang, 'إغلاق لوحة المهام', 'Close task drawer')}
                className="inline-flex items-center justify-center w-8 h-8 rounded-sm text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface transition-colors duration-state-change cursor-pointer"
              >
                <Icon name="close" className="text-title-md" />
              </button>
            </div>
          </div>

          {/* XP progress */}
          <div className="px-gutter-lg py-gutter-sm border-b border-outline bg-surface-container-low flex flex-col gap-1 shrink-0">
            <div className="flex items-center justify-between font-mono text-mono-sm text-on-surface-variant">
              <span className="text-secondary">XP</span>
              <span dir="ltr" className="tnum">
                {xp}/{xpGoal} XP
              </span>
            </div>
            <div
              className="h-1.5 rounded-full bg-surface-container-highest overflow-hidden"
              role="progressbar"
              aria-valuemin={0}
              aria-valuemax={xpGoal}
              aria-valuenow={xp}
            >
              <div
                className="h-full rounded-full bg-secondary transition-all duration-300"
                style={{ width: `${xpPercent}%` }}
              />
            </div>
          </div>

          <div className="flex-1 min-h-0 overflow-y-auto flex flex-col">
            {/* Quick add form */}
            <form
              onSubmit={(e) => void submitTask(e)}
              className="p-gutter-lg border-b border-outline bg-surface-container flex flex-col gap-gutter-sm"
            >
              <label className="sr-only" htmlFor="quest-new-task-input">
                {pick(lang, 'أضف مهمة هندسية جديدة', 'Add a new task')}
              </label>
              <input
                id="quest-new-task-input"
                type="text"
                value={title}
                maxLength={200}
                onChange={(e) => setTitle(e.target.value)}
                placeholder={pick(lang, 'أضف مهمة هندسية جديدة...', 'Add a new task...')}
                className="w-full rounded bg-surface-container-low border border-outline px-gutter-md py-gutter-sm font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:border-secondary focus:outline-none"
              />
              <div className="flex items-center justify-between gap-gutter-sm flex-wrap">
                <select
                  aria-label={pick(lang, 'اختر المشروع', 'Choose project')}
                  value={project}
                  onChange={(e) => setProject(e.target.value)}
                  className="flex-1 min-w-0 rounded bg-surface-container-low border border-outline px-gutter-sm py-gutter-xs font-label text-label-md text-on-surface focus:border-secondary focus:outline-none cursor-pointer"
                >
                  {projectOptions.map((name) => (
                    <option key={name} value={name}>
                      {name === GENERAL_PROJECT ? pick(lang, 'عام', 'General') : name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  aria-pressed={urgent}
                  onClick={() => setUrgent((v) => !v)}
                  className={`inline-flex items-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm border font-label text-label-sm transition-colors cursor-pointer shrink-0 ${
                    urgent
                      ? 'bg-warning/20 border-warning text-warning'
                      : 'bg-surface-container-low border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant'
                  }`}
                >
                  <Icon name="priority_high" className="text-label-md" />
                  <span>{pick(lang, 'عاجل', 'Urgent')}</span>
                </button>
                <button
                  type="submit"
                  disabled={adding || !title.trim()}
                  className="inline-flex items-center justify-center gap-gutter-xs px-gutter-md py-gutter-xs rounded bg-primary text-on-primary font-label text-label-md hover:bg-primary-container hover:text-on-primary-container transition-colors duration-state-change disabled:opacity-50 disabled:cursor-not-allowed shrink-0 cursor-pointer"
                >
                  <Icon name={adding ? 'hourglass_top' : 'add'} className="text-label-lg" />
                  <span>{pick(lang, 'إضافة', 'Add')}</span>
                </button>
              </div>
            </form>

            {/* Today's schedule */}
            <div className="px-gutter-lg py-gutter-md border-b border-outline bg-surface-container-low flex flex-col gap-gutter-sm">
              <div className="flex items-center justify-between gap-gutter-sm">
                <div className="flex items-center gap-gutter-xs min-w-0">
                  <Icon name="calendar_today" className="text-label-lg text-secondary" />
                  <span className="font-label text-label-md text-on-surface">
                    {pick(lang, 'جدول اليوم', "Today's Schedule")}
                  </span>
                </div>
                <div className="flex items-center gap-gutter-xs shrink-0">
                  <span className="font-mono text-mono-sm text-secondary" dir="ltr">
                    {sourceLabel}
                  </span>
                  <button
                    type="button"
                    onClick={() => void handleRefresh()}
                    disabled={refreshing}
                    title={pick(lang, 'تحديث التقويم الآن', 'Refresh calendar now')}
                    aria-label={pick(lang, 'تحديث التقويم الآن', 'Refresh calendar now')}
                    className="inline-flex items-center justify-center w-7 h-7 rounded-sm text-on-surface-variant hover:bg-surface-container-high hover:text-on-surface transition-colors disabled:opacity-50 cursor-pointer"
                  >
                    <Icon
                      name="refresh"
                      className={`text-label-lg ${refreshing ? 'animate-spin' : ''}`}
                    />
                  </button>
                </div>
              </div>

              {state?.calendarError ? (
                <div className="px-gutter-sm py-gutter-xs rounded-sm bg-error-container/30 border border-error text-error font-label text-label-sm break-words">
                  {state.calendarError}
                </div>
              ) : null}

              {events.length > 0 ? (
                <div className="flex flex-col gap-gutter-xs">
                  {events.map((ev) => (
                    <div
                      key={ev.id}
                      className="flex items-center justify-between gap-gutter-sm px-gutter-md py-gutter-xs rounded-sm bg-surface-container border border-outline"
                    >
                      <span
                        className={`font-body text-body-md truncate min-w-0 ${
                          ev.status === 'done' && !ev.allDay
                            ? 'text-on-surface-variant line-through'
                            : 'text-on-surface'
                        }`}
                        title={ev.title}
                      >
                        {ev.title}
                      </span>
                      <span
                        className={`font-mono text-mono-sm tabular-nums shrink-0 px-gutter-xs py-0.5 rounded-sm ${
                          ev.status === 'now'
                            ? 'bg-secondary-container text-on-secondary-container'
                            : ev.status === 'done'
                              ? 'text-on-surface-variant'
                              : 'text-primary'
                        }`}
                        dir="ltr"
                      >
                        {eventStatusLabel(ev, lang)}
                      </span>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="font-label text-label-sm text-on-surface-variant leading-relaxed">
                  {emptyScheduleHint}
                </p>
              )}

              <button
                type="button"
                onClick={handleOpenCalendar}
                className="inline-flex items-center justify-center gap-gutter-xs px-gutter-sm py-gutter-xs rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant font-label text-label-sm transition-colors cursor-pointer"
              >
                <Icon name="open_in_new" className="text-label-md" />
                <span>{pick(lang, 'فتح التقويم', 'Open Calendar')}</span>
              </button>
            </div>

            {/* Task checklist */}
            <div className="p-gutter-lg flex flex-col gap-gutter-sm">
              <div className="flex items-center justify-between gap-gutter-sm">
                <span className="font-label text-label-md text-on-surface-variant">
                  {pick(lang, 'قائمة المهام الهندسية', 'Task Checklist')}
                </span>
                <span className="font-mono text-mono-sm text-on-surface-variant tnum" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
                  {totalCount} {pick(lang, 'مهمة', 'tasks')}
                </span>
              </div>

              {tasks.length === 0 ? (
                <p className="font-label text-label-sm text-on-surface-variant py-gutter-sm">
                  {pick(lang, 'لا توجد مهام لهذا اليوم بعد.', 'No tasks for today yet.')}
                </p>
              ) : (
                <ul className="flex flex-col gap-gutter-sm">
                  {tasks.map((task) => {
                    const busy = pendingIds.includes(task.id);
                    return (
                      <li
                        key={task.id}
                        className="flex items-start justify-between gap-gutter-sm p-gutter-md rounded bg-surface-container-low border border-outline"
                      >
                        <label className="flex items-start gap-gutter-sm cursor-pointer flex-1 min-w-0">
                          <input
                            type="checkbox"
                            checked={task.done}
                            disabled={busy}
                            onChange={() => void toggleTask(task.id)}
                            className="mt-0.5 w-4 h-4 rounded-sm bg-surface-container border border-outline-variant shrink-0 cursor-pointer disabled:opacity-50"
                            style={{ accentColor: 'rgb(var(--color-primary))' }}
                            aria-label={task.title}
                          />
                          <div className="flex flex-col gap-gutter-xs min-w-0">
                            <span
                              className={`font-body text-body-md break-words ${
                                task.done
                                  ? 'text-on-surface-variant line-through'
                                  : 'text-on-surface'
                              }`}
                            >
                              {task.title}
                            </span>
                            <div className="flex items-center gap-gutter-sm flex-wrap">
                              <span className="font-label text-label-sm text-secondary">
                                {!task.project || task.project === GENERAL_PROJECT
                                  ? pick(lang, 'عام', 'General')
                                  : task.project}
                              </span>
                              {task.urgent ? (
                                <span className="font-label text-label-sm px-gutter-xs py-0.5 rounded-sm bg-surface-container-highest text-warning">
                                  {pick(lang, 'عاجل', 'Urgent')}
                                </span>
                              ) : null}
                              {task.source === 'google' ? (
                                <span
                                  className="font-mono text-mono-sm text-on-surface-variant"
                                  dir="ltr"
                                  title={pick(lang, 'مهمة مرتبطة بحساب Google', 'Linked to Google Tasks')}
                                >
                                  G
                                </span>
                              ) : null}
                            </div>
                          </div>
                        </label>
                        <button
                          type="button"
                          onClick={() => void deleteTask(task.id)}
                          disabled={busy}
                          aria-label={pick(lang, 'حذف المهمة', 'Delete task')}
                          className="p-gutter-xs rounded-sm text-on-surface-variant hover:text-error transition-colors disabled:opacity-50 cursor-pointer"
                        >
                          <Icon name="delete" className="text-label-lg" />
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          </div>
        </div>

        {/* Drawer footer */}
        <footer className="px-gutter-lg py-gutter-md border-t border-outline bg-surface-container-low flex items-center justify-between gap-gutter-sm shrink-0">
          <span className="font-mono text-mono-sm text-on-surface-variant" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
            {pick(lang, 'متزامن', 'Synced')}
          </span>
          <button
            type="button"
            onClick={() => void handleClear()}
            disabled={doneCount === 0 || clearing}
            className="px-gutter-sm py-gutter-xs rounded-sm bg-surface-container border border-outline text-on-surface-variant hover:text-on-surface hover:border-outline-variant font-label text-label-sm transition-colors duration-state-change disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
          >
            {pick(lang, 'مسح المكتمل', 'Clear completed')}
          </button>
        </footer>
      </aside>
    </>
  );
}
