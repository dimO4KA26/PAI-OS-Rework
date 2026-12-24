import { screenTime } from "../../data/todayDemo";

const METRICS = [
  { key: "tasks", label: "Задачи", dot: "bg-accent", bar: "bg-accent" },
  { key: "rhythm", label: "Ритм", dot: "bg-sage", bar: "bg-sage" },
  { key: "screen", label: "Экран", dot: "bg-sky", bar: "bg-sky" },
] as const;

export function MetricWidgets({
  doneTasks,
  totalTasks,
  doneHabits,
  totalHabits,
  onPlan,
  onHabits,
  onScreen,
}: {
  doneTasks: number;
  totalTasks: number;
  doneHabits: number;
  totalHabits: number;
  onPlan: () => void;
  onHabits: () => void;
  onScreen: () => void;
}) {
  const tasksPct = totalTasks > 0 ? Math.round((doneTasks / totalTasks) * 100) : 0;
  const habitsPct = totalHabits > 0 ? Math.round((doneHabits / totalHabits) * 100) : 0;
  const screenPct = Math.round(screenTime.progress * 100);

  const cells = [
    {
      metric: METRICS[0],
      value: `${tasksPct}%`,
      pct: tasksPct,
      caption: <span className="text-xs text-faint tabular-nums">{doneTasks} из {totalTasks}</span>,
      onClick: onPlan,
    },
    {
      metric: METRICS[1],
      value: `${habitsPct}%`,
      pct: habitsPct,
      caption: <span className="text-xs text-faint tabular-nums">{doneHabits} из {totalHabits}</span>,
      onClick: onHabits,
    },
    {
      metric: METRICS[2],
      value: screenTime.label,
      pct: screenPct,
      caption: <span className="text-xs text-sage">{screenTime.footnote}</span>,
      onClick: onScreen,
    },
  ];

  return (
    <section className="mt-4 rounded-2xl border border-line bg-surface p-3 overflow-hidden">
      <div className="grid grid-cols-3 divide-x divide-line">
        {cells.map(({ metric, value, pct, caption, onClick }) => (
          <button
            key={metric.key}
            type="button"
            onClick={onClick}
            className="flex flex-col items-start gap-1 px-2 text-left active:scale-[0.97] transition-transform"
          >
            <p className="flex items-center gap-1.5 text-xs text-muted">
              <span className={`h-1.5 w-1.5 rounded-full shrink-0 ${metric.dot}`} aria-hidden="true" />
              {metric.label}
            </p>
            <p className="text-lg font-semibold text-ink tabular-nums whitespace-nowrap">{value}</p>
            <div className="mt-1 h-[2px] w-full bg-line">
              <div className={`h-full ${metric.bar}`} style={{ width: `${pct}%` }} />
            </div>
            {caption}
          </button>
        ))}
      </div>
    </section>
  );
}
