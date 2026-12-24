import { ChevronRight, CircleCheck, X } from "lucide-react";
import { useState } from "react";
import { createPortal } from "react-dom";
import { pluralRu } from "../lib/format";
import type { UIMaterial } from "../lib/adapt";

export function BaseScreen({
  entries,
  onCreateEntry,
  onShowAll,
}: {
  entries: readonly UIMaterial[];
  onCreateEntry: (title: string, type?: string, description?: string | null) => void;
  onShowAll: () => void;
}) {
  const [selectedEntry, setSelectedEntry] = useState<UIMaterial | null>(null);
  const featured = entries[0];
  const restEntries = entries.slice(1);

  const summary = `${entries.length} ${pluralRu(entries.length, "запись", "записи", "записей")} в базе`;

  return (
    <div className="px-4 pt-4 pb-1">
      <header className="mb-4">
        <h1 className="text-xl font-semibold text-ink">База</h1>
        <p className="text-xs text-faint">{summary}</p>
      </header>

      <div className="space-y-8">
        <section>
          <div className="flex items-center justify-between mb-2">
            <h2 className="text-md font-semibold text-ink">
              Недавние записи
            </h2>
            <button
              type="button"
              className="flex items-center gap-1 text-xs text-accent"
              onClick={onShowAll}
            >
              Все<ChevronRight size={12} className="shrink-0" />
            </button>
          </div>

          {featured && (
            <button
              type="button"
              className="w-full mb-1 rounded-2xl border border-line bg-surface p-4 text-left flex flex-col gap-1.5 active:scale-[0.985] transition-transform"
              onClick={() => setSelectedEntry(featured)}
            >
              <div className="flex items-start justify-between gap-3">
                <h3 className="min-w-0 text-md font-medium text-ink leading-snug line-clamp-2">
                  {featured.title}
                </h3>
                <span className="shrink-0 text-xs text-muted tabular-nums whitespace-nowrap">
                  {featured.type}
                </span>
              </div>
              <p className="text-xs text-muted">{featured.meta}</p>
              <span
                className={`mt-1 inline-flex items-center gap-1 self-start rounded-full px-2 py-1 text-xs font-medium bg-sage/12 text-sage`}
              >
                <CircleCheck size={12} className="shrink-0" />
                {featured.statusLabel}
              </span>
            </button>
          )}

          <div className="divide-y divide-line">
            {restEntries.map((entry) => (
              <button
                key={entry.id}
                type="button"
                className="w-full py-3 flex justify-between gap-3 text-left active:scale-[0.985] transition-transform"
                onClick={() => setSelectedEntry(entry)}
              >
                <div className="min-w-0 flex flex-col gap-0.5">
                  <h3 className="text-sm font-medium text-ink line-clamp-2">
                    {entry.title}
                  </h3>
                  <p className="text-xs text-muted">{entry.meta}</p>
                  <span
                    className={`mt-1 inline-flex items-center gap-1 self-start rounded-full px-2 py-1 text-xs font-medium bg-sage/12 text-sage`}
                  >
                    <CircleCheck size={12} className="shrink-0" />
                    {entry.statusLabel}
                  </span>
                </div>
                <span className="shrink-0 text-xs text-muted tabular-nums whitespace-nowrap">
                  {entry.type}
                </span>
              </button>
            ))}
          </div>
        </section>

        <section>
          <div className="flex items-center justify-between mb-2">
            <h2 className="text-md font-semibold text-ink">Карточки</h2>
            <span className="text-xs text-faint tabular-nums">
              {entries.length}
            </span>
          </div>
          <div className="grid grid-cols-2 gap-3">
            {entries.map((entry) => (
              <button
                key={entry.id}
                type="button"
                className="rounded-2xl border border-line bg-surface p-4 text-left flex flex-col gap-2 active:scale-[0.97] transition-transform"
                onClick={() => setSelectedEntry(entry)}
              >
                <span className="flex items-center gap-1.5 text-xs font-medium text-accent">
                  <span className="h-1.5 w-1.5 rounded-full bg-current shrink-0" aria-hidden="true" />
                  {entry.type}
                </span>
                <h3 className="text-sm font-medium text-ink leading-snug line-clamp-2">
                  {entry.title}
                </h3>
                <span className="mt-auto text-xs text-muted">{entry.meta}</span>
              </button>
            ))}
          </div>
        </section>

        <section>
          <div className="flex items-center justify-between mb-2">
            <h2 className="text-md font-semibold text-ink">Создать запись</h2>
          </div>
          <button
            type="button"
            className="w-full py-3.5 rounded-2xl border border-line bg-surface flex items-center justify-center gap-2 text-sm font-medium text-ink active:scale-[0.98] transition-transform"
            onClick={() => {
              const title = prompt("Название новой записи:");
              if (title?.trim()) {
                onCreateEntry(title.trim(), "Note", undefined);
              }
            }}
          >
            <span className="flex items-center gap-1.5">
              <span className="h-5 w-5 shrink-0 text-accent">+</span>
              Новая запись
            </span>
          </button>
        </section>
      </div>

      <div style={{ height: `calc(112px + var(--safe-bottom))` }} />
      {selectedEntry && createPortal(<div className="fixed inset-0 z-[100] flex items-end justify-center bg-black/55" onClick={() => setSelectedEntry(null)}><section role="dialog" aria-modal="true" aria-label={`Запись «${selectedEntry.title}»`} onClick={event => event.stopPropagation()} className="w-full max-w-[480px] max-h-[85dvh] overflow-y-auto rounded-t-[22px] border border-line bg-raised p-5 pb-[calc(24px+var(--safe-bottom))]"><div className="flex items-start justify-between gap-3"><div><p className="text-xs text-accent">{selectedEntry.type}</p><h2 className="mt-1 text-lg font-semibold text-ink">{selectedEntry.title}</h2></div><button type="button" aria-label="Закрыть запись" onClick={() => setSelectedEntry(null)} className="p-1.5 text-faint"><X size={20}/></button></div>{selectedEntry.createdAtLabel && <p className="mt-2 text-xs text-faint tabular-nums">Добавлено: {selectedEntry.createdAtLabel}</p>}{selectedEntry.description ? <p className="mt-4 whitespace-pre-wrap break-words text-sm leading-relaxed text-ink">{selectedEntry.description}</p> : <p className="mt-4 text-sm text-faint">Описание отсутствует.</p>}{selectedEntry.sourceUrl && <a href={selectedEntry.sourceUrl} target="_blank" rel="noopener noreferrer" onClick={event => event.stopPropagation()} className="mt-3 block break-all rounded-xl border border-line bg-surface px-3 py-2 text-xs text-accent underline underline-offset-2">{selectedEntry.sourceUrl}</a>}{selectedEntry.tags.length > 0 && <div className="mt-4 flex flex-wrap gap-2">{selectedEntry.tags.map(tag => <span key={tag} className="rounded-full bg-accent/10 px-2.5 py-1 text-xs text-accent">#{tag}</span>)}</div>}</section></div>, document.body)}
    </div>
  );
}
