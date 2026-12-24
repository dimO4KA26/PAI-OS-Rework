import { useEffect, useState } from "react";
import { ArrowLeft, Plus, Save, Trash2 } from "lucide-react";
import type { PreferencesItem } from "../lib/api";
import { EXERCISES } from "../data/workoutDemo";
import type { Notify } from "./Toast";

export function SettingsScreen({
  initial,
  onClose,
  onSave,
  notify,
}: {
  initial: PreferencesItem;
  onClose: () => void;
  onSave: (value: PreferencesItem) => Promise<void>;
  notify: Notify;
}) {
  const [value, setValue] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [newHabitTitle, setNewHabitTitle] = useState("");
  useEffect(() => setValue(initial), [initial]);

  const update = <K extends keyof PreferencesItem>(key: K, next: PreferencesItem[K]) =>
    setValue(prev => ({ ...prev, [key]: next }));
  const addHabit = () => {
    const title = newHabitTitle.trim();
    if (!title) return;
    const id = `habit_${Date.now()}`;
    update("habits", [...value.habits, { id, title, icon: "sparkles", steps: [] }]);
    setNewHabitTitle("");
  };
  const save = async () => {
    setSaving(true);
    try { await onSave(value); onClose(); notify("Настройки сохранены на сервере"); }
    catch (error) { notify(error instanceof Error ? error.message : "Не удалось сохранить настройки"); }
    finally { setSaving(false); }
  };

  return <div className="fixed inset-0 z-[80] flex justify-center bg-black/75" role="dialog" aria-modal="true" aria-label="Настройки приложения">
    <div className="w-full max-w-[480px] h-dvh overflow-y-auto bg-base graphite-pattern">
      <header className="sticky top-0 z-10 flex items-center gap-3 px-4 h-14 header-safe border-b border-line bg-base/95 backdrop-blur">
        <button type="button" aria-label="Назад" onClick={onClose} className="h-10 w-10 -ml-2 rounded-full flex items-center justify-center"><ArrowLeft size={20}/></button>
        <h1 className="text-md font-semibold">Настроить под себя</h1>
      </header>
      <main className="p-4 pb-10 space-y-6">
        <section className="rounded-2xl border border-line bg-surface p-4 space-y-3">
          <h2 className="font-semibold">Профиль и цели</h2>
          <label className="block text-xs text-muted">Как к вам обращаться<input value={value.display_name} maxLength={80} onChange={e => update("display_name", e.target.value)} placeholder="Имя" className="mt-1 w-full rounded-xl border border-line bg-base p-3 text-sm text-ink" /></label>
          <label className="block text-xs text-muted">Часовой пояс (IANA)<input value={value.timezone} onChange={e => update("timezone", e.target.value)} placeholder="Europe/Chisinau" className="mt-1 w-full rounded-xl border border-line bg-base p-3 text-sm text-ink" /></label>
          <div className="grid grid-cols-2 gap-3">
            <label className="text-xs text-muted">Вес тела, кг<input type="number" min="30" max="250" step="0.1" value={value.bodyweight_kg} onChange={e => update("bodyweight_kg", Number(e.target.value))} className="mt-1 w-full rounded-xl border border-line bg-base p-3 text-sm text-ink" /></label>
            <label className="text-xs text-muted">Тренировок в неделю<input type="number" min="0" max="14" value={value.weekly_workout_goal} onChange={e => update("weekly_workout_goal", Number(e.target.value))} className="mt-1 w-full rounded-xl border border-line bg-base p-3 text-sm text-ink" /></label>
          </div>
          <label className="block text-xs text-muted">Лимит экранного времени, минут в день<input type="number" min="15" max="1440" value={value.daily_screen_limit_minutes} onChange={e => update("daily_screen_limit_minutes", Number(e.target.value))} className="mt-1 w-full rounded-xl border border-line bg-base p-3 text-sm text-ink" /></label>
        </section>

        <section className="rounded-2xl border border-line bg-surface p-4">
          <div className="mb-3"><h2 className="font-semibold">Мои привычки</h2><p className="text-xs text-faint mt-1">Изменения будут доступны на всех устройствах</p></div>
          <div className="mb-3 flex gap-2"><input value={newHabitTitle} onChange={e => setNewHabitTitle(e.target.value)} onKeyDown={e => { if (e.key === "Enter") addHabit(); }} placeholder="Название новой привычки" className="min-w-0 flex-1 rounded-xl border border-line bg-base p-3 text-sm text-ink"/><button type="button" aria-label="Добавить привычку" disabled={!newHabitTitle.trim()} onClick={addHabit} className="h-11 w-11 shrink-0 rounded-xl bg-accent text-onaccent flex items-center justify-center disabled:opacity-40"><Plus size={18}/></button></div>
          <div className="space-y-2">{value.habits.map((habit, index) => <div key={habit.id} className="flex gap-2 items-center"><input aria-label="Название привычки" value={habit.title} onChange={e => update("habits", value.habits.map((item, i) => i === index ? { ...item, title: e.target.value } : item))} className="min-w-0 flex-1 rounded-xl border border-line bg-base p-3 text-sm text-ink"/><button type="button" aria-label={`Удалить ${habit.title}`} onClick={() => update("habits", value.habits.filter(item => item.id !== habit.id))} className="h-10 w-10 shrink-0 rounded-xl text-faint hover:text-clay"><Trash2 size={16}/></button></div>)}</div>
        </section>

        <section className="rounded-2xl border border-line bg-surface p-4">
          <h2 className="font-semibold">Упражнения в трекере</h2><p className="text-xs text-faint mt-1 mb-3">Выберите упражнения, которые хотите записывать</p>
          <div className="space-y-1">{EXERCISES.map(exercise => <label key={exercise.id} className="flex items-center gap-3 rounded-xl p-2.5 text-sm"><input type="checkbox" className="h-4 w-4 accent-green-700" checked={value.exercise_ids.includes(exercise.id)} onChange={e => update("exercise_ids", e.target.checked ? [...value.exercise_ids, exercise.id] : value.exercise_ids.filter(id => id !== exercise.id))}/><span>{exercise.name}</span>{exercise.bodyweight && <span className="ml-auto text-[10px] text-faint">вес тела / отягощение</span>}</label>)}</div>
        </section>
        <button type="button" onClick={save} disabled={saving || value.exercise_ids.length === 0} className="w-full h-12 rounded-xl bg-accent text-onaccent font-semibold flex items-center justify-center gap-2 disabled:opacity-50"><Save size={17}/>{saving ? "Сохраняем…" : "Сохранить настройки"}</button>
      </main>
    </div>
  </div>;
}
