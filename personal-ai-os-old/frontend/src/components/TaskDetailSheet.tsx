import { Check, Clock3, X } from "lucide-react";
import type { UITask } from "../lib/adapt";

export function TaskDetailSheet({ task, onClose, onToggle }: { task: UITask | null; onClose: () => void; onToggle: (id: string) => void }) {
  if (!task) return null;
  const done = task.status === "done";
  return <div className="fixed inset-0 z-[75] flex items-end justify-center bg-black/55" onClick={onClose}>
    <section role="dialog" aria-modal="true" aria-label={`Задача «${task.title}»`} onClick={event => event.stopPropagation()} className="w-full max-w-[480px] max-h-[85dvh] overflow-y-auto rounded-t-[22px] border border-line bg-raised p-5 pb-[calc(24px+var(--safe-bottom))]">
      <div className="mb-4 flex items-start justify-between gap-3"><div><p className="text-xs text-faint">{task.project}</p><h2 className="mt-1 text-lg font-semibold text-ink">{task.title}</h2></div><button type="button" aria-label="Закрыть" onClick={onClose} className="p-1.5 text-faint"><X size={20}/></button></div>
      <div className="flex items-center gap-2 rounded-xl border border-line bg-surface p-3 text-sm text-muted"><Clock3 size={16} className="text-accent"/><span>{task.dueLabel}</span>{task.overdue && <span className="text-clay">· просрочена</span>}</div>
      {task.description ? <p className="mt-4 whitespace-pre-wrap break-words text-sm leading-relaxed text-ink">{task.description}</p> : <p className="mt-4 text-sm text-faint">Описание не добавлено.</p>}
      <button type="button" aria-pressed={done} onClick={() => { onToggle(task.id); onClose(); }} className={`mt-5 flex h-12 w-full items-center justify-center gap-2 rounded-xl border text-sm font-semibold ${done ? "border-line text-muted" : "border-sage/40 bg-sage/10 text-sage"}`}><Check size={17}/>{done ? "Вернуть в работу" : "Отметить выполненной"}</button>
    </section>
  </div>;
}
