import { useEffect, useState } from "react";
import { ChevronRight, Dumbbell } from "lucide-react";
import { haptic } from "../../lib/telegram";
import {
  getWorkoutStartedAt,
  workoutElapsedSeconds,
} from "../../data/workoutDemo";
import { workout } from "../../data/todayDemo";
import { formatClock } from "../../lib/format";

export function WorkoutBanner({ onClick }: { onClick: () => void }) {
  const [elapsed, setElapsed] = useState(() =>
    workoutElapsedSeconds(getWorkoutStartedAt()),
  );

  useEffect(() => {
    const startedAt = getWorkoutStartedAt();
    const id = setInterval(() => {
      setElapsed(workoutElapsedSeconds(startedAt));
    }, 1000);
    return () => clearInterval(id);
  }, []);

  return (
    <button
      type="button"
      onClick={() => {
        onClick();
        haptic("light");
      }}
      aria-label={`Открыть тренировку «${workout.title}»`}
      className="w-full flex items-center text-left rounded-2xl border border-accent/35 bg-raised relative overflow-hidden pl-4 pr-3 py-3.5 active:scale-[0.98] transition-transform"
    >
      <span className="flex shrink-0 items-center justify-center h-11 w-11 rounded-xl bg-accent/15 text-accent">
        <Dumbbell size={20} />
      </span>
      <span className="ml-3 min-w-0 flex-1">
        <span className="block text-sm font-semibold text-ink truncate">
          {workout.title}
        </span>
        <span className="mt-0.5 flex items-start gap-1.5 text-xs text-muted">
          <span
            className="mt-[5px] h-1.5 w-1.5 rounded-full bg-accent shrink-0"
            aria-hidden="true"
          />
          <span className="leading-snug">
            идёт сейчас · <span className="whitespace-nowrap">ИИ-разбор</span>
          </span>
        </span>
      </span>
      <span className="ml-2 text-md font-semibold text-accent tabular-nums whitespace-nowrap">
        {formatClock(elapsed)}
      </span>
      <ChevronRight
        size={16}
        className="ml-1 shrink-0 text-faint hidden min-[380px]:block"
      />
    </button>
  );
}
