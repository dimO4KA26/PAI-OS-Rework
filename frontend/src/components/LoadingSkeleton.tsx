import { cn } from '../lib/cn'

export function SkeletonBlock({ className }: { className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={cn('animate-pulse rounded-xl bg-[#232832]/75', className)}
    />
  )
}

export function TodaySkeleton() {
  return (
    <div className="space-y-4" aria-label="Загрузка экрана Сегодня">
      <div className="grid grid-cols-2 gap-3">
        <div className="rounded-2xl border border-[#232832] bg-[#14171D] p-3.5">
          <SkeletonBlock className="h-3.5 w-20" />
          <div className="mt-3 flex items-center justify-center py-2">
            <SkeletonBlock className="h-20 w-20 rounded-full" />
          </div>
          <SkeletonBlock className="mt-2 h-3 w-24" />
        </div>
        <div className="rounded-2xl border border-[#232832] bg-[#14171D] p-3.5">
          <SkeletonBlock className="h-3.5 w-24" />
          <div className="mt-3 flex items-center justify-center py-2">
            <SkeletonBlock className="h-20 w-20 rounded-full" />
          </div>
          <SkeletonBlock className="mt-2 h-3 w-28" />
        </div>
      </div>

      <div className="rounded-2xl border border-[#232832] bg-[#14171D] p-4 space-y-3">
        <SkeletonBlock className="h-4 w-28" />
        <SkeletonBlock className="h-10 w-full" />
        <SkeletonBlock className="h-10 w-full" />
        <SkeletonBlock className="h-10 w-5/6" />
      </div>

      <div className="rounded-2xl border border-[#232832] bg-[#14171D] p-4 space-y-3">
        <SkeletonBlock className="h-4 w-24" />
        <div className="flex gap-2">
          <SkeletonBlock className="h-9 w-24 rounded-full" />
          <SkeletonBlock className="h-9 w-28 rounded-full" />
          <SkeletonBlock className="h-9 w-20 rounded-full" />
        </div>
      </div>
    </div>
  )
}

export function PlanListSkeleton() {
  return (
    <div className="space-y-2.5" aria-label="Загрузка списка задач">
      {[0, 1, 2].map((idx) => (
        <div
          key={idx}
          className="flex items-center gap-3 rounded-2xl border border-[#232832] bg-[#14171D] px-3.5 py-3.5"
        >
          <SkeletonBlock className="h-5 w-5 shrink-0 rounded-lg" />
          <div className="flex-1 space-y-2">
            <SkeletonBlock className="h-4 w-3/4" />
            <SkeletonBlock className="h-3 w-24" />
          </div>
          <SkeletonBlock className="h-7 w-7 rounded-lg" />
        </div>
      ))}
    </div>
  )
}
