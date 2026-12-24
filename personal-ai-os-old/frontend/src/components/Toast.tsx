import { useEffect } from "react";
import { AnimatePresence, motion } from "motion/react";
import { haptic } from "../lib/telegram";

export interface ToastData {
  id: number;
  message: string;
  actionLabel?: string;
  onAction?: () => void;
  kind: "default" | "ai";
}

export type Notify = (
  message: string,
  options?: {
    actionLabel?: string;
    onAction?: () => void;
    kind?: "default" | "ai";
  },
) => void;

export function ToastHost({
  toast,
  onDismiss,
}: {
  toast: ToastData | null;
  onDismiss: () => void;
}) {
  useEffect(() => {
    if (!toast) return undefined;
    const timer = setTimeout(
      () => onDismiss(),
      toast.actionLabel ? 5000 : 2800,
    );
    return () => clearTimeout(timer);
  }, [toast, onDismiss]);

  return (
    <div
      className="fixed inset-x-0 z-[70] flex justify-center px-4 pointer-events-none"
      style={{ bottom: `calc(96px + var(--safe-bottom))` }}
    >
      <AnimatePresence>
        {toast && (
          <motion.div
            key={toast.id}
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 12 }}
            transition={{ duration: 0.2 }}
            className="pointer-events-auto flex max-w-[360px] flex-col gap-1.5 rounded-2xl border border-line bg-raised px-4 py-3 text-sm font-medium text-ink"
          >
            <span className="min-w-0 break-words line-clamp-3">
              {toast.message}
            </span>
            {toast.actionLabel && (
              <button
                type="button"
                onClick={(event) => {
                  event.stopPropagation();
                  onDismiss();
                  haptic("selection");
                  toast.onAction?.();
                }}
                className="mt-1 ml-auto shrink-0 text-xs font-semibold text-accent hover:underline"
              >
                {toast.actionLabel}
              </button>
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
