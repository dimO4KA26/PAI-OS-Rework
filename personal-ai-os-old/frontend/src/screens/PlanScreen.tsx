import { useState } from "react";
import { Bell, ChevronRight, X } from "lucide-react";
import { formatTodayLabel } from "../lib/format";
import { TaskStatusButton } from "../components/today/TaskList";
import type { UITask } from "../lib/adapt";
import type { UIReminder } from "../lib/adapt";

export function PlanScreen({
  tasks,
  onToggleTask,
  reminders,
  onOpenTask,
  onCreateReminder,
}: {
  tasks: readonly UITask[];
  onToggleTask: (id: string) => void;
  reminders: readonly UIReminder[];
  onOpenTask: (task: UITask) => void;
  onCreateReminder: (title: string, when?: string) => void;
}) {
  const [selectedReminder, setSelectedReminder] = useState<UIReminder | null>(null);
  const [addReminderOpen, setAddReminderOpen] = useState(false);
  const [reminderTitle, setReminderTitle] = useState("");
  const [reminderAt, setReminderAt] = useState(() => { const date = new Date(Date.now() + 60 * 60 * 1000); date.setMinutes(date.getMinutes() - date.getTimezoneOffset()); return date.toISOString().slice(0, 16); });
  const [projectExpanded, setProjectExpanded] = useState(false);
  const overdueTasks = tasks.filter((t) => t.overdue);
  const todayTasks = tasks
    .filter((t) => !t.overdue)
    .sort((a, b) => a.dueLabel.localeCompare(b.dueLabel));
  const todayDone = todayTasks.filter((t) => t.status === "done").length;

  return (
    <div className="px-4 pt-4 pb-1">
      <header className="mb-4">
        <h1 className="text-xl font-semibold text-ink">План</h1>
        <p className="text-xs text-faint">
          {formatTodayLabel(new Date())}
        </p>
      </header>

      <div className="space-y-8">
        {overdueTasks.length > 0 && (
          <section>
            <div className="flex items-center justify-between mb-2">
              <h2 className="text-md font-semibold text-ink">
                Просрочено
              </h2>
              <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-clay/15 px-1.5 text-xs font-medium text-clay tabular-nums">
                {overdueTasks.length}
              </span>
            </div>
            <ul className="divide-y divide-line">
              {overdueTasks.map((task) => {
                const done = task.status === "done";
                return (
                  <li key={task.id} className="py-3">
                    <div className="flex items-center gap-3">
                      <TaskStatusButton task={task} onToggle={onToggleTask} />
                      <button
                        type="button"
                        className="flex min-w-0 flex-col gap-0.5 text-left"
                        onClick={() => onOpenTask(task)}
                      >
                        <div className="flex items-center gap-1.5">
                          <span
                            className={done
                              ? "text-sm font-medium line-through text-faint"
                              : "text-sm font-medium text-ink"}
                            title={task.title}
                          >
                            {task.title}
                          </span>
                        </div>
                        <div className="flex items-center gap-1 text-xs leading-none">
                          <span className="text-faint">{task.project}</span>
                          <span className="text-faint">·</span>
                          <span className="text-clay">{task.dueLabel}</span>
                        </div>
                      </button>
                    </div>
                  </li>
                );
              })}
            </ul>
          </section>
        )}

        <section>
          <div className="flex items-center justify-between mb-2">
            <h2 className="text-md font-semibold text-ink">Сегодня</h2>
            <span className="text-xs tabular-nums">
              <span className={todayDone > 0 ? "text-sage" : "text-faint"}>{todayDone}</span>
              <span className="text-faint"> из {todayTasks.length}</span>
            </span>
          </div>
          <ul className="divide-y divide-line">
            {todayTasks.map((task) => {
              const done = task.status === "done";
              return (
                <li key={task.id} className="py-3">
                  <div className="flex items-center gap-3">
                    <span
                      className={`w-10 shrink-0 text-xs tabular-nums text-right ${
                        done
                          ? "text-faint"
                          : task.status === "in_progress"
                            ? "text-accent font-medium"
                            : "text-muted"
                      }`}
                    >
                      {task.dueLabel}
                    </span>
                    <button
                      type="button"
                      className="flex-1 min-w-0 flex flex-col gap-0.5 text-left"
                      onClick={() => onOpenTask(task)}
                    >
                      <span
                        className={done
                          ? "text-sm font-medium line-through text-faint"
                          : "text-sm font-medium text-ink"}
                        title={task.title}
                      >
                        {task.title}
                      </span>
                      <span className="text-xs text-muted">
                        {task.project}
                      </span>
                    </button>
                    <TaskStatusButton task={task} onToggle={onToggleTask} />
                  </div>
                </li>
              );
            })}
          </ul>
        </section>

        <section>
          <div className="flex items-center justify-between mb-2">
            <h2 className="text-md font-semibold text-ink">
              Напоминания
            </h2>
            <button
              type="button"
              className="text-xs text-accent"
              onClick={() => setAddReminderOpen(true)}
            >
              Добавить
            </button>
          </div>
          <div className="divide-y divide-line">
            {reminders.map((r) => (
              <button
                key={r.id}
                type="button"
                className="w-full py-3 flex items-center gap-3 text-left active:scale-[0.985] transition-transform"
                onClick={() => setSelectedReminder(r)}
              >
                <Bell
                  size={16}
                  className="shrink-0 text-accent"
                />
                <div className="min-w-0 flex flex-col gap-0.5">
                  <span className="text-sm font-medium text-ink">
                    {r.title}
                  </span>
                  <span className={`text-xs text-muted`}>
                    {r.when}
                  </span>
                </div>
              </button>
            ))}
          </div>
        </section>

        <section>
          <div className="flex items-center justify-between mb-2">
            <h2 className="text-md font-semibold text-ink">Проекты</h2>
            <button
              type="button"
              className="flex items-center gap-1 text-xs text-accent"
              onClick={() => setProjectExpanded(value => !value)}
            >
              Все<ChevronRight size={12} className="shrink-0" />
            </button>
          </div>
          <ul className="divide-y divide-line">
            <li>
              <button
                type="button"
                className="w-full py-3 flex flex-col gap-2 text-left active:scale-[0.985] transition-transform"
                onClick={() => setProjectExpanded(value => !value)}
              >
                <div className="flex justify-between items-baseline">
                  <span className="text-sm font-medium text-ink">
                    Личное
                  </span>
                  <span className="text-xs text-muted tabular-nums">
                    {tasks.filter((t) => t.project === "Личное").length} задач
                  </span>
                </div>
                <div className="h-[2px] w-full bg-line overflow-hidden">
                  <div
                    className="h-full bg-accent"
                    style={{ width: `${Math.round((tasks.filter((t) => t.project === "Личное" && t.status === "done").length) / Math.max(1, tasks.filter((t) => t.project === "Личное").length) * 100)}%` }}
                  />
                </div>
              </button>
              {projectExpanded && <div className="pb-3 pl-3 text-xs text-muted">Проект «Личное» · {tasks.filter(t => t.project === "Личное" && t.status !== "done").length} задач в работе<ul className="mt-2 space-y-1">{tasks.filter(t => t.project === "Личное").map(task => <li key={task.id} className="flex justify-between gap-2"><span className="truncate">{task.title}</span><span>{task.status === "done" ? "Готово" : task.dueLabel}</span></li>)}</ul></div>}
            </li>
          </ul>
        </section>
      </div>

      <div style={{ height: `calc(112px + var(--safe-bottom))` }} />
      {selectedReminder && <div className="fixed inset-0 z-[75] flex items-end justify-center bg-black/55" onClick={() => setSelectedReminder(null)}><section role="dialog" aria-modal="true" aria-label="Напоминание" onClick={event => event.stopPropagation()} className="w-full max-w-[480px] rounded-t-[22px] border border-line bg-raised p-5 pb-[calc(24px+var(--safe-bottom))]"><div className="flex justify-between gap-3"><div><p className="text-xs text-faint">Напоминание</p><h2 className="mt-1 text-lg font-semibold text-ink">{selectedReminder.title}</h2></div><button type="button" aria-label="Закрыть" onClick={() => setSelectedReminder(null)} className="p-1.5 text-faint"><X size={20}/></button></div><p className="mt-3 text-sm text-muted">Запланировано: {selectedReminder.when}</p>{selectedReminder.taskTitle && <p className="mt-2 text-xs text-faint">Задача: {selectedReminder.taskTitle}</p>}<p className="mt-3 text-xs text-faint">Статус: {selectedReminder.status}</p></section></div>}
      {addReminderOpen && <div className="fixed inset-0 z-[75] flex items-end justify-center bg-black/55" onClick={() => setAddReminderOpen(false)}><section role="dialog" aria-modal="true" aria-label="Новое напоминание" onClick={event => event.stopPropagation()} className="w-full max-w-[480px] rounded-t-[22px] border border-line bg-raised p-5 pb-[calc(24px+var(--safe-bottom))]"><div className="mb-4 flex justify-between"><h2 className="text-lg font-semibold text-ink">Новое напоминание</h2><button type="button" aria-label="Закрыть" onClick={() => setAddReminderOpen(false)} className="p-1.5 text-faint"><X size={20}/></button></div><input value={reminderTitle} onChange={e => setReminderTitle(e.target.value)} placeholder="Что напомнить?" className="w-full rounded-xl border border-line bg-surface p-3 text-sm"/><label className="mt-3 block text-xs text-muted">Дата и время<input type="datetime-local" value={reminderAt} onChange={e => setReminderAt(e.target.value)} className="mt-1 w-full rounded-xl border border-line bg-surface p-3 text-sm text-ink"/></label><button type="button" disabled={!reminderTitle.trim()} onClick={() => { onCreateReminder(reminderTitle.trim(), new Date(reminderAt).toISOString()); setReminderTitle(""); setAddReminderOpen(false); }} className="mt-4 h-11 w-full rounded-xl bg-accent text-onaccent font-semibold disabled:opacity-40">Создать напоминание</button></section></div>}
    </div>
  );
}
