import { Activity, Dumbbell, Flame } from 'lucide-react'

/**
 * Minimal entry point for «Прогресс» in Этап 8a.
 * Full implementation (Тренировки + ИИ-тренер, Привычки + heatmap, Screen Time графики) arrives in Этап 8b.
 * Strictly no mock/fake metrics and no Gentler Streak scrub chart yet.
 */
export function ProgressScreen() {
  return (
    <section className="space-y-4">
      <header className="pt-1">
        <p className="text-xs font-medium text-[#9CA3AF]">Тренировки, привычки и экран</p>
        <h1 className="mt-0.5 text-2xl font-bold tracking-tight text-[#F3F4F6]">Прогресс</h1>
      </header>

      <div className="rounded-2xl border border-[#232832] bg-[#14171D] p-6 text-center">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl border border-[#232832] bg-[#0D0F12] text-[#34D399]">
          <Activity className="h-6 w-6" strokeWidth={1.7} />
        </div>
        <h2 className="mt-3.5 text-base font-semibold text-[#F3F4F6]">Раздел «Прогресс»</h2>
        <p className="mx-auto mt-1.5 max-w-xs text-sm leading-relaxed text-[#9CA3AF]">
          Полноценный экран тренировок, календаря привычек и детальной статистики Screen Time появится
          на этапе <span className="num text-[#F3F4F6]">8b</span>.
        </p>

        <div className="mt-5 space-y-2 text-left">
          <div className="flex items-center gap-2.5 rounded-xl border border-[#232832] bg-[#0D0F12] px-3 py-2.5 text-xs text-[#9CA3AF]">
            <Dumbbell className="h-4 w-4 shrink-0 text-[#34D399]/75" />
            <span>Тренировки и разбор ИИ-тренера</span>
          </div>
          <div className="flex items-center gap-2.5 rounded-xl border border-[#232832] bg-[#0D0F12] px-3 py-2.5 text-xs text-[#9CA3AF]">
            <Flame className="h-4 w-4 shrink-0 text-[#34D399]/75" />
            <span>Привычки и мини-календарь</span>
          </div>
        </div>
      </div>
    </section>
  )
}
