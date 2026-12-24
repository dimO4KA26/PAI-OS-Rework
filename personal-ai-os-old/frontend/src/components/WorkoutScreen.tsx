import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeft,
  BrainCircuit,
  Check,
  ChevronDown,
  Plus,
  Timer,
  X,
} from "lucide-react";
import {
  activeWorkoutTitle,
  DEFAULT_BODYWEIGHT,
  demoWorkoutHistory,
  EXERCISES,
  getExercise,
  getWorkoutStartedAt,
  workoutElapsedSeconds,
  type ExerciseDef,
  type WorkoutSession,
  type WorkoutSet,
} from "../data/workoutDemo";
import {
  computeTotals,
  evaluateWorkout,
  type EvalTone,
  type WorkoutEvaluation,
} from "../lib/workoutAi";
import {
  formatClock,
  formatDateLabel,
  formatNumber,
  pluralRu,
} from "../lib/format";
import { haptic } from "../lib/telegram";
import type { Notify } from "./Toast";
import { api } from "../lib/api";

const WORKOUT_KEY = "pai.workout.v1";

interface WorkoutStore {
  bodyweight: number;
  history: WorkoutSession[];
  activeSets: WorkoutSet[];
}

const TONE_TEXT: Record<EvalTone, string> = {
  accent: "text-accent",
  sage: "text-sage",
  sky: "text-sky",
  clay: "text-clay",
  ink: "text-ink",
};

const TONE_DOT: Record<EvalTone, string> = {
  accent: "bg-accent",
  sage: "bg-sage",
  sky: "bg-sky",
  clay: "bg-clay",
  ink: "bg-ink",
};

function loadWorkoutStore(): WorkoutStore {
  const fallback: WorkoutStore = {
    bodyweight: DEFAULT_BODYWEIGHT,
    history: demoWorkoutHistory,
    activeSets: [],
  };
  try {
    const raw = localStorage.getItem(WORKOUT_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw) as Partial<WorkoutStore>;
    const bodyweight =
      typeof parsed.bodyweight === "number" &&
      parsed.bodyweight >= 30 &&
      parsed.bodyweight <= 250
        ? parsed.bodyweight
        : DEFAULT_BODYWEIGHT;
    const history = Array.isArray(parsed.history)
      ? parsed.history.filter(
          (s) => s && typeof s === "object" && Array.isArray(s.sets),
        )
      : fallback.history;
    const activeSets = Array.isArray(parsed.activeSets)
      ? parsed.activeSets.filter(
          (s) => s && typeof s === "object" && typeof s.exerciseId === "string",
        )
      : [];
    return { bodyweight, history, activeSets };
  } catch {
    return fallback;
  }
}

function makeId(prefix: string): string {
  return `${prefix}_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
}

function parseRuNumber(value: string): number {
  return Number(value.replace(",", ".").trim());
}

function describeSet(set: WorkoutSet, bodyweight: number): string {
  const exercise = getExercise(set.exerciseId);
  if (exercise.bodyweight) {
    if (set.weight > 0) {
      return `+${formatNumber(set.weight, 2)} кг (итого ${formatNumber(bodyweight + set.weight)} кг) × ${set.reps}`;
    }
    return `Свой вес ${formatNumber(bodyweight)} кг × ${set.reps}`;
  }
  return `${formatNumber(set.weight, 2)} кг × ${set.reps}`;
}

function EvalDetail({
  evaluation,
  showFootnote = true,
}: {
  evaluation: WorkoutEvaluation;
  showFootnote?: boolean;
}) {
  return (
    <div>
      <div className="grid grid-cols-2 gap-2">
        {evaluation.metrics.map((metric) => (
          <div
            key={metric.id}
            className="rounded-xl border border-line bg-raised p-3 flex flex-col gap-0.5 min-w-0"
          >
            <span className="text-xs text-muted">{metric.label}</span>
            <span
              className={`text-md font-semibold tabular-nums leading-snug break-words ${TONE_TEXT[metric.tone]}`}
            >
              {metric.value}
            </span>
            {metric.sub && (
              <span className="text-xs text-faint leading-snug">{metric.sub}</span>
            )}
          </div>
        ))}
      </div>

      <div className="mt-4 space-y-2">
        {evaluation.insights.map((insight) => (
          <div key={insight.id} className="flex gap-2 text-xs leading-relaxed">
            <span
              className={`mt-1.5 h-1.5 w-1.5 rounded-full shrink-0 ${TONE_DOT[insight.tone]}`}
              aria-hidden="true"
            />
            <span className="text-muted">{insight.text}</span>
          </div>
        ))}
      </div>

      {evaluation.recommendations.length > 0 && (
        <div className="mt-4 pt-4 border-t border-line">
          <p className="text-xs font-medium text-ink mb-2">Что сделать дальше</p>
          <ul className="space-y-1.5">
            {evaluation.recommendations.map((recommendation, index) => (
              <li key={index} className="flex gap-2 text-xs text-muted leading-relaxed">
                <span className="text-accent shrink-0" aria-hidden="true">→</span>
                <span>{recommendation}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {showFootnote && (
        <p className="mt-4 text-xs text-faint leading-relaxed">
          Учитывает вес тела, добавку, тоннаж, RPE, длительность и историю.
          Демо-логика оценки; обученная модель — после подключения бэкенда.
        </p>
      )}
    </div>
  );
}

function ServerAiReview({ session }: { session: WorkoutSession }) {
  const review = session.aiEvaluation;
  if (!review) return null;
  const status = {
    improving: "Есть признаки прогресса",
    stable: "Результат стабилен",
    declining: "Показатели снизились",
    insufficient_data: "Пока недостаточно данных",
  }[review.progress];
  return (
    <div className="mt-4 rounded-xl border border-sage/30 bg-sage/5 p-3">
      <p className="text-xs font-semibold text-sage">Оценка модели на сервере · {session.aiModel ?? "AI"}</p>
      <p className="mt-1 text-sm font-medium text-ink">{status}</p>
      <p className="mt-1 text-xs leading-relaxed text-muted">{review.summary}</p>
      {review.evidence.length > 0 && <ul className="mt-2 space-y-1">{review.evidence.map((item, i) => <li key={i} className="text-xs text-muted">• {item}</li>)}</ul>}
      {review.recommendations.length > 0 && <div className="mt-3"><p className="text-xs font-medium text-ink">Рекомендации</p><ul className="mt-1 space-y-1">{review.recommendations.map((item, i) => <li key={i} className="text-xs text-muted">→ {item}</li>)}</ul></div>}
      {review.caveats.length > 0 && <p className="mt-2 text-[11px] text-faint">Ограничения: {review.caveats.join(" · ")}</p>}
    </div>
  );
}

export function WorkoutScreen({
  onClose,
  notify,
  initData,
  initialBodyweight,
  exerciseIds,
  onBodyweightChange,
}: {
  onClose: () => void;
  notify: Notify;
  initData?: string;
  initialBodyweight?: number;
  exerciseIds?: string[];
  onBodyweightChange?: (weight: number) => void;
}) {
  const [store] = useState(loadWorkoutStore);
  const availableExercises = EXERCISES.filter(exercise => !exerciseIds || exerciseIds.includes(exercise.id));
  const startBodyweight = initialBodyweight ?? store.bodyweight;
  const [bodyweight, setBodyweight] = useState(startBodyweight);
  const [bodyweightDraft, setBodyweightDraft] = useState(String(startBodyweight));
  const [history, setHistory] = useState<WorkoutSession[]>(initData ? [] : store.history);
  const [historyLoading, setHistoryLoading] = useState(Boolean(initData));
  const [sets, setSets] = useState<WorkoutSet[]>(store.activeSets);
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const [exerciseId, setExerciseId] = useState(availableExercises[0]?.id ?? EXERCISES[0].id);
  const [weightDraft, setWeightDraft] = useState("0");
  const [repsDraft, setRepsDraft] = useState("8");
  const [rpeDraft, setRpeDraft] = useState("8");
  const [formError, setFormError] = useState<string | null>(null);

  const [elapsed, setElapsed] = useState(() =>
    workoutElapsedSeconds(getWorkoutStartedAt()),
  );

  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!initData) return;
    let cancelled = false;
    api.workouts(initData).then(({ items }) => {
      if (!cancelled) setHistory(items as WorkoutSession[]);
    }).catch(() => {
      if (!cancelled) notify("Не удалось загрузить тренировки с сервера; показана локальная копия", { kind: "default" });
    }).finally(() => { if (!cancelled) setHistoryLoading(false); });
    return () => { cancelled = true; };
  }, [initData, notify]);

  useEffect(() => {
    const startedAt = getWorkoutStartedAt();
    const id = setInterval(() => {
      setElapsed(workoutElapsedSeconds(startedAt));
    }, 1000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onCloseRef.current();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      document.body.style.overflow = previous;
      window.removeEventListener("keydown", onKey);
    };
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem(
        WORKOUT_KEY,
        JSON.stringify({ bodyweight, history, activeSets: sets }),
      );
    } catch {
      // Игнорируем: состояние останется в памяти на время сессии.
    }
  }, [bodyweight, history, sets]);

  const currentExercise = getExercise(exerciseId);
  const liveTotals = computeTotals(sets, bodyweight);
  const parsedWeightDraft = parseRuNumber(weightDraft);

  const liveEvaluation = useMemo(
    () =>
      sets.length > 0
        ? evaluateWorkout({
            sets,
            bodyweight,
            durationMin: elapsed / 60,
            history,
          })
        : null,
    [sets, bodyweight, elapsed, history],
  );

  const sortedHistory = useMemo(
    () => [...history].sort((a, b) => b.createdAt - a.createdAt),
    [history],
  );

  const latestSession = sortedHistory[0] ?? null;
  const latestEvaluation = useMemo(() => {
    if (!latestSession) return null;
    return evaluateWorkout({
      sets: latestSession.sets,
      bodyweight: latestSession.bodyweight,
      durationMin: latestSession.durationMin,
      history: history.filter((h) => h.createdAt < latestSession.createdAt),
    });
  }, [latestSession, history]);

  const shownEvaluation = liveEvaluation ?? latestEvaluation;
  const evaluationIsLive = liveEvaluation !== null;

  const handleBodyweightChange = (value: string) => {
    setBodyweightDraft(value);
    const parsed = parseRuNumber(value);
    if (Number.isFinite(parsed) && parsed >= 30 && parsed <= 250) {
      setBodyweight(Math.round(parsed * 10) / 10);
    }
  };

  const commitBodyweight = () => {
    const parsed = parseRuNumber(bodyweightDraft);
    if (!Number.isFinite(parsed) || parsed < 30 || parsed > 250) {
      setBodyweightDraft(String(bodyweight));
    } else {
      const rounded = Math.round(parsed * 10) / 10;
      setBodyweight(rounded);
      setBodyweightDraft(String(rounded));
      onBodyweightChange?.(rounded);
    }
  };

  const addSet = () => {
    const exercise = getExercise(exerciseId);
    const weight = weightDraft.trim() === "" ? 0 : parseRuNumber(weightDraft);
    const reps = parseRuNumber(repsDraft);
    const rpe = rpeDraft.trim() === "" ? 8 : parseRuNumber(rpeDraft);

    if (!Number.isFinite(weight) || weight < 0 || weight > 500) {
      setFormError("Укажите вес от 0 до 500 кг.");
      return;
    }
    if (!exercise.bodyweight && weight <= 0) {
      setFormError(`Для упражнения «${exercise.name}» укажите вес снаряда больше 0.`);
      return;
    }
    if (!Number.isInteger(reps) || reps < 1 || reps > 100) {
      setFormError("Повторы — целое число от 1 до 100.");
      return;
    }
    if (!Number.isFinite(rpe) || rpe < 1 || rpe > 10) {
      setFormError("Тяжесть RPE — число от 1 до 10.");
      return;
    }

    setSets((prev) => [
      ...prev,
      {
        id: makeId("set"),
        exerciseId: exercise.id,
        weight: Math.round(weight * 100) / 100,
        reps,
        rpe: Math.round(rpe * 10) / 10,
      },
    ]);
    setFormError(null);
    haptic("light");
  };

  const removeSet = (id: string) => {
    setSets((prev) => prev.filter((s) => s.id !== id));
    haptic("light");
  };

  const selectExercise = (next: ExerciseDef) => {
    if (next.id === exerciseId) return;
    const wasBodyweight = currentExercise.bodyweight;
    const draftWeight = parseRuNumber(weightDraft);
    setExerciseId(next.id);
    setFormError(null);
    if (next.bodyweight) {
      // Для упражнений с весом тела поле означает добавку: по умолчанию 0.
      if (!wasBodyweight || !(draftWeight > 0)) setWeightDraft("0");
    } else if (wasBodyweight || !(draftWeight > 0)) {
      // Для штанги поле означает вес снаряда: подставляем рабочий минимум.
      setWeightDraft("20");
    }
  };

  const finishWorkout = async () => {
    if (sets.length === 0) return;
    const durationMin = Math.max(1, Math.round(elapsed / 60));
    const session: WorkoutSession = {
      id: makeId("session"),
      createdAt: Date.now(),
      durationMin,
      bodyweight,
      sets,
    };
    const evaluation = evaluateWorkout({
      sets,
      bodyweight,
      durationMin,
      history,
    });
    setHistory((prev) => [...prev, session].sort((a, b) => a.createdAt - b.createdAt));
    setSets([]);
    setExpandedId(session.id);
    if (initData) {
      try {
        const saved = await api.createWorkout(initData, session);
        setHistory(prev => prev.map(item => item.id === saved.id ? saved as WorkoutSession : item));
        notify(saved.aiEvaluation
          ? `Тренировка сохранена · ИИ: ${saved.aiEvaluation.summary}`
          : "Тренировка сохранена на сервере; ИИ-модель недоступна, оценку можно получить после настройки AI API.");
      } catch {
        notify("Не удалось сохранить тренировку на сервере. Копия оставлена на устройстве.");
      }
    } else {
      notify(`Тренировка сохранена локально · эвристическая оценка ${formatNumber(evaluation?.score ?? 0, 1)}/10`);
    }
    haptic("success");
  };

  return (
    <div
      className="fixed inset-0 z-50 flex justify-center bg-black/75"
      role="dialog"
      aria-modal="true"
      aria-label={activeWorkoutTitle}
    >
      <div className="relative w-full max-w-[480px] h-dvh overflow-y-auto graphite-pattern">
        <header className="sticky top-0 z-10 flex items-center gap-2 px-4 h-[56px] header-safe border-b border-line bg-base">
          <button
            type="button"
            aria-label="Назад"
            onClick={onClose}
            className="h-10 w-10 -ml-2 shrink-0 flex items-center justify-center rounded-full text-ink active:scale-[0.95] transition-transform"
          >
            <ArrowLeft size={20} />
          </button>
          <div className="min-w-0 flex-1">
            <p className="text-xs text-faint leading-none mb-1">Тренировка</p>
            <h1 className="text-sm min-[380px]:text-md font-semibold text-ink leading-none truncate">
              {activeWorkoutTitle}
            </h1>
          </div>
          <span className="flex items-center gap-1.5 rounded-full border border-accent/35 bg-accent/12 px-2.5 h-8 text-xs font-semibold text-accent tabular-nums shrink-0">
            <Timer size={13} className="shrink-0" />
            {formatClock(elapsed)}
          </span>
        </header>

        <div className="px-4 pt-4 pb-10 space-y-8">
          <section>
            <div className="flex items-center justify-between mb-2">
              <h2 className="text-md font-semibold text-ink">Сессия</h2>
              <span className="flex items-center gap-1.5 text-xs text-accent">
                <span className="h-1.5 w-1.5 rounded-full bg-accent" aria-hidden="true" />
                идёт сейчас
              </span>
            </div>
            <div className="rounded-2xl border border-line bg-surface p-4">
              <div className="grid grid-cols-3 divide-x divide-line">
                <div className="px-2 pl-0 min-w-0">
                  <p className="text-xs text-muted">Подходов</p>
                  <p className="mt-0.5 text-lg font-semibold text-ink tabular-nums">
                    {liveTotals.totalSets}
                  </p>
                </div>
                <div className="px-2 min-w-0">
                  <p className="text-xs text-muted">Повторов</p>
                  <p className="mt-0.5 text-lg font-semibold text-ink tabular-nums">
                    {liveTotals.totalReps}
                  </p>
                </div>
                <div className="px-2 min-w-0">
                  <p className="text-xs text-muted">Тоннаж</p>
                  <p className="mt-0.5 text-lg font-semibold text-accent tabular-nums whitespace-nowrap">
                    {formatNumber(liveTotals.volume)}
                    <span className="text-xs font-medium text-muted"> кг</span>
                  </p>
                </div>
              </div>
              <div className="mt-3 pt-3 border-t border-line flex items-center justify-between gap-3">
                <label htmlFor="workout-bodyweight" className="text-xs text-muted min-w-0">
                  Свой вес
                  <span className="block text-faint mt-0.5">
                    учитывается в подтягиваниях и отжиманиях
                  </span>
                </label>
                <div className="flex items-center gap-1.5 shrink-0">
                  <input
                    id="workout-bodyweight"
                    aria-label="Свой вес, кг"
                    type="text"
                    inputMode="decimal"
                    value={bodyweightDraft}
                    onChange={(event) => handleBodyweightChange(event.target.value)}
                    onBlur={commitBodyweight}
                    className="w-16 h-9 rounded-lg border border-line bg-base px-2 text-right text-sm text-ink tabular-nums"
                  />
                  <span className="text-xs text-muted">кг</span>
                </div>
              </div>
            </div>
          </section>

          <section>
            <div className="flex items-center justify-between mb-2">
              <h2 className="text-md font-semibold text-ink">Добавить подход</h2>
              <span className="text-xs text-faint">вес · повторы · RPE</span>
            </div>
            <div className="rounded-2xl border border-line bg-surface p-4">
              <div className="flex gap-2 overflow-x-auto no-scrollbar -mx-1 px-1 pb-1">
                {availableExercises.map((exercise) => {
                  const active = exercise.id === exerciseId;
                  return (
                    <button
                      key={exercise.id}
                      type="button"
                      aria-pressed={active}
                      onClick={() => selectExercise(exercise)}
                      className={`shrink-0 h-9 rounded-full border px-3.5 text-xs font-medium transition-colors ${
                        active
                          ? "border-accent bg-accent/15 text-accent"
                          : "border-line bg-base text-muted"
                      }`}
                    >
                      {exercise.name}
                    </button>
                  );
                })}
              </div>

              <div className="mt-3 grid grid-cols-3 gap-2">
                <label className="flex flex-col gap-1 text-xs text-muted min-w-0">
                  {currentExercise.bodyweight ? "Добавка, кг" : "Вес, кг"}
                  <input
                    aria-label={
                      currentExercise.bodyweight
                        ? "Добавка к весу тела, кг"
                        : "Вес снаряда, кг"
                    }
                    type="text"
                    inputMode="decimal"
                    value={weightDraft}
                    onChange={(event) => {
                      setWeightDraft(event.target.value);
                      setFormError(null);
                    }}
                    className="h-11 w-full rounded-xl border border-line bg-base px-3 text-sm text-ink tabular-nums"
                  />
                </label>
                <label className="flex flex-col gap-1 text-xs text-muted min-w-0">
                  Повторы
                  <input
                    aria-label="Повторы"
                    type="text"
                    inputMode="numeric"
                    value={repsDraft}
                    onChange={(event) => {
                      setRepsDraft(event.target.value);
                      setFormError(null);
                    }}
                    className="h-11 w-full rounded-xl border border-line bg-base px-3 text-sm text-ink tabular-nums"
                  />
                </label>
                <label className="flex flex-col gap-1 text-xs text-muted min-w-0">
                  Тяжесть
                  <input
                    aria-label="Тяжесть RPE"
                    type="text"
                    inputMode="decimal"
                    value={rpeDraft}
                    onChange={(event) => {
                      setRpeDraft(event.target.value);
                      setFormError(null);
                    }}
                    className="h-11 w-full rounded-xl border border-line bg-base px-3 text-sm text-ink tabular-nums"
                  />
                </label>
              </div>

              <p className="mt-2 text-xs text-faint leading-relaxed">
                {currentExercise.bodyweight
                  ? Number.isFinite(parsedWeightDraft) && parsedWeightDraft > 0
                    ? `Нагрузка на повтор: ${formatNumber(bodyweight + parsedWeightDraft)} кг (свой вес ${formatNumber(bodyweight)} кг + ${formatNumber(parsedWeightDraft, 2)} кг).`
                    : `Свой вес ${formatNumber(bodyweight)} кг на повтор. Добавка 0 — упражнение без дополнительного веса.`
                  : "Вес снаряда за один повтор."}
              </p>

              {formError && (
                <p role="alert" className="mt-2 text-xs text-clay leading-relaxed">
                  {formError}
                </p>
              )}

              <button
                type="button"
                onClick={addSet}
                className="mt-3 w-full h-11 rounded-xl bg-accent text-onaccent text-sm font-semibold flex items-center justify-center gap-1.5 active:scale-[0.985] transition-transform"
              >
                <Plus size={16} strokeWidth={2.5} />
                Добавить подход
              </button>
            </div>
          </section>

          <section>
            <div className="flex items-center justify-between mb-2">
              <h2 className="text-md font-semibold text-ink">Подходы сессии</h2>
              <span className="text-xs text-faint tabular-nums">{sets.length}</span>
            </div>
            {sets.length === 0 ? (
              <div className="rounded-2xl border border-line bg-surface p-4 text-sm text-muted">
                Добавьте первый подход — он появится здесь и попадёт в расчёт ИИ-тренера.
              </div>
            ) : (
              <ul className="divide-y divide-line rounded-2xl border border-line bg-surface px-4">
                {sets.map((set, index) => (
                  <li key={set.id} className="py-3 flex items-center gap-3">
                    <span className="h-6 w-6 shrink-0 rounded-full bg-raised text-xs text-muted flex items-center justify-center tabular-nums">
                      {index + 1}
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-medium text-ink">
                        {getExercise(set.exerciseId).name}
                      </p>
                      <p className="text-xs text-muted leading-snug tabular-nums">
                        {describeSet(set, bodyweight)} · RPE {formatNumber(set.rpe, 1)}
                      </p>
                    </div>
                    <button
                      type="button"
                      aria-label={`Удалить подход ${index + 1}`}
                      onClick={() => removeSet(set.id)}
                      className="h-9 w-9 shrink-0 flex items-center justify-center rounded-xl text-faint hover:text-clay transition-colors"
                    >
                      <X size={16} />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section>
            <div className="flex items-center justify-between gap-2 mb-2">
              <h2 className="flex items-center gap-1.5 text-md font-semibold text-ink whitespace-nowrap">
                <BrainCircuit size={17} className="text-accent shrink-0" />
                ИИ-тренер PAI
              </h2>
              <span className="text-xs text-faint text-right leading-snug">
                {evaluationIsLive
                  ? "в реальном времени"
                  : latestSession
                    ? formatDateLabel(latestSession.createdAt)
                    : "демо-оценка"}
              </span>
            </div>

            {shownEvaluation ? (
              <div className="rounded-2xl border border-accent/30 bg-surface p-4">
                <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-2">
                  <div className="min-w-0">
                    <p className="text-xs text-muted">
                      {evaluationIsLive ? "Оценка текущей сессии" : "Оценка тренировки"}
                    </p>
                    <p className="flex items-baseline gap-1">
                      <span className="text-3xl font-semibold text-accent tabular-nums">
                        {formatNumber(shownEvaluation.score, 1)}
                      </span>
                      <span className="text-sm text-faint">/ 10</span>
                    </p>
                  </div>
                  <span className="shrink-0 rounded-full bg-accent/12 px-2.5 py-1 text-xs font-medium text-accent whitespace-nowrap">
                    {shownEvaluation.verdict}
                  </span>
                </div>
                <p className="mt-2 text-sm text-muted leading-relaxed">
                  {shownEvaluation.summary}
                </p>
                <div className="mt-4">
                  <EvalDetail evaluation={shownEvaluation} />
                </div>
              </div>
            ) : (
              <div className="rounded-2xl border border-line bg-surface p-4 text-sm text-muted leading-relaxed">
                Добавьте первый подход — ассистент оценит нагрузку, прогресс и даст
                рекомендации.
              </div>
            )}
            {!evaluationIsLive && latestSession && <ServerAiReview session={latestSession} />}
          </section>

          <button
            type="button"
            disabled={sets.length === 0}
            onClick={finishWorkout}
            className="w-full h-12 rounded-xl bg-accent text-onaccent text-sm font-semibold flex items-center justify-center gap-2 active:scale-[0.985] transition-transform disabled:opacity-35 disabled:pointer-events-none"
          >
            <Check size={17} strokeWidth={2.5} />
            Завершить тренировку
          </button>

          <section>
            <div className="flex items-center justify-between mb-2">
              <h2 className="text-md font-semibold text-ink">История</h2>
              <span className="text-xs text-faint tabular-nums">
                {historyLoading ? "Загрузка…" : <>{sortedHistory.length} {pluralRu(sortedHistory.length, "тренировка", "тренировки", "тренировок")}</>}
              </span>
            </div>
            <div className="space-y-2">
              {sortedHistory.length === 0 ? (
                <div className="rounded-2xl border border-line bg-surface p-4 text-sm text-muted">
                  Завершённые тренировки появятся здесь.
                </div>
              ) : (
                sortedHistory.map((session) => {
                  const totals = computeTotals(session.sets, session.bodyweight);
                  const evaluation = evaluateWorkout({
                    sets: session.sets,
                    bodyweight: session.bodyweight,
                    durationMin: session.durationMin,
                    history: history.filter((h) => h.createdAt < session.createdAt),
                  });
                  const open = expandedId === session.id;
                  return (
                    <div
                      key={session.id}
                      className="rounded-2xl border border-line bg-surface overflow-hidden"
                    >
                      <button
                        type="button"
                        aria-expanded={open}
                        onClick={() => setExpandedId(open ? null : session.id)}
                        className="w-full p-4 flex items-center gap-3 text-left active:scale-[0.99] transition-transform"
                      >
                        <div className="min-w-0 flex-1">
                          <p className="text-sm font-medium text-ink">
                            {formatDateLabel(session.createdAt)}
                          </p>
                          <p className="text-xs text-muted tabular-nums mt-0.5">
                            {session.durationMin} мин · {totals.totalSets}{" "}
                            {pluralRu(totals.totalSets, "подход", "подхода", "подходов")} ·{" "}
                            {formatNumber(totals.volume)} кг
                          </p>
                        </div>
                        {evaluation && (
                          <span className="shrink-0 rounded-full bg-accent/12 px-2.5 py-1 text-xs font-semibold text-accent tabular-nums">
                            {formatNumber(evaluation.score, 1)}
                          </span>
                        )}
                        <ChevronDown
                          size={16}
                          className={`shrink-0 text-faint transition-transform ${
                            open ? "rotate-180" : ""
                          }`}
                        />
                      </button>
                      {open && evaluation && (
                        <div className="px-4 pb-4 pt-4 border-t border-line space-y-4">
                          <div className="space-y-2">
                            {session.sets.map((set, index) => (
                              <div
                                key={set.id}
                                className="flex items justify-between gap-3 text-xs"
                              >
                                <span className="text-muted leading-snug">
                                  {index + 1}. {getExercise(set.exerciseId).name} ·{" "}
                                  {describeSet(set, session.bodyweight)}
                                </span>
                                <span className="shrink-0 text-faint tabular-nums">
                                  RPE {formatNumber(set.rpe, 1)}
                                </span>
                              </div>
                            ))}
                          </div>
                          <ServerAiReview session={session} />
                          <div className="rounded-xl border border-line bg-raised p-3">
                            <p className="text-xs font-medium text-accent mb-2">
                              {evaluation.verdict}
                            </p>
                            <EvalDetail evaluation={evaluation} showFootnote={false} />
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
