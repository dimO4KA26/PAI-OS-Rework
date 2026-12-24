import { ChevronRight, Check, Flame } from "lucide-react";
import { pluralRu } from "../../lib/format";
import { haptic } from "../../lib/telegram";
import type { Habit } from "../../data/todayDemo";

export function HabitsRow({
  habits,
  onToggle,
  onAll,
  doneCount,
  totalCount,
}: {
  habits: readonly Habit[];
  onToggle: (id: string) => void;
  onAll?: () => void;
  doneCount: number;
  totalCount: number;
}) {
  return (
    <section className="mt-8">
      <div className="flex items-center justify-between mb-2">
        <div className="flex items-center gap-1">
          <h2 className="text-md font-semibold text-ink">Привычки</h2>
          <span className="text-xs tabular-nums">
            <span className={doneCount > 0 ? "text-sage" : "text-faint"}>{doneCount}</span>
            <span className="text-faint"> из {totalCount}</span>
          </span>
        </div>
        <button
          type="button"
          className="flex items-center gap-1 text-xs text-accent"
          onClick={() => {
            haptic("selection");
            onAll?.();
          }}
          aria-label="Все привычки"
        >
          Все<ChevronRight size={12} className="shrink-0" />
        </button>
      </div>
      <div className="grid grid-cols-2 gap-3">
        {habits.map((habit) => {
          const isDone = habit.done;
          return (
            <button
              key={habit.id}
              type="button"
              aria-pressed={isDone}
              className={`rounded-2xl border ${isDone ? "border-sage/45" : "border-line"} bg-surface p-4 active:scale-[0.97] transition-transform flex flex-col gap-3`}
              onClick={() => onToggle(habit.id)}
            >
              <div className="flex items-center justify-between">
                <div className="flex shrink-0 items-center justify-center h-8 w-8 rounded-xl">
                  <habit.Icon
                    size={18}
                    className={isDone ? "text-sage" : "text-muted"}
                  />
                </div>
                <div className={`h-6 w-6 rounded-full flex items-center justify-center ${isDone ? "bg-sage" : "border border-muted/40 bg-transparent"}`}>
                  {isDone && <Check size={12} strokeWidth={2.5} className="text-base" />}
                </div>
              </div>
              <h3 className="text-sm font-medium text-ink line-clamp-1">
                {habit.title}
              </h3>
              <p className="flex items-center gap-1 text-xs text-faint">
                <Flame size={12} className="shrink-0" />
                {habit.streak} {pluralRu(habit.streak, "день", "дня", "дней")}
              </p>
            </button>
          );
        })}
      </div>
    </section>
  );
}
