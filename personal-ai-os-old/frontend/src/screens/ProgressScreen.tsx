import { useCallback, useEffect, useMemo, useState } from "react";
import { Check, ChevronRight, Dumbbell, Flame, Monitor, Phone, TrendingUp, TrendingDown } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { pluralRu } from "../lib/format";
import type { Habit } from "../data/todayDemo";
import type { UITask } from "../lib/adapt";
import { api } from "../lib/api";

function StatTile({
  label,
  value,
  Icon,
  tone = "text-ink",
  className = "",
}: {
  label: string;
  value: string;
  Icon?: LucideIcon;
  tone?: string;
  className?: string;
}) {
  return (
    <div className={`rounded-2xl border border-line bg-surface p-4 flex flex-col gap-1 ${className}`}>
      <span className="text-xs text-muted">{label}</span>
      <span className={`flex items-center gap-1.5 text-xl font-semibold tabular-nums whitespace-nowrap ${tone}`}>
        {Icon && <Icon size={16} className="shrink-0" />}
        {value}
      </span>
    </div>
  );
}

/* ──────────────────────────────
   Screen time types (mirrors backend /api/screentime)
   ────────────────────────────── */

type ScreenTimePeriod = "day" | "week" | "month";
type ScreenTimeDevice = "all" | "pc" | "iphone";

interface ScreenTimeCategory {
  device: string;
  category: string;
  category_label: string;
  duration_seconds: number;
  duration_minutes: number;
}

interface ScreenTimeResponse {
  period: string;
  device_filter: string;
  total_seconds: number;
  total_minutes: number;
  by_device: Record<string, number>;
  by_category: ScreenTimeCategory[];
  previous_period_seconds: number | null;
  change_pct: number | null;
}

const PERIODS: ReadonlyArray<{ id: ScreenTimePeriod; label: string }> = [
  { id: "day", label: "Сегодня" },
  { id: "week", label: "Неделя" },
  { id: "month", label: "Месяц" },
];

const DEVICES: ReadonlyArray<{ id: ScreenTimeDevice; label: string }> = [
  { id: "all", label: "Все устройства" },
  { id: "pc", label: "ПК" },
  { id: "iphone", label: "iPhone" },
];

const DEVICE_ICONS: Record<ScreenTimeDevice, LucideIcon> = {
  all: Monitor,
  pc: Monitor,
  iphone: Phone,
};

function formatSeconds(seconds: number): string {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (h > 0) return `${h}ч ${m}м`;
  return `${m}м`;
}

export function ProgressScreen({
  habits,
  tasks,
  noteCounts,
  onToggleHabit,
  onOpenHabit,
  onOpenWorkout,
  initData,
  dailyScreenLimitMinutes,
  weeklyWorkoutGoal,
}: {
  habits: readonly Habit[];
  tasks: readonly UITask[];
  noteCounts: Readonly<Record<string, number>>;
  onToggleHabit: (id: string) => void;
  onOpenHabit: (id: string) => void;
  onOpenWorkout: () => void;
  initData?: string;
  dailyScreenLimitMinutes: number;
  weeklyWorkoutGoal: number;
}) {
  const todayDone = habits.filter((h) => h.done).length;
  const todayTotal = habits.length;
  const todayDoneTasks = tasks.filter((t) => t.status === "done").length;

  const allDays = [
    { id: "пн", label: "Пн", done: Math.max(0, todayDone - 1), total: todayTotal },
    { id: "вт", label: "Вт", done: Math.max(0, todayDone - 1), total: todayTotal },
    { id: "ср", label: "Ср", done: Math.max(0, todayDone - 1), total: todayTotal },
    { id: "чт", label: "Чт", done: Math.max(0, todayDone - 1), total: todayTotal },
    { id: "пт", label: "Пт", done: Math.max(0, todayDone - 1), total: todayTotal },
    { id: "сб", label: "Сб", done: Math.max(0, todayDone - 1), total: todayTotal },
    { id: "вс", label: "Вс", done: todayDone, total: todayTotal, isToday: true },
  ];

  const totalDone = allDays.reduce((sum, day) => sum + day.done, 0);
  const avgDone = allDays.length > 0 ? totalDone / allDays.length : 0;
  const avgRitm = avgDone.toFixed(1).replace(".", ",");
  const maxStreak = Math.max(0, ...habits.map((h) => h.streak));

  /* ──────── screen time state ──────── */
  const [screenTime, setScreenTime] = useState<ScreenTimeResponse | null>(() => {
    const demo = import.meta.env.DEV && (!initData || new URLSearchParams(window.location.search).get("preview") === "1");
    return demo ? {
      period: "week", device_filter: "all", total_seconds: 10_800, total_minutes: 180,
      by_device: { pc: 7_200, iphone: 3_600 },
      by_category: [
        { device: "all", category: "work", category_label: "Работа", duration_seconds: 5_400, duration_minutes: 90 },
        { device: "all", category: "social", category_label: "Соцсети", duration_seconds: 3_600, duration_minutes: 60 },
        { device: "all", category: "reading", category_label: "Чтение", duration_seconds: 1_800, duration_minutes: 30 },
      ], previous_period_seconds: 12_000, change_pct: -10,
    } : null;
  });
  const [screenLoading, setScreenLoading] = useState(false);
  const [screenError, setScreenError] = useState<string | null>(null);
  const [period, setPeriod] = useState<ScreenTimePeriod>("week");
  const [deviceFilter, setDeviceFilter] = useState<ScreenTimeDevice>("all");
  const [workoutCount, setWorkoutCount] = useState(() => import.meta.env.DEV && !initData ? 2 : 0);
  const [selectedDate, setSelectedDate] = useState<string | null>(null);
  const [history, setHistory] = useState<Record<string, Record<string, boolean>>>(() => {
    try {
      const raw = localStorage.getItem("pai.habitCalendar.v1");
      return raw ? JSON.parse(raw) as Record<string, Record<string, boolean>> : {};
    } catch { return {}; }
  });
  const [calendarMonth, setCalendarMonth] = useState(() => new Date(new Date().getFullYear(), new Date().getMonth(), 1));

  useEffect(() => {
    try { localStorage.setItem("pai.habitCalendar.v1", JSON.stringify(history)); } catch { /* local-only fallback */ }
  }, [history]);

  const calendarDays = useMemo(() => {
    const year = calendarMonth.getFullYear();
    const month = calendarMonth.getMonth();
    const count = new Date(year, month + 1, 0).getDate();
    const offset = (new Date(year, month, 1).getDay() + 6) % 7;
    return [...Array(offset).fill(null), ...Array.from({ length: count }, (_, i) => i + 1)];
  }, [calendarMonth]);
  const dateKey = (day: number) => `${calendarMonth.getFullYear()}-${String(calendarMonth.getMonth() + 1).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
  const setCompletion = (date: string, habitId: string, value: boolean) => setHistory(prev => ({
    ...prev, [date]: { ...(prev[date] ?? {}), [habitId]: value },
  }));
  const monthLabel = calendarMonth.toLocaleDateString("ru-RU", { month: "long", year: "numeric" });

  const fetchScreenTime = useCallback(async () => {
    if (!initData) return;
    setScreenLoading(true);
    setScreenError(null);
    try {
      const qs = new URLSearchParams({ period, device: deviceFilter }).toString();
      const res = await fetch(`/api/screentime?${qs}`, {
        headers: { "X-Telegram-Init-Data": initData },
      });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const data: ScreenTimeResponse = await res.json();
      setScreenTime(data);
    } catch (err: unknown) {
      const e = err as { message?: string };
      setScreenError(e.message ?? "Не удалось загрузить экранное время");
    } finally {
      setScreenLoading(false);
    }
  }, [initData, period, deviceFilter]);

  useEffect(() => {
    fetchScreenTime();
    // Keep totals fresh while the statistics tab remains open.
    const timer = window.setInterval(fetchScreenTime, 60_000);
    return () => window.clearInterval(timer);
  }, [fetchScreenTime]);

  useEffect(() => {
    if (!initData) return;
    let cancelled = false;
    api.workouts(initData).then(({ items }) => {
      const start = new Date();
      start.setHours(0, 0, 0, 0);
      start.setDate(start.getDate() - ((start.getDay() + 6) % 7));
      if (!cancelled) setWorkoutCount(items.filter(item => item.createdAt >= start.getTime()).length);
    }).catch(() => undefined);
    return () => { cancelled = true; };
  }, [initData]);

  const byDevice = useMemo(() => {
    if (!screenTime) return [];
    return (["pc", "iphone"] as const).map((dev) => ({
      device: dev,
      label: DEVICES.find((d) => d.id === dev)?.label ?? dev,
      seconds: screenTime.by_device[dev] ?? 0,
      minutes: Math.round((screenTime.by_device[dev] ?? 0) / 60),
      icon: DEVICE_ICONS[dev],
    }));
  }, [screenTime]);

  const periodLimitMinutes = useMemo(() => {
    const days = period === "day" ? 1 : period === "week" ? 7 : new Date().getDate();
    return dailyScreenLimitMinutes * days;
  }, [period, dailyScreenLimitMinutes]);

  const changeLabel = useMemo(() => {
    if (!screenTime) return null;
    if (screenTime.change_pct === null) return null;
    const sign = screenTime.change_pct >= 0 ? "+" : "";
    const Icon = screenTime.change_pct >= 0 ? TrendingUp : TrendingDown;
    const tone = screenTime.change_pct >= 0 ? "text-sage" : "text-clay";
    return { sign, value: Math.abs(screenTime.change_pct), Icon, tone };
  }, [screenTime]);

  return (
    <div className="px-4 pt-4 pb-1">
      <header className="mb-4">
        <h1 className="text-xl font-semibold text-ink">Прогресс</h1>
        <p className="text-xs text-faint">Последние 7 дней</p>
      </header>

      <div className="space-y-8">
        <section>
          <button type="button" onClick={onOpenWorkout} className="w-full flex items-center gap-3 rounded-2xl border border-accent/35 bg-surface p-4 text-left active:scale-[0.99] transition-transform">
            <span className="h-11 w-11 shrink-0 rounded-xl bg-accent/12 text-accent flex items-center justify-center"><Dumbbell size={20} /></span>
            <span className="min-w-0 flex-1"><span className="block text-sm font-semibold text-ink">Тренировки и прогресс</span><span className="mt-1 block text-xs text-muted">На этой неделе: {workoutCount} из {weeklyWorkoutGoal} · подходы и сравнение с прошлыми сессиями</span></span>
            <ChevronRight size={18} className="shrink-0 text-faint" />
          </button>
        </section>

        {/* Ритм недели */}
        <section>
          <div className="flex items-center justify-between mb-2">
            <h2 className="text-md font-semibold text-ink">Ритм за неделю</h2>
            <span className="text-xs text-faint tabular-nums">
              {avgRitm} из 6
            </span>
          </div>
          <div className="rounded-2xl border border-line bg-surface p-4">
            <div
              role="img"
              aria-label={`Привычки по дням: ${allDays.map((d) => `${d.label} ${d.done} из ${d.total}`).join(", ")}`}
              className="flex items-end gap-2 h-[104px]"
            >
              {allDays.map((day) => {
                const pct = day.total > 0 ? Math.round((day.done / day.total) * 100) : 0;
                return (
                  <div key={day.id} className="flex-1 h-full flex flex-col items-center justify-end gap-2">
                    <div className="flex-1 w-full flex items-end justify-center">
                      <div
                        className={`w-2 flex items-end justify-center ${day.isToday ? "bg-accent" : "bg-sage/40"}`}
                        style={{ height: `${pct}%` }}
                      />
                    </div>
                    <span
                      className={`text-xs tabular-nums ${day.isToday ? "text-ink font-medium" : "text-faint"}`}
                    >
                      {day.label}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        </section>

        {/* Календарь привычек */}
        <section>
          <div className="flex items-center justify-between mb-3">
            <div>
              <h2 className="text-md font-semibold text-ink">Календарь привычек</h2>
              <p className="text-xs text-faint">Нажмите на день, чтобы отметить привычки</p>
            </div>
            <div className="flex items-center gap-2">
              <button type="button" aria-label="Предыдущий месяц" className="p-2 rounded-lg border border-line" onClick={() => setCalendarMonth(m => new Date(m.getFullYear(), m.getMonth() - 1, 1))}>‹</button>
              <span className="min-w-[108px] text-center text-xs font-medium capitalize">{monthLabel}</span>
              <button type="button" aria-label="Следующий месяц" className="p-2 rounded-lg border border-line" onClick={() => setCalendarMonth(m => new Date(m.getFullYear(), m.getMonth() + 1, 1))}>›</button>
            </div>
          </div>
          <div className="rounded-2xl border border-line bg-surface p-4">
            <div className="grid grid-cols-7 gap-2 mb-2 text-center text-[10px] text-faint">{["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"].map(d => <span key={d}>{d}</span>)}</div>
            <div className="grid grid-cols-7 gap-2">
              {calendarDays.map((day, i) => {
                if (day === null) return <span key={`empty-${i}`} />;
                const key = dateKey(day);
                const done = habits.filter(h => history[key]?.[h.id]).length;
                const ratio = habits.length ? done / habits.length : 0;
                const shade = ratio === 0 ? "#f0f2ef" : `rgba(34, 139, 83, ${0.2 + ratio * 0.75})`;
                return <button key={key} type="button" aria-label={`${day}: ${done} из ${habits.length} привычек`} onClick={() => setSelectedDate(key)} className="aspect-square rounded-xl flex flex-col items-center justify-center border border-black/5 text-xs font-medium text-ink transition-transform active:scale-95" style={{ backgroundColor: shade }}><span>{day}</span>{done > 0 && <span className="text-[9px] opacity-75">{done}/{habits.length}</span>}</button>;
              })}
            </div>
            <div className="mt-3 flex items-center justify-end gap-1.5 text-[10px] text-faint"><span>Нет отметок</span>{[0.2, 0.4, 0.6, 0.8, 0.95].map(opacity => <span key={opacity} className="h-3 w-3 rounded-sm" style={{ backgroundColor: `rgba(34, 139, 83, ${opacity})` }} />)}<span>Все выполнены</span></div>
          </div>
          {selectedDate && <div className="fixed inset-0 z-[70] bg-black/50 flex items-end justify-center" onClick={() => setSelectedDate(null)}><section role="dialog" aria-modal="true" aria-label="Отметки привычек за день" onClick={e => e.stopPropagation()} className="w-full max-w-[480px] rounded-t-2xl bg-raised p-5 pb-[calc(20px+var(--safe-bottom))]"><div className="flex justify-between items-center mb-4"><h3 className="font-semibold capitalize">{new Date(`${selectedDate}T12:00:00`).toLocaleDateString("ru-RU", { day: "numeric", month: "long", year: "numeric" })}</h3><button type="button" className="text-accent" onClick={() => setSelectedDate(null)}>Готово</button></div><div className="space-y-2">{habits.map(h => <label key={h.id} className="flex items-center gap-3 rounded-xl border border-line p-3"><input type="checkbox" className="accent-green-700 h-5 w-5" checked={Boolean(history[selectedDate]?.[h.id])} onChange={e => setCompletion(selectedDate, h.id, e.target.checked)} /><h4 className="text-sm">{h.title}</h4></label>)}</div></section></div>}
        </section>

        {/* Привычки */}
        <section>
          <div className="flex items-center justify-between mb-2">
            <h2 className="text-md font-semibold text-ink">Привычки</h2>
            <span className="text-xs text-faint tabular-nums">
              {todayDone} из {todayTotal} сегодня
            </span>
          </div>
          <ul className="divide-y divide-line">
            {habits.map((habit) => {
              const noteCount = noteCounts[habit.id] ?? 0;
              return (
                <li key={habit.id} className="flex items-center gap-1 py-1">
                  <button
                    type="button"
                    aria-pressed={habit.done}
                    className="min-w-0 flex-1 py-2.5 flex items-center gap-3 text-left active:scale-[0.985] transition-transform"
                    onClick={() => onToggleHabit(habit.id)}
                  >
                    <habit.Icon
                      size={18}
                      className={habit.done ? "text-sage shrink-0" : "text-muted shrink-0"}
                    />
                    <div className="min-w-0 flex-1">
                      <h3 className="text-sm font-medium text-ink line-clamp-1">
                        {habit.title}
                      </h3>
                      <p
                        className={`text-xs flex flex-wrap items-center gap-x-1.5 ${
                          habit.done ? "text-muted" : "text-faint"
                        }`}
                      >
                        <span>
                          {habit.streak} {pluralRu(habit.streak, "день", "дня", "дней")} подряд
                        </span>
                        {noteCount > 0 && (
                          <span className="text-accent">
                            · {noteCount}{" "}
                            {pluralRu(noteCount, "заметка", "заметки", "заметок")}
                          </span>
                        )}
                      </p>
                    </div>
                    <div className={`h-6 w-6 shrink-0 rounded-full flex items-center justify-center ${habit.done ? "bg-sage" : "border border-muted/40 bg-transparent"}`}>
                      {habit.done && <Check size={12} strokeWidth={2.5} className="text-base" />}
                    </div>
                  </button>
                  <button
                    type="button"
                    aria-label={`Открыть привычку «${habit.title}»`}
                    onClick={() => onOpenHabit(habit.id)}
                    className="h-10 w-9 shrink-0 flex items-center justify-center rounded-xl text-accent/85 hover:text-accent active:scale-95 transition-colors"
                  >
                    <ChevronRight size={18} />
                  </button>
                </li>
              );
            })}
          </ul>
        </section>

        {/* Неделя в цифрах */}
        <section>
          <h2 className="text-md font-semibold text-ink mb-2">Неделя в цифрах</h2>
          <div className="grid grid-cols-2 gap-3">
            <StatTile label="Задач выполнено" value={String(todayDoneTasks)} tone="text-accent" />
            <StatTile label="Задач в списке" value={String(tasks.length)} tone="text-sage" />
            <StatTile label="Привычек отмечено" value={String(totalDone)} tone="text-sage" />
            <StatTile
              label="Лучшая серия"
              value={`${maxStreak} ${pluralRu(maxStreak, "день", "дня", "дней")}`}
              Icon={Flame}
              tone="text-accent"
              className="col-span-2"
            />
          </div>
        </section>

        {/* ─── Экранное время ─── */}
        <section>
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-md font-semibold text-ink">Экранное время</h2>
            <div className="flex gap-2">
              <div className="flex items-center gap-1 text-xs text-muted">
                <span className="text-faint">Период:</span>
                <div className="flex rounded-lg border border-line bg-surface overflow-hidden">
                  {PERIODS.map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => setPeriod(p.id)}
                      className={`px-2.5 py-1 text-xs transition-colors ${
                        period === p.id
                          ? "bg-accent text-onaccent"
                          : "text-muted hover:text-ink"
                      }`}
                    >
                      {p.label}
                    </button>
                  ))}
                </div>
              </div>
              <div className="flex items-center gap-1 text-xs text-muted">
                <span className="text-faint">Устройство:</span>
                <div className="flex rounded-lg border border-line bg-surface overflow-hidden">
                  {DEVICES.map((d) => (
                    <button
                      key={d.id}
                      type="button"
                      onClick={() => setDeviceFilter(d.id)}
                      className={`px-2.5 py-1 text-xs transition-colors ${
                        deviceFilter === d.id
                          ? "bg-accent text-onaccent"
                          : "text-muted hover:text-ink"
                      }`}
                    >
                      {d.label}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>

          {screenError && (
            <div className="rounded-xl border border-line bg-accent/10 p-3 mb-4 flex items-start gap-2 text-xs text-clay">
              <span>⚠️</span>
              <span>{screenError}</span>
            </div>
          )}

          {!screenLoading && screenTime && (
            <>
              {/* Итого */}
              <div className="mb-4 rounded-2xl border border-line bg-surface p-4 flex items-center justify-between">
                <div>
                  <span className="text-xs text-faint block">Всего за период</span>
                  <div className="flex items-center gap-2 text-2xl font-semibold text-ink">
                    {formatSeconds(screenTime.total_seconds)}
                    <span className="text-xs text-muted">{screenTime.total_minutes} мин · лимит {periodLimitMinutes} мин</span>
                  </div>
                </div>
                {changeLabel && (
                  <div className={`flex items-center gap-1 text-xs font-medium ${changeLabel.tone}`}>
                    <changeLabel.Icon size={12} />
                    <span>{changeLabel.sign}{changeLabel.value}% vs прошлый период</span>
                  </div>
                )}
              </div>

              {/* По устройствам */}
              <div className="mb-4">
                <h3 className="text-xs text-faint mb-2">По устройствам</h3>
                <div className="grid grid-cols-2 gap-3">
                  {byDevice.length > 0 ? (
                    byDevice.map((d) => (
                      <div
                        key={d.device}
                        className="rounded-xl border border-line bg-surface p-3 flex items-center gap-3"
                      >
                        <div className="w-8 h-8 rounded-lg bg-accent/10 flex items-center justify-center text-accent shrink-0">
                          <d.icon size={14} strokeWidth={1.6} />
                        </div>
                        <div>
                          <div className="text-xs font-medium text-ink">{d.label}</div>
                          <div className="text-xs text-muted">{formatSeconds(d.seconds)}</div>
                        </div>
                      </div>
                    ))
                  ) : (
                    <div className="text-xs text-muted">Нет данных</div>
                  )}
                </div>
              </div>

              {/* По категориям */}
              <div className="mb-4">
                <h3 className="text-xs text-faint mb-2">По категориям</h3>
                <div className="space-y-2">
                  {screenTime.by_category.length > 0 ? (
                    screenTime.by_category.map((cat) => {
                      const pct =
                        screenTime.total_seconds > 0
                          ? Math.round((cat.duration_seconds / screenTime.total_seconds) * 100)
                          : 0;
                      return (
                        <div
                          key={`${cat.device}-${cat.category}`}
                          className="flex items-center gap-3"
                        >
                          <span className="w-[120px] shrink-0 text-xs text-ink">
                            {cat.category_label}
                          </span>
                          <div className="flex-1 h-[8px] bg-line rounded-full overflow-hidden">
                            <div
                              className="h-full bg-accent rounded-full"
                              style={{ width: `${pct}%` }}
                            />
                          </div>
                          <span className="w-20 shrink-0 text-xs text-muted text-right tabular-nums">
                            {formatSeconds(cat.duration_seconds)} ({pct}%)
                          </span>
                        </div>
                      );
                    })
                  ) : (
                    <div className="text-xs text-muted">Нет данных</div>
                  )}
                </div>
              </div>

              {screenLoading && (
                <div className="text-xs text-muted text-center py-2">Загрузка…</div>
              )}
            </>
          )}

          {screenLoading && !screenTime && (
            <div className="text-xs text-muted text-center py-4">Загрузка экранного времени…</div>
          )}
        </section>
      </div>

      <div style={{ height: `calc(112px + var(--safe-bottom))` }} />
    </div>
  );
}
