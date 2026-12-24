import { useState } from "react";
import { Search, X } from "lucide-react";
import { api, type EntryItem } from "../lib/api";
import type { UIMaterial, UITask } from "../lib/adapt";
import { adaptTask } from "../lib/adapt";
import type { Notify } from "./Toast";

interface Hit { id: string; title: string; kind: "Задача" | "Запись"; subtitle: string; description?: string; task?: UITask }
export function SearchSheet({ open, onClose, initData, tasks, entries, onOpenTask, notify }: { open: boolean; onClose: () => void; initData?: string; tasks: readonly UITask[]; entries: readonly UIMaterial[]; onOpenTask: (task: UITask) => void; notify: Notify }) {
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<Hit[]>([]);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState<Hit | null>(null);
  if (!open) return null;
  const runSearch = async () => {
    const q = query.trim();
    if (!q) return;
    setLoading(true);
    try {
      if (initData) {
        const result = await api.search(initData, q, 50);
        const taskHits: Hit[] = result.tasks.map(item => ({ id: `task-${item.id}`, title: item.title, kind: "Задача", subtitle: item.status, task: adaptTask(item) }));
        const entryHits: Hit[] = result.entries.map((item: EntryItem) => ({ id: `entry-${item.id}`, title: item.title, kind: "Запись", subtitle: item.type, description: item.description ?? undefined }));
        setHits([...taskHits, ...entryHits]);
      } else {
        const needle = q.toLocaleLowerCase("ru");
        setHits([
          ...tasks.filter(item => item.title.toLocaleLowerCase("ru").includes(needle)).map(item => ({ id: `task-${item.id}`, title: item.title, kind: "Задача" as const, subtitle: item.dueLabel, task: item })),
          ...entries.filter(item => item.title.toLocaleLowerCase("ru").includes(needle)).map(item => ({ id: `entry-${item.id}`, title: item.title, kind: "Запись" as const, subtitle: item.type, description: item.description ?? undefined })),
        ]);
      }
    } catch { notify("Не удалось выполнить поиск"); }
    finally { setLoading(false); }
  };
  return <div className="fixed inset-0 z-[85] flex items-start justify-center bg-black/65 px-3 pt-[calc(24px+var(--safe-top))]" onClick={onClose}><section role="dialog" aria-modal="true" aria-label="Поиск" onClick={e => e.stopPropagation()} className="w-full max-w-[480px] max-h-[85dvh] overflow-y-auto rounded-2xl border border-line bg-raised p-4"><div className="mb-3 flex items-center justify-between"><h2 className="font-semibold text-ink">Поиск</h2><button type="button" aria-label="Закрыть поиск" onClick={onClose} className="p-1.5 text-faint"><X size={20}/></button></div><form className="flex gap-2" onSubmit={e => { e.preventDefault(); void runSearch(); }}><input autoFocus value={query} onChange={e => setQuery(e.target.value)} placeholder="Задачи и записи…" className="min-w-0 flex-1 rounded-xl border border-line bg-surface p-3 text-sm text-ink"/><button type="submit" aria-label="Искать" className="h-11 w-11 shrink-0 rounded-xl bg-accent text-onaccent flex items-center justify-center"><Search size={18}/></button></form><div className="mt-4 space-y-2">{loading ? <p className="py-4 text-center text-sm text-muted">Ищем…</p> : hits.length ? hits.map(hit => <button key={hit.id} type="button" onClick={() => hit.task ? (onClose(), onOpenTask(hit.task)) : setSelected(hit)} className="w-full rounded-xl border border-line bg-surface p-3 text-left"><span className="text-[10px] text-accent">{hit.kind} · {hit.subtitle}</span><span className="mt-1 block text-sm font-medium text-ink">{hit.title}</span>{selected?.id === hit.id && hit.description && <span className="mt-2 block whitespace-pre-wrap text-xs text-muted">{hit.description}</span>}</button>) : query.trim() ? <p className="py-4 text-center text-sm text-muted">Ничего не найдено</p> : <p className="py-4 text-center text-xs text-faint">Ищите по задачам и сохранённым записям.</p>}</div></section></div>;
}
