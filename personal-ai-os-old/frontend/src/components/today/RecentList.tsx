import { ChevronRight, CircleCheck, CircleDashed } from "lucide-react";
import type { Recent } from "../../data/todayDemo";

export function RecentList({
  recent,
  onRecentClick,
  onAll,
}: {
  recent: readonly Recent[];
  onRecentClick: (item: Recent) => void;
  onAll?: () => void;
}) {
  return (
    <section className="mt-8">
      <div className="flex items-center justify-between mb-2">
        <h2 className="text-md font-semibold text-ink">
          Недавно добавлено
        </h2>
        <button
          type="button"
          className="flex items-center gap-1 text-xs text-accent"
          onClick={() => onAll?.()}
          aria-label="Все недавние"
        >
          Все<ChevronRight size={12} className="shrink-0" />
        </button>
      </div>
      <div className="divide-y divide-line">
        {recent.map((item) => (
          <button
            key={item.id}
            type="button"
            className="py-3 flex justify-between gap-3 text-left active:scale-[0.985] transition-transform"
            onClick={() => onRecentClick(item)}
          >
            <div className="min-w-0 flex flex-col gap-0.5">
              <h3 className="text-sm font-medium text-ink line-clamp-2">
                {item.title}
              </h3>
              <p className="text-xs text-muted">{item.meta}</p>
              <div className="flex items-center gap-1 text-xs">
                {item.status === "ready" ? (
                  <>
                    <CircleCheck size={12} className="text-sage shrink-0" />
                    <span className="text-sage">{item.statusLabel}</span>
                  </>
                ) : (
                  <>
                    <CircleDashed size={12} className="text-accent shrink-0" />
                    <span className="text-accent">{item.statusLabel}</span>
                  </>
                )}
              </div>
            </div>
            <span className="shrink-0 text-xs text-muted tabular-nums whitespace-nowrap">
              {item.duration}
            </span>
          </button>
        ))}
      </div>
    </section>
  );
}
