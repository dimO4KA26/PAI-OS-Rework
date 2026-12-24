import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { Check, Flame, ListChecks, NotebookPen, Plus, Trash2, X } from "lucide-react";
import { formatDateTimeLabel, pluralRu } from "../lib/format";
import { haptic } from "../lib/telegram";
import type { Habit } from "../data/todayDemo";
import type { HabitNote } from "../lib/useDemoState";

export function HabitDetailSheet({
  habit,
  notes,
  onClose,
  onToggle,
  onAddNote,
  onDeleteNote,
  parts,
  onChangeParts,
}: {
  habit: Habit | null;
  notes: readonly HabitNote[];
  parts: readonly string[];
  onChangeParts: (habitId: string, parts: string[]) => void;
  onClose: () => void;
  onToggle: (id: string) => void;
  onAddNote: (habitId: string, text: string) => void;
  onDeleteNote: (habitId: string, noteId: string) => void;
}) {
  const [draft, setDraft] = useState("");
  const [partDraft, setPartDraft] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const prevOverflowRef = useRef<string | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const open = habit !== null;

  useEffect(() => {
    if (!open) return undefined;
    prevOverflowRef.current = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    setDraft("");
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onCloseRef.current();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      if (prevOverflowRef.current !== null) {
        document.body.style.overflow = prevOverflowRef.current;
      } else {
        document.body.style.overflow = "";
      }
      prevOverflowRef.current = null;
    };
  }, [open, habit?.id]);

  const addPart = () => {
    const text = partDraft.trim();
    if (!habit || !text) return;
    onChangeParts(habit.id, [...parts, text]);
    setPartDraft("");
    haptic("light");
  };

  const saveNote = () => {
    if (!habit || !draft.trim()) return;
    onAddNote(habit.id, draft);
    setDraft("");
    textareaRef.current?.focus();
    haptic("light");
  };

  return (
    <AnimatePresence>
      {habit && (
        <>
          <motion.div
            key="habit-backdrop"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            className="fixed inset-0 z-50 bg-black/50"
            onClick={onClose}
          />
          <motion.div
            key="habit-panel"
            role="dialog"
            aria-modal="true"
            aria-label={`Привычка «${habit.title}»`}
            initial={{ y: "100%" }}
            animate={{ y: 0 }}
            exit={{ y: "100%", transition: { duration: 0.2 } }}
            transition={{ type: "spring", stiffness: 300, damping: 32 }}
            className="z-[60] fixed inset-x-0 bottom-0 mx-auto w-full max-w-[480px] max-h-[88dvh] overflow-y-auto rounded-t-[20px] border border-line bg-raised sheet-safe p-4"
          >
            <div className="mx-auto w-10 h-1 rounded-full bg-line mb-4" aria-hidden="true" />

            <div className="flex items-start justify-between gap-3 px-1">
              <div className="flex min-w-0 items-center gap-3">
                <span
                  className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ${
                    habit.done ? "bg-sage/12 text-sage" : "bg-accent/12 text-accent"
                  }`}
                >
                  <habit.Icon size={20} />
                </span>
                <div className="min-w-0">
                  <h2 className="text-md font-semibold text-ink truncate">{habit.title}</h2>
                  <p className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted leading-snug">
                    <span className="inline-flex items-center gap-1 whitespace-nowrap">
                      <Flame size={12} className="shrink-0 text-accent" />
                      {habit.streak} {pluralRu(habit.streak, "день", "дня", "дней")} подряд
                    </span>
                    <span
                      className={`inline-flex items-center gap-1 whitespace-nowrap ${
                        habit.done ? "text-sage" : "text-faint"
                      }`}
                    >
                      <span
                        className={`h-1 w-1 rounded-full ${habit.done ? "bg-sage" : "bg-faint"}`}
                        aria-hidden="true"
                      />
                      {habit.done ? "выполнено сегодня" : "не отмечено"}
                    </span>
                  </p>
                </div>
              </div>
              <button
                type="button"
                aria-label="Закрыть привычку"
                onClick={onClose}
                className="shrink-0 p-1.5 text-faint hover:text-ink transition-colors"
              >
                <X size={20} strokeWidth={1.6} />
              </button>
            </div>

            <button
              type="button"
              aria-pressed={habit.done}
              onClick={() => {
                onToggle(habit.id);
                haptic("light");
              }}
              className={`mt-4 w-full h-12 px-3 rounded-xl border flex items-center justify-center gap-2 text-sm font-medium active:scale-[0.985] transition-transform ${
                habit.done
                  ? "border-sage/45 bg-sage/12 text-sage"
                  : "border-accent/35 bg-accent/10 text-accent"
              }`}
            >
              <Check size={16} strokeWidth={2.5} className="shrink-0" />
              {habit.done ? "Снять отметку" : "Отметить сегодня"}
            </button>

            <div className="mt-6">
              <div className="flex items-center justify-between mb-2 px-1">
                <h3 className="flex items-center gap-1.5 text-sm font-semibold text-ink">
                  <ListChecks size={15} className="text-accent" />
                  Из чего состоит привычка
                </h3>
                <span className="text-xs tabular-nums text-faint">{parts.length}</span>
              </div>
              <div className="rounded-2xl border border-line bg-surface p-3">
                <div className="flex gap-2">
                  <input value={partDraft} onChange={e => setPartDraft(e.target.value)} onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); addPart(); } }} placeholder="Например: 3 подхода по 10 приседаний" aria-label="Добавить шаг привычки" className="min-w-0 flex-1 rounded-xl border border-line bg-base px-3 py-2.5 text-sm" />
                  <button type="button" disabled={!partDraft.trim()} onClick={addPart} aria-label="Добавить пункт" className="h-10 w-10 shrink-0 rounded-xl bg-accent text-onaccent flex items-center justify-center disabled:opacity-35"><Plus size={18} /></button>
                </div>
                {parts.length ? <ul className="mt-3 space-y-2">{parts.map((part, index) => <li key={`${index}-${part}`} className="flex items-start gap-2 rounded-lg bg-raised p-2.5"><span className="mt-0.5 text-xs text-accent">{index + 1}.</span><span className="min-w-0 flex-1 text-sm text-ink break-words">{part}</span><button type="button" aria-label={`Удалить пункт ${part}`} onClick={() => onChangeParts(habit.id, parts.filter((_, i) => i !== index))} className="text-faint hover:text-clay"><Trash2 size={14} /></button></li>)}</ul> : <p className="mt-3 text-xs text-faint">Добавьте шаги, из которых состоит эта привычка.</p>}
                <p className="mt-2 text-[11px] text-faint">Сохраняется на этом устройстве</p>
              </div>
            </div>

            <div className="mt-6">
              <div className="flex items-center justify-between mb-2 px-1">
                <h3 className="flex items-center gap-1.5 text-sm font-semibold text-ink">
                  <NotebookPen size={15} className="text-accent" />
                  Заметки
                </h3>
                <span className="text-xs tabular-nums text-faint">
                  {notes.length > 0 ? notes.length : "пока нет"}
                </span>
              </div>

              <div className="rounded-2xl border border-line bg-surface p-3">
                <textarea
                  ref={textareaRef}
                  rows={3}
                  value={draft}
                  onChange={(event) => setDraft(event.target.value)}
                  placeholder="Как прошло? Что помогло, что мешало, что изменить завтра…"
                  aria-label={`Заметка о привычке «${habit.title}»`}
                  className="w-full rounded-xl border border-line bg-base p-3 text-sm text-ink no-scrollbar"
                />
                <div className="mt-2 flex items-center justify-between gap-3">
                  <span className="text-xs text-faint">Сохраняется на этом устройстве</span>
                  <button
                    type="button"
                    disabled={!draft.trim()}
                    onClick={saveNote}
                    className="shrink-0 h-10 px-4 rounded-xl bg-accent text-onaccent text-sm font-semibold active:scale-[0.97] transition-transform disabled:opacity-35 disabled:pointer-events-none"
                  >
                    Сохранить
                  </button>
                </div>
              </div>

              <div className="mt-3 space-y-2">
                {notes.length === 0 ? (
                  <p className="px-1 text-xs text-faint leading-relaxed">
                    Пока нет заметок. Опишите, как проходит привычка, что помогает
                    держаться и что стоит изменить.
                  </p>
                ) : (
                  notes.map((note) => (
                    <div
                      key={note.id}
                      className="rounded-xl border border-line bg-surface p-3"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <span className="text-xs text-faint tabular-nums">
                          {formatDateTimeLabel(note.createdAt)}
                        </span>
                        <button
                          type="button"
                          aria-label={`Удалить заметку от ${formatDateTimeLabel(note.createdAt)}`}
                          onClick={() => {
                            onDeleteNote(habit.id, note.id);
                            haptic("light");
                          }}
                          className="shrink-0 -m-1 p-1 text-faint hover:text-clay transition-colors"
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                      <p className="mt-1 text-sm text-ink whitespace-pre-wrap break-words">
                        {note.text}
                      </p>
                    </div>
                  ))
                )}
              </div>
            </div>

            <div className="h-6" />
          </motion.div>
        </>
      )}
    </AnimatePresence>
  );
}
