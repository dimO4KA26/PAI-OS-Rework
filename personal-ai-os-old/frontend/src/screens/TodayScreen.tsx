import { ChevronRight } from "lucide-react";
import { buildDaySummary } from "../lib/summary";
import { SummaryCard } from "../components/today/SummaryCard";
import { MetricWidgets } from "../components/today/MetricWidgets";
import { TaskList } from "../components/today/TaskList";
import { HabitsRow } from "../components/today/HabitsRow";
import { WorkoutBanner } from "../components/today/WorkoutBanner";
import type { Habit } from "../data/todayDemo";
import type { UITask } from "../lib/adapt";
import type { TabId } from "../components/BottomNav";

export function TodayScreen({
  tasks,
  habits,
  onToggleTask,
  onToggleHabit,
  onNavigate,
  onOpenWorkout,
  onOpenTask,
}: {
  tasks: readonly UITask[];
  habits: readonly Habit[];
  onToggleTask: (id: string) => void;
  onToggleHabit: (id: string) => void;
  onNavigate: (tab: TabId) => void;
  onOpenWorkout: () => void;
  onOpenTask: (task: UITask) => void;
}) {
  const summary = buildDaySummary(
    tasks.map((t) => ({ ...t, status: t.status as "todo" | "in_progress" | "done" })),
    habits,
  );
  const doneTasks = tasks.filter((t) => t.status === "done").length;
  const doneHabits = habits.filter((h) => h.done).length;

  return (
    <div className="px-4 pt-4 pb-1">
      <div className="mb-5">
        <WorkoutBanner onClick={onOpenWorkout} />
      </div>

      <section>
        <div className="flex items-center justify-between mb-2">
          <h2 className="text-md font-semibold text-ink">
            Задачи на сегодня
          </h2>
          <button
            type="button"
            className="flex items-center gap-1 text-xs text-accent"
            onClick={() => onNavigate("plan")}
            aria-label="Все задачи"
          >
            Все<ChevronRight size={12} className="shrink-0" />
          </button>
        </div>
        <TaskList
          tasks={tasks}
          onToggle={onToggleTask}
          onTaskClick={onOpenTask}
        />
      </section>

      <MetricWidgets
        doneTasks={doneTasks}
        totalTasks={tasks.length}
        doneHabits={doneHabits}
        totalHabits={habits.length}
        onPlan={() => onNavigate("plan")}
        onHabits={() => onNavigate("progress")}
        onScreen={() => onNavigate("progress")}
      />

      <HabitsRow
        habits={habits}
        onToggle={onToggleHabit}
        doneCount={doneHabits}
        totalCount={habits.length}
        onAll={() => onNavigate("progress")}
      />

      <SummaryCard summary={summary} />

      <p className="pt-6 pb-2 text-center text-[10px] text-faint" data-testid="app-version">Screen Time Demo · 2026.12.22</p>
      <div style={{ height: `calc(112px + var(--safe-bottom))` }} />
    </div>
  );
}
