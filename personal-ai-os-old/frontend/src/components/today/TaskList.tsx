import { AnimatePresence, motion } from "motion/react";
import { Check, CheckCircle2, Clock } from "lucide-react";
import type { UITask } from "../../lib/adapt";

function taskTextClass(done: boolean): string {
  return done
    ? "text-sm font-medium line-through text-faint"
    : "text-sm font-medium text-ink";
}

export function TaskStatusButton({ task, onToggle }: { task: UITask; onToggle: (id: string) => void }) {
  const done = task.status === "done";

  return (
    <button
      type="button"
      aria-pressed={done}
      className="h-[44px] w-[44px] shrink-0 rounded-full flex items-center justify-center active:scale-[0.95] transition-transform"
      onClick={() => onToggle(task.id)}
    >
      {task.status === "todo" && (
        <div className="h-5 w-5 rounded-full border-[1.5px] border-white/25" />
      )}
      {task.status === "in_progress" && (
        <svg className="h-5 w-5" viewBox="0 0 24 24" fill="none">
          <circle cx="12" cy="12" r="9.5" stroke="currentColor" strokeWidth="2.5" opacity={0.12} />
          <path
            stroke="currentColor"
            strokeWidth="2.5"
            strokeLinecap="round"
            d="M12 2.5A9.5 9.5 0 1 1 9.06 21.04"
            className="text-accent"
          />
        </svg>
      )}
      {task.status === "done" && (
        <AnimatePresence>
          <motion.div
            key="check"
            initial={{ scale: 0, opacity: 0 }}
            animate={{ scale: 1, opacity: 1 }}
            exit={{ scale: 0, opacity: 0 }}
            transition={{ duration: 0.18 }}
            className="h-5 w-5 rounded-full bg-sage flex items-center justify-center"
          >
            <Check size={13} strokeWidth={3} className="text-base" />
          </motion.div>
        </AnimatePresence>
      )}
    </button>
  );
}

export function TaskList({
  tasks,
  onToggle,
  onTaskClick,
}: {
  tasks: readonly UITask[];
  onToggle: (id: string) => void;
  onTaskClick: (task: UITask) => void;
}) {
  if (tasks.length === 0) {
    return (
      <div className="py-12 text-center">
        <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-raised mx-auto mb-3">
          <CheckCircle2 size={22} className="text-muted" />
        </div>
        <h3 className="text-md font-semibold text-ink">На сегодня всё</h3>
        <p className="text-xs text-muted">Все задачи выполнены.</p>
      </div>
    );
  }

  return (
    <ul className="divide-y divide-line">
      {tasks.map((task) => {
        const done = task.status === "done";
        const color =
          task.projectTone === "sky"
            ? "#8b9aa6"
            : task.projectTone === "mint"
              ? "#8fa98c"
              : task.projectTone === "accent"
                ? "#b9a98f"
                : task.projectTone === "coral"
                  ? "#c98270"
                  : "#c7b08b";
        const isOverdue = task.overdue && !done;
        return (
          <li key={task.id} className="py-3">
            <div className="flex items-start gap-3">
              <TaskStatusButton task={task} onToggle={onToggle} />
              <button
                type="button"
                className="flex min-w-0 flex-col gap-0.5"
                onClick={() => onTaskClick(task)}
                aria-label={`Детали задачи «${task.title}»`}
              >
                <div className="flex items-center gap-1.5">
                  <span className={taskTextClass(done)} title={task.title}>
                    {task.title}
                  </span>
                  {isOverdue && <Clock size={12} className="text-clay shrink-0" />}
                </div>
                <div className="flex items-center gap-1 text-xs leading-none">
                  {isOverdue ? (
                    <>
                      <span className="text-faint">{task.project}</span>
                      <span className="text-faint">·</span>
                      <span className="text-clay">{task.dueLabel}</span>
                    </>
                  ) : (
                    <>
                      <span
                        className="h-2 w-2 rounded-full shrink-0"
                        style={{ backgroundColor: color }}
                      />
                      <span className="text-xs text-muted">{task.project}</span>
                      <span className="text-xs text-muted">·</span>
                      <span className="text-xs text-muted">{task.dueLabel}</span>
                    </>
                  )}
                </div>
              </button>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
