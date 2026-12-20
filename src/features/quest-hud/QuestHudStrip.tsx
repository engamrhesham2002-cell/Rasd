// 1D. Compact Daily Quest HUD strip inside the top chrome (Stitch 1D):
// `⚡ مهام اليوم [done/total]`, inline quick check-off tasks, live calendar
// ticker (`🔴 جاري الآن` / `📅 التالي HH:MM`), offline badge and drawer trigger.

import { useEffect, useMemo, useState } from 'react';
import { pick } from '../../lib/i18n';
import type { Lang, QuestCalendarEvent } from '../../lib/types';
import { useAppStore } from '../../stores/app';
import { useQuestStore } from '../../stores/questStore';
import { Icon } from '../../components/Icon';

const MAX_INLINE_TASKS = 4;

function useNowSeconds(): number {
  const [now, setNow] = useState(() => Math.floor(Date.now() / 1000));
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Math.floor(Date.now() / 1000)), 30_000);
    return () => window.clearInterval(timer);
  }, []);
  return now;
}

interface TickerInfo {
  text: string;
  current: boolean;
  title: string;
}

function buildTicker(events: QuestCalendarEvent[], now: number, lang: Lang): TickerInfo | null {
  if (events.length === 0) return null;
  const current = events.find((e) => e.startsAt <= now && now < e.endsAt);
  if (current) {
    return {
      text: pick(lang, '🔴 جاري الآن', '🔴 Now'),
      current: true,
      title: current.title,
    };
  }
  const upcoming = events
    .filter((e) => e.startsAt > now)
    .sort((a, b) => a.startsAt - b.startsAt)[0];
  if (upcoming) {
    return {
      text: pick(lang, `📅 التالي ${upcoming.startTime}`, `📅 Next ${upcoming.startTime}`),
      current: false,
      title: upcoming.title,
    };
  }
  const allDay = events.find((e) => e.allDay);
  if (allDay) {
    return {
      text: pick(lang, '📅 اليوم', '📅 Today'),
      current: false,
      title: allDay.title,
    };
  }
  return null;
}

export function QuestHudStrip() {
  const lang = useAppStore((s) => s.lang);
  const state = useQuestStore((s) => s.state);
  const pendingIds = useQuestStore((s) => s.pendingIds);
  const drawerOpen = useQuestStore((s) => s.drawerOpen);
  const toggleTask = useQuestStore((s) => s.toggleTask);
  const openDrawer = useQuestStore((s) => s.openDrawer);
  const now = useNowSeconds();

  const ticker = useMemo(
    () => buildTicker(state?.calendar ?? [], now, lang),
    [state?.calendar, now, lang],
  );

  const tasks = state?.tasks ?? [];
  const doneCount = state?.doneCount ?? 0;
  const totalCount = state?.totalCount ?? 0;
  const visibleTasks = tasks.slice(0, MAX_INLINE_TASKS);
  const hiddenCount = Math.max(0, tasks.length - visibleTasks.length);

  return (
    <div
      className="flex flex-wrap items-center justify-between gap-gutter-md px-gutter-lg py-gutter-xs bg-surface border-t border-outline text-on-surface"
      data-quest-hud="true"
    >
      <div className="flex items-center gap-gutter-md flex-wrap min-w-0">
        <div className="inline-flex items-center gap-gutter-xs shrink-0">
          <Icon name="bolt" className="text-label-lg text-secondary" />
          <span className="font-label text-label-sm text-secondary">
            {pick(lang, 'مهام اليوم', "Today's quests")}
          </span>
          <span className="font-mono text-mono-sm text-on-surface-variant tnum" dir="ltr">
            [{doneCount}/{totalCount}]
          </span>
        </div>

        <div className="w-px h-3.5 bg-outline shrink-0" aria-hidden="true" />

        <div className="flex items-center gap-gutter-md flex-wrap min-w-0">
          {visibleTasks.length === 0 ? (
            <span className="font-label text-label-sm text-on-surface-variant">
              {pick(lang, 'لا توجد مهام اليوم بعد — أضف أول مهمة', 'No quests yet today — add your first task')}
            </span>
          ) : (
            visibleTasks.map((task) => {
              const busy = pendingIds.includes(task.id);
              return (
                <label
                  key={task.id}
                  className="inline-flex items-center gap-gutter-xs cursor-pointer group max-w-[260px]"
                  title={task.urgent ? `${task.title} · ${pick(lang, 'عاجل', 'Urgent')}` : task.title}
                >
                  <input
                    type="checkbox"
                    checked={task.done}
                    disabled={busy}
                    onChange={() => void toggleTask(task.id)}
                    className="w-3.5 h-3.5 rounded-sm bg-surface-container border border-outline-variant shrink-0 cursor-pointer disabled:opacity-50"
                    style={{ accentColor: 'rgb(var(--color-primary))' }}
                    aria-label={task.title}
                  />
                  <span
                    className={`font-label text-label-sm truncate transition-colors ${
                      task.done
                        ? 'text-on-surface-variant line-through'
                        : 'text-on-surface group-hover:text-primary'
                    }`}
                  >
                    {task.title}
                  </span>
                  {task.urgent && !task.done ? (
                    <span className="font-label text-label-sm text-warning shrink-0" aria-hidden="true">
                      !
                    </span>
                  ) : null}
                </label>
              );
            })
          )}
          {hiddenCount > 0 ? (
            <button
              type="button"
              onClick={openDrawer}
              className="font-mono text-mono-sm text-secondary hover:text-primary transition-colors cursor-pointer shrink-0"
              title={pick(lang, 'عرض كل المهام', 'Show all tasks')}
            >
              +{hiddenCount}
            </button>
          ) : null}
        </div>

        {ticker ? (
          <>
            <div className="w-px h-3.5 bg-outline shrink-0" aria-hidden="true" />
            <span
              className={`font-label text-label-sm whitespace-nowrap truncate max-w-[260px] ${
                ticker.current ? 'text-error' : 'text-on-surface-variant'
              }`}
              title={ticker.title}
              data-calendar-ticker={ticker.current ? 'now' : 'next'}
            >
              {ticker.text}
            </span>
          </>
        ) : null}
      </div>

      <div className="flex items-center gap-gutter-sm shrink-0">
        <button
          type="button"
          onClick={openDrawer}
          aria-expanded={drawerOpen}
          aria-label={pick(lang, 'إدارة المهام', 'Manage tasks')}
          className="inline-flex items-center gap-gutter-xs px-gutter-sm py-0.5 rounded-sm bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high hover:border-outline-variant transition-colors duration-state-change cursor-pointer"
        >
          <Icon name="dock_to_right" className="text-label-lg text-secondary" />
          <span className="font-label text-label-sm">{pick(lang, 'إدارة المهام', 'Manage Tasks')}</span>
        </button>
      </div>
    </div>
  );
}
