import { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  ArrowUp,
  X,
  Mic,
  Image,
  Link2,
  SquareCheck,
  Bell,
  Layers,
  Flame,
  Dumbbell,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { getWebApp } from "../lib/telegram";
import type { Notify } from "./Toast";

type SheetIcon = LucideIcon;

const QUICK_TILES: ReadonlyArray<{
  readonly label: string;
  readonly Icon: SheetIcon;
  readonly action: "task" | "entry" | "reminder" | "habit" | "workout";
}> = [
  { label: "Голос", Icon: Mic, action: "entry" },
  { label: "Фото", Icon: Image, action: "entry" },
  { label: "Ссылка", Icon: Link2, action: "entry" },
];

const CREATE_ACTIONS: ReadonlyArray<{
  readonly label: string;
  readonly Icon: SheetIcon;
  readonly action: "task" | "reminder" | "entry" | "habit" | "workout";
}> = [
  { label: "Задачу", Icon: SquareCheck, action: "task" },
  { label: "Напоминание", Icon: Bell, action: "reminder" },
  { label: "Карточку", Icon: Layers, action: "entry" },
  { label: "Привычку", Icon: Flame, action: "habit" },
  { label: "Тренировку", Icon: Dumbbell, action: "workout" },
];

type CreateActionHandlers = {
  onCreateTask: (title: string, description?: string, dueAt?: string | null) => void;
  onCreateEntry: (title: string, type?: string, description?: string | null) => void;
  onCreateReminder?: (title: string, when?: string) => void;
  onCreateHabit?: (title: string) => void;
  onOpenWorkout?: () => void;
};

export function CaptureSheet({
  open,
  onClose,
  notify,
  initData,
  handlers,
}: {
  open: boolean;
  onClose: () => void;
  notify: Notify;
  initData?: string;
  handlers: CreateActionHandlers;
}) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const [text, setText] = useState("");
  const backButtonRef = useRef<(() => void) | null>(null);
  const prevOverflowRef = useRef<string | null>(null);

  const { onCreateEntry } = handlers;

  useEffect(() => {
    if (!open) return undefined;
    prevOverflowRef.current = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    try {
      getWebApp()?.BackButton?.show?.();
    } catch {
      // ignored
    }
    const onBack = () => onClose();
    try {
      getWebApp()?.BackButton?.onClick?.(onBack);
      backButtonRef.current = onBack;
    } catch {
      // ignored
    }
    const focusTimer = setTimeout(() => {
      textareaRef.current?.focus();
    }, 250);
    return () => {
      clearTimeout(focusTimer);
      if (prevOverflowRef.current !== null) {
        document.body.style.overflow = prevOverflowRef.current;
      } else {
        document.body.style.overflow = "";
      }
      try {
        getWebApp()?.BackButton?.hide?.();
      } catch {
        // ignored
      }
      try {
        getWebApp()?.BackButton?.offClick?.(backButtonRef.current ?? undefined);
      } catch {
        // ignored
      }
      backButtonRef.current = null;
      prevOverflowRef.current = null;
    };
  }, [open, onClose]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const sendCapture = useCallback(() => {
    if (!text.trim()) return;
    onClose();
    // По умолчанию сохраняем как запись (Note)
    if (initData) {
      // createEntry is async; fire-and-forget with toast
      onCreateEntry(text.trim(), "Note", text.trim());
    }
    setText("");
    notify("Захват сохранён");
  }, [text, onClose, initData, onCreateEntry, notify]);

  const handleKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        sendCapture();
      }
    },
    [sendCapture],
  );

  const closeWithAction = useCallback(
    (action: string) => {
      onClose();
      notify(action);
    },
    [onClose, notify],
  );

  return (
    <>
      <AnimatePresence>
        {open && (
          <>
            <motion.div
              key="backdrop"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.2 }}
              className="fixed inset-0 z-50 bg-black/40"
              onClick={onClose}
            />
            <motion.div
              key="panel"
              initial={{ y: "100%" }}
              animate={{ y: 0 }}
              transition={{ type: "spring", stiffness: 300, damping: 32 }}
              exit={{ y: "100%", transition: { duration: 0.2 } }}
              className="z-[60] fixed inset-x-0 bottom-0 mx-auto w-full max-w-[480px] max-h-[90dvh] overflow-y-auto rounded-t-[20px] border border-line bg-raised sheet-safe p-4"
            >
              <div className="mx-auto w-10 h-1 rounded-full bg-line mb-3" aria-hidden="true" />
              <div className="flex items-center justify-between px-4 pb-2">
                <span className="text-md font-semibold text-ink">
                  Что сохранить?
                </span>
                <button
                  type="button"
                  aria-label="Закрыть"
                  onClick={onClose}
                  className="shrink-0 p-1.5 text-faint hover:text-ink transition-colors"
                >
                  <X size={20} strokeWidth={1.6} />
                </button>
              </div>
              <div className="px-4 relative">
                <textarea
                  ref={textareaRef}
                  rows={2}
                  value={text}
                  onChange={(event) => setText(event.target.value)}
                  onKeyDown={handleKeyDown}
                  placeholder="Напишите мысль, задачу или вставьте ссылку…"
                  className="w-full rounded-xl border border-line bg-surface p-3.5 pr-[44px] text-md no-scrollbar"
                />
                <button
                  type="button"
                  disabled={!text.trim()}
                  aria-label="Отправить"
                  onClick={sendCapture}
                  className="absolute right-3 top-[50%] -translate-y-[50%] shrink-0 w-[38px] h-[38px] rounded-full bg-accent flex items-center justify-center text-onaccent active:scale-[0.95] transition-transform disabled:opacity-30 disabled:pointer-events-none z-10"
                >
                  <ArrowUp size={18} strokeWidth={2} className="text-base" />
                </button>
              </div>
              <div className="mt-4 px-4">
                <p className="text-[12px] text-faint mb-2">Быстрое сохранение</p>
                <div className="grid grid-cols-3 gap-2.5">
                  {QUICK_TILES.map((tile) => (
                    <button
                      key={tile.label}
                      type="button"
                      className="flex flex-col items-center justify-center gap-1 rounded-xl p-2 border border-line bg-surface text-[12px] text-muted active:scale-[0.95] transition-transform"
                      onClick={() => closeWithAction(`Сохранить ${tile.label.toLowerCase()}`)}
                    >
                      <tile.Icon size={18} strokeWidth={1.6} />
                      <span>{tile.label}</span>
                    </button>
                  ))}
                </div>
              </div>
              <div className="mt-6 px-4">
                <p className="text-[12px] text-faint mb-2">Создать вручную</p>
                <div className="mt-2 grid grid-cols-2 gap-2">
                  {CREATE_ACTIONS.map((action) => (
                    <button
                      key={action.label}
                      type="button"
                      className="flex flex-col items-center gap-1 rounded-xl p-2.5 border border-line bg-surface text-sm font-medium text-ink active:scale-[0.95] transition-transform"
                      onClick={() => {
                        if (action.action === "workout") {
                          onClose();
                          handlers.onOpenWorkout?.();
                          return;
                        }
                        onClose();
                        const title = prompt(`Введите название: ${action.label}`);
                        if (!title?.trim()) return;
                        switch (action.action) {
                          case "task":
                            handlers.onCreateTask(title.trim());
                            break;
                          case "reminder":
                            handlers.onCreateReminder?.(title.trim());
                            break;
                          case "entry":
                            handlers.onCreateEntry(title.trim());
                            break;
                          case "habit":
                            handlers.onCreateHabit?.(title.trim());
                            break;
                        }
                      }}
                    >
                      <action.Icon size={16} className="text-muted" strokeWidth={1.8} />
                      <span>{action.label}</span>
                    </button>
                  ))}
                </div>
              </div>
              <div className="pb-20" />
            </motion.div>
          </>
        )}
      </AnimatePresence>
    </>
  );
}
