import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getTelegramFirstName, getInitDataRaw } from "./lib/telegram";
import { AppHeader } from "./components/AppHeader";
import { TodayScreen } from "./screens/TodayScreen";
import { PlanScreen } from "./screens/PlanScreen";
import { BaseScreen } from "./screens/BaseScreen";
import { ProgressScreen } from "./screens/ProgressScreen";
import { BottomNav } from "./components/BottomNav";
import { CaptureSheet } from "./components/CaptureSheet";
import { HabitDetailSheet } from "./components/HabitDetailSheet";
import { WorkoutScreen } from "./components/WorkoutScreen";
import { ToastHost, type ToastData, type Notify } from "./components/Toast";
import { useDemoState, type HabitNote } from "./lib/useDemoState";
import { SettingsScreen } from "./components/SettingsScreen";
import { TaskDetailSheet } from "./components/TaskDetailSheet";
import { SearchSheet } from "./components/SearchSheet";
import { BookOpen, Dumbbell, Droplets, Sparkles, Sun, Wind } from "lucide-react";
import type { PreferencesItem } from "./lib/api";
import type { TabId } from "./components/BottomNav";
import { initTelegramApp, api, type TaskItem, type EntryItem, type ReminderItem, type DashboardItem } from "./lib/api";
import { adaptTask, adaptEntry, adaptReminder, type UITask, type UIMaterial, type UIReminder } from "./lib/adapt";

const DEFAULT_PREFERENCES: PreferencesItem = {
  display_name: "",
  timezone: "Europe/Chisinau",
  daily_screen_limit_minutes: 300,
  weekly_workout_goal: 3,
  bodyweight_kg: 75,
  habits: [
    { id: "movement", title: "Утренняя зарядка", icon: "sun", steps: [] },
    { id: "reading", title: "Чтение", icon: "book", steps: [] },
    { id: "water", title: "Выпить воду", icon: "water", steps: [] },
    { id: "training", title: "Тренировка", icon: "dumbbell", steps: [] },
    { id: "breathing", title: "Дыхательная практика", icon: "wind", steps: [] },
  ],
  exercise_ids: ["pullup", "pushup", "dip", "squat", "bench", "deadlift"],
};
const HABIT_ICONS = { sun: Sun, book: BookOpen, water: Droplets, dumbbell: Dumbbell, wind: Wind, sparkles: Sparkles } as const;
function habitsFromPreferences(config: PreferencesItem) {
  return config.habits.map((habit) => ({
    id: habit.id,
    title: habit.title,
    done: false,
    streak: 0,
    Icon: HABIT_ICONS[habit.icon as keyof typeof HABIT_ICONS] ?? Sparkles,
  }));
}

export function App() {
  const [toast, setToast] = useState<ToastData | null>(null);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<TabId>("today");
  const [habitDetailId, setHabitDetailId] = useState<string | null>(null);
  const [taskDetailId, setTaskDetailId] = useState<string | null>(null);
  const [workoutOpen, setWorkoutOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [preferences, setPreferences] = useState<PreferencesItem>(DEFAULT_PREFERENCES);
  const [loading, setLoading] = useState(true);
  const [apiError, setApiError] = useState<string | null>(null);

  // Флаг отмены текущей загрузки (чтобы не обновлять стейт после размонтирования)
  const cancelledRef = useRef(false);

  // Данные из реального API (бэкенд сервера)
  const [apiTasks, setApiTasks] = useState<TaskItem[]>([]);
  const [apiEntries, setApiEntries] = useState<EntryItem[]>([]);
  const [apiReminders, setApiReminders] = useState<ReminderItem[]>([]);

  // Привычки и заметки к ним — локальное состояние (бэкенд не хранит привычки)
  const {
    habits,
    habitNotes,
    toggleHabit,
    configureHabits,
    configureHabitNotes,
    addHabitNote,
    deleteHabitNote,
  } = useDemoState(() => {});

  const firstName = preferences.display_name || getTelegramFirstName() || "Алексей";
  const initData = getInitDataRaw();
  // Read-only local preview for design review; never enabled in production builds.
  const demoPreview = import.meta.env.DEV && (!initData || new URLSearchParams(window.location.search).get("preview") === "1");

  // Адаптированные виды для компонентов UI
  const tasks: readonly UITask[] = useMemo(() => apiTasks.map(adaptTask), [apiTasks]);
  const entries: readonly UIMaterial[] = useMemo(() => apiEntries.map(adaptEntry), [apiEntries]);
  const reminders: readonly UIReminder[] = useMemo(() => apiReminders.map(adaptReminder), [apiReminders]);

  const notify: Notify = useCallback(
    (message, options = {}) => {
      setToast({ id: Date.now(), message, kind: "default", ...options });
    },
    [],
  );

  const dismissToast = useCallback(() => setToast(null), []);

  const navigate = useCallback((tab: TabId) => {
    setHabitDetailId(null);
    setTaskDetailId(null);
    setWorkoutOpen(false);
    setSheetOpen(false);
    setActiveTab(tab);
    window.scrollTo(0, 0);
  }, []);

  const openHabit = useCallback((id: string) => {
    setSheetOpen(false);
    setHabitDetailId(id);
  }, []);

  const openTask = useCallback((task: UITask) => {
    setTaskDetailId(task.id);
  }, []);

  /* ──────────────────────────────
     Загрузка данных из API
     ────────────────────────────── */

  useEffect(() => {
    let cancelled = false;

    async function load() {
      if (!initData) {
        if (demoPreview) {
          const today = new Date();
          const due = (hours: number) => { const d = new Date(today); d.setHours(hours, 0, 0, 0); return d.toISOString(); };
          setApiTasks([
            { id: 101, title: "Разобрать входящие заметки", description: null, status: "in_progress", priority: 1, due_at: due(11), due_local: due(11), reminder_mode: "off", completed_at: null, created_at: today.toISOString(), updated_at: today.toISOString(), is_overdue: false },
            { id: 102, title: "Подготовить план на неделю", description: null, status: "todo", priority: 2, due_at: due(15), due_local: due(15), reminder_mode: "off", completed_at: null, created_at: today.toISOString(), updated_at: today.toISOString(), is_overdue: false },
          ]);
          setApiEntries([
            { id: 201, type: "Note", title: "Идеи для нового проекта", description: "Черновые идеи и заметки для следующего шага.", priority: 2, status_id: null, status_title: "Новая", tags: ["проект"], details: {}, personal_notes: null, image_url: null, source: "demo", created_at: today.toISOString(), updated_at: today.toISOString() },
          ]);
          setLoading(false);
          return;
        }
        setApiError("Telegram авторизация не найдена. Откройте мини-апп из Telegram.");
        setLoading(false);
        return;
      }

      try {
        initTelegramApp();
        const [data, serverPreferences, serverNotes] = await Promise.all([
          api.dashboard(initData),
          api.preferences(initData),
          api.habitNotes(initData).catch(() => null),
        ]);
        if (!cancelled) {
          setApiTasks(data.today);
          setApiEntries(data.entries);
          setApiReminders(data.reminders);
          setPreferences(serverPreferences);
          configureHabits(habitsFromPreferences(serverPreferences));
          if (serverNotes) {
            const notesByHabit: Record<string, HabitNote[]> = {};
            for (const note of serverNotes.items) {
              (notesByHabit[note.habitId] ??= []).push({ id: note.id, createdAt: note.createdAt, text: note.text });
            }
            configureHabitNotes(notesByHabit);
          }
          setApiError(null);
        }
      } catch (err: unknown) {
        if (!cancelled) {
          const e = err as { kind?: string; message?: string };
          setApiError(e.message ?? "Не удалось загрузить данные с сервера.");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    load();
    return () => {
      cancelled = true;
    };
  }, [initData, demoPreview, configureHabits]);

  /* ──────────────────────────────
     Действия с задачами (API)
     ────────────────────────────── */

  const toggleTask = useCallback(async (id: string) => {
    const task = apiTasks.find((t) => String(t.id) === id);
    if (!task) return;

    const wasDone = task.status === "done";
    const snapshot = [...apiTasks];

    // Оптимистичное обновление
    setApiTasks((prev) =>
      prev.map((t) =>
        String(t.id) === id
          ? { ...t, status: wasDone ? "todo" : "done" }
          : t,
      ),
    );

    try {
      if (initData) {
        if (wasDone) {
          await api.updateTask(initData, Number(id), { status: "todo" as const });
        } else {
          await api.completeTask(initData, Number(id));
        }
        const data: DashboardItem = await api.dashboard(initData);
        if (!cancelledRef.current) {
          setApiTasks(data.today);
          setApiReminders(data.reminders);
        }
      }
    } catch (err: unknown) {
      setApiTasks(snapshot);
      const e = err as { message?: string };
      notify(e.message ?? "Не удалось обновить задачу", { kind: "default" });
    }
  }, [apiTasks, initData, notify]);

  const onCreateTask = useCallback(
    async (title: string, description?: string, dueAt?: string | null) => {
      if (!initData) return;
      try {
        await api.createTask(initData, { title, description: description ?? null, due_at: dueAt ?? null });
        const data: DashboardItem = await api.dashboard(initData);
        setApiTasks(data.today);
        setApiReminders(data.reminders);
        notify("Задача создана");
      } catch (err: unknown) {
        const e = err as { message?: string };
        notify(e.message ?? "Не удалось создать задачу", { kind: "default" });
      }
    },
    [initData, notify],
  );

  /* ──────────────────────────────
     Действия с записями (API)
     ────────────────────────────── */

  const onCreateEntry = useCallback(
    async (title: string, type: string = "Note", description?: string | null) => {
      if (!initData) return;
      try {
        await api.createEntry(initData, { title, type, description: description ?? null });
        const data: DashboardItem = await api.dashboard(initData);
        setApiEntries(data.entries);
        notify("Запись сохранена");
      } catch (err: unknown) {
        const e = err as { message?: string };
        notify(e.message ?? "Не удалось сохранить запись", { kind: "default" });
      }
    },
    [initData, notify],
  );

  /* ──────────────────────────────
     Действия с напоминаниями (API)
     ────────────────────────────── */

  const onCreateReminder = useCallback(
    async (messageText: string, scheduledAt?: string) => {
      if (!initData) return;
      const at = scheduledAt ?? new Date(Date.now() + 60 * 60 * 1000).toISOString();
      try {
        await api.createReminder(initData, { message_text: messageText, scheduled_at: at });
        const data: DashboardItem = await api.dashboard(initData);
        setApiReminders(data.reminders);
        notify("Напоминание создано");
      } catch (err: unknown) {
        const e = err as { message?: string };
        notify(e.message ?? "Не удалось создать напоминание", { kind: "default" });
      }
    },
    [initData, notify],
  );

  /* ──────────────────────────────
     Отмена и бэкап (API)
     ────────────────────────────── */

  const addHabitNoteAndSync = useCallback((habitId: string, text: string) => {
    const note = addHabitNote(habitId, text);
    if (note && initData) api.createHabitNote(initData, { ...note, habitId }).catch(() => notify("Заметка осталась только на устройстве: не удалось синхронизировать с сервером"));
  }, [addHabitNote, initData, notify]);

  const deleteHabitNoteAndSync = useCallback((habitId: string, noteId: string) => {
    deleteHabitNote(habitId, noteId);
    if (initData) api.deleteHabitNote(initData, noteId).catch(() => notify("Не удалось удалить заметку с сервера"));
  }, [deleteHabitNote, initData, notify]);

  const savePreferences = useCallback(async (next: PreferencesItem) => {
    const saved = initData ? await api.savePreferences(initData, next) : next;
    if (!initData && !demoPreview) throw new Error("Откройте приложение из Telegram, чтобы сохранить настройки на сервере");
    setPreferences(saved);
    configureHabits(habitsFromPreferences(saved));
  }, [initData, demoPreview, configureHabits]);

  const updateHabitParts = useCallback((habitId: string, steps: string[]) => {
    const next = { ...preferences, habits: preferences.habits.map(h => h.id === habitId ? { ...h, steps } : h) };
    setPreferences(next);
    if (initData) api.savePreferences(initData, next).then(setPreferences).catch(() => notify("Не удалось сохранить шаги привычки на сервере"));
  }, [preferences, initData, notify]);

  /* ──────────────────────────────
     Вспомогательные производные
     ────────────────────────────── */
  const noteCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const [habitId, list] of Object.entries(habitNotes)) {
      counts[habitId] = list.length;
    }
    return counts;
  }, [habitNotes]);

  const detailHabit = habits.find((h) => h.id === habitDetailId) ?? null;
  const detailTask = tasks.find((task) => task.id === taskDetailId) ?? null;

  /* ──────────────────────────────
     Рендер
     ────────────────────────────── */

  if (loading) {
    return (
      <div className="min-h-dvh flex items-center justify-center bg-base">
        <div className="text-xs text-muted">Загрузка…</div>
      </div>
    );
  }

  if (apiError) {
    return (
      <div className="min-h-dvh flex flex-col items-center justify-center bg-base p-6 text-center">
        <div className="text-accent mb-3">⚠️</div>
        <h2 className="text-md font-semibold text-ink mb-2">Ошибка загрузки</h2>
        <p className="text-sm text-muted mb-6 max-w-xs">{apiError}</p>
        <button
          type="button"
          onClick={() => {
            setLoading(true);
            setApiError(null);
          }}
          className="px-4 py-2 rounded-xl border border-accent/35 bg-accent/10 text-accent text-sm font-medium active:scale-[0.97] transition-transform"
        >
          Попробовать снова
        </button>
      </div>
    );
  }

  const captureHandlers = {
    onCreateTask,
    onCreateEntry,
    onCreateReminder,
    onCreateHabit: async (title: string) => {
      const id = `habit_${Date.now()}`;
      try {
        await savePreferences({ ...preferences, habits: [...preferences.habits, { id, title, icon: "sparkles", steps: [] }] });
        notify(`Привычка «${title}» добавлена`);
      } catch { notify("Не удалось сохранить привычку"); }
    },
    onOpenWorkout: () => { setSheetOpen(false); setWorkoutOpen(true); },
  };

  return (
    <div className="min-h-dvh relative">
      <div
        className="mx-auto w-full max-w-[480px] min-h-dvh graphite-pattern relative isolate overflow-x-clip border-y border-line min-[520px]:border-0 min-[520px]:rounded-2xl"
      >
        <AppHeader
          firstName={firstName}
          onSearch={() => setSearchOpen(true)}
          onProfile={() => setSettingsOpen(true)}
        />
        {activeTab === "today" && (
          <TodayScreen
            tasks={tasks}
            habits={habits}
            onToggleTask={toggleTask}
            onToggleHabit={toggleHabit}
            onNavigate={navigate}
            onOpenWorkout={() => {
              setSheetOpen(false);
              setWorkoutOpen(true);
            }}
            onOpenTask={openTask}
          />
        )}
        {activeTab === "plan" && (
          <PlanScreen tasks={tasks} onToggleTask={toggleTask} reminders={reminders} onOpenTask={openTask} onCreateReminder={onCreateReminder} />
        )}
        {activeTab === "base" && (
          <BaseScreen entries={entries} onCreateEntry={onCreateEntry} onShowAll={() => {
            if (!initData) { if (!demoPreview) notify("Откройте приложение из Telegram, чтобы загрузить записи"); return; }
            api.entries(initData, { limit: 100 }).then(result => setApiEntries(result.items)).catch(() => notify("Не удалось загрузить все записи"));
          }} />
        )}
        {activeTab === "progress" && (
          <ProgressScreen
            habits={habits}
            tasks={tasks}
            noteCounts={noteCounts}
            onToggleHabit={toggleHabit}
            onOpenHabit={openHabit}
            onOpenWorkout={() => {
              setSheetOpen(false);
              setWorkoutOpen(true);
            }}
            initData={initData ?? undefined}
            dailyScreenLimitMinutes={preferences.daily_screen_limit_minutes}
            weeklyWorkoutGoal={preferences.weekly_workout_goal}
          />
        )}
      </div>
      <BottomNav
        sheetOpen={sheetOpen}
        onToggleCapture={() => setSheetOpen((open) => !open)}
        activeTab={activeTab}
        onSelectTab={navigate}
      />
      <CaptureSheet
        open={sheetOpen}
        onClose={() => setSheetOpen(false)}
        notify={notify}
        initData={initData ?? undefined}
        handlers={captureHandlers}
      />
      {workoutOpen && (
        <WorkoutScreen onClose={() => setWorkoutOpen(false)} notify={notify} initData={initData ?? undefined} initialBodyweight={preferences.bodyweight_kg} exerciseIds={preferences.exercise_ids} onBodyweightChange={weight => { const next = { ...preferences, bodyweight_kg: weight }; setPreferences(next); if (initData) api.savePreferences(initData, next).catch(() => notify("Не удалось обновить вес в настройках")); }} />
      )}
      <TaskDetailSheet task={detailTask} onClose={() => setTaskDetailId(null)} onToggle={toggleTask} />
      <SearchSheet open={searchOpen} onClose={() => setSearchOpen(false)} initData={initData ?? undefined} tasks={tasks} entries={entries} onOpenTask={openTask} notify={notify} />
      <HabitDetailSheet
        habit={detailHabit}
        notes={detailHabit ? (habitNotes[detailHabit.id] ?? []) : []}
        onClose={() => setHabitDetailId(null)}
        onToggle={toggleHabit}
        onAddNote={addHabitNoteAndSync}
        onDeleteNote={deleteHabitNoteAndSync}
        parts={preferences.habits.find(item => item.id === detailHabit?.id)?.steps ?? []}
        onChangeParts={updateHabitParts}
      />
      {settingsOpen && <SettingsScreen initial={preferences} onClose={() => setSettingsOpen(false)} onSave={savePreferences} notify={notify} />}
      <ToastHost toast={toast} onDismiss={dismissToast} />
    </div>
  );
}
