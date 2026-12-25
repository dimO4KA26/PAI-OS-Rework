import { Database, Layers } from 'lucide-react'

/**
 * Minimal entry point for «База» in Этап 8a.
 * Full implementation (Недавние/FTS, Видео, Фильмы TMDB, Товары Молдова) arrives in Этап 8b.
 * Strictly no mock/fake entries.
 */
export function BaseScreen() {
  return (
    <section className="space-y-4">
      <header className="pt-1">
        <p className="text-xs font-medium text-[#9CA3AF]">Справочник и сохранённое</p>
        <h1 className="mt-0.5 text-2xl font-bold tracking-tight text-[#F3F4F6]">База</h1>
      </header>

      <div className="rounded-2xl border border-[#232832] bg-[#14171D] p-6 text-center">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl border border-[#232832] bg-[#0D0F12] text-[#34D399]">
          <Database className="h-6 w-6" strokeWidth={1.7} />
        </div>
        <h2 className="mt-3.5 text-base font-semibold text-[#F3F4F6]">Раздел «База»</h2>
        <p className="mx-auto mt-1.5 max-w-xs text-sm leading-relaxed text-[#9CA3AF]">
          Полноценные разделы «Недавние», «Видео», «Фильмы» и «Товары» будут подключены на этапе{' '}
          <span className="num text-[#F3F4F6]">8b</span>.
        </p>

        <div className="mt-5 grid grid-cols-2 gap-2 text-left">
          {['Недавние', 'Видео', 'Фильмы', 'Товары'].map((label) => (
            <div
              key={label}
              className="flex items-center gap-2 rounded-xl border border-[#232832] bg-[#0D0F12] px-3 py-2.5 text-xs text-[#9CA3AF]"
            >
              <Layers className="h-3.5 w-3.5 text-[#9CA3AF]/70" />
              <span>{label}</span>
            </div>
          ))}
        </div>
      </div>
    </section>
  )
}
