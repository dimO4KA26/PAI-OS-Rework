import { useDeferredValue, useMemo, useState } from 'react'
import { motion } from 'framer-motion'
import {
  ChevronRight,
  Database,
  ExternalLink,
  FileText,
  Film,
  MessageSquare,
  Play,
  RefreshCw,
  Search,
  ShoppingBag,
  Star,
  X,
} from 'lucide-react'
import { useEntriesQuery } from '../api/queries'
import type { BaseCategory, EntryOut } from '../api/types'
import { BottomSheet } from '../components/BottomSheet'
import { EmptyState } from '../components/EmptyState'
import { ErrorState } from '../components/ErrorState'
import { SkeletonBlock } from '../components/LoadingSkeleton'
import { triggerHaptic } from '../api/telegram'
import {
  BASE_TABS,
  entryCardPreviewText,
  entryDetailSections,
  entryKindLabel,
  entryStatusLabel,
  filterBaseEntries,
  formatEntryPrice,
} from '../lib/base'
import { cn } from '../lib/cn'
import { formatDateShortRu, formatTimeRu } from '../lib/time'

const CATEGORY_ICONS: Record<BaseCategory, typeof Database> = {
  recent: Database,
  video: Play,
  movie: Film,
  product: ShoppingBag,
}

const EMPTY_COPY: Record<BaseCategory, { title: string; description: string }> = {
  recent: { title: 'В базе пока пусто', description: 'Сохранённые заметки, видео, фильмы и товары появятся здесь.' },
  video: { title: 'Видео пока нет', description: 'Добавьте ссылку на TikTok, Instagram или YouTube через кнопку «+».' },
  movie: { title: 'Фильмов пока нет', description: 'Сохраните фильм, и backend подтянет доступные данные TMDB.' },
  product: { title: 'Товаров пока нет', description: 'Добавьте товар через «+», чтобы увидеть его цену и ссылку.' },
}

export function BaseScreen() {
  const [category, setCategory] = useState<BaseCategory>('recent')
  const [search, setSearch] = useState('')
  const deferredSearch = useDeferredValue(search)
  const entriesQuery = useEntriesQuery(category, deferredSearch)
  const [selectedEntry, setSelectedEntry] = useState<EntryOut | null>(null)
  const [detailsOpen, setDetailsOpen] = useState(false)

  const entries = useMemo(
    () => filterBaseEntries(entriesQuery.data ?? [], category, deferredSearch),
    [entriesQuery.data, category, deferredSearch],
  )
  const CategoryIcon = CATEGORY_ICONS[category]
  const emptyCopy = EMPTY_COPY[category]

  const openEntry = (entry: EntryOut) => {
    triggerHaptic('selection')
    setSelectedEntry(entry)
    setDetailsOpen(true)
  }

  return (
    <section className="space-y-4">
      <header className="flex items-end justify-between gap-3 pt-1">
        <div>
          <p className="text-xs font-medium text-[#9CA3AF]">Справочник и сохранённое</p>
          <h1 className="mt-0.5 text-2xl font-bold tracking-tight text-[#F3F4F6]">База</h1>
        </div>
        <button
          type="button"
          aria-label="Обновить базу"
          disabled={entriesQuery.isFetching}
          onClick={() => void entriesQuery.refetch()}
          className="flex h-9 w-9 items-center justify-center rounded-xl border border-[#232832] bg-[#14171D] text-[#9CA3AF] transition-colors hover:text-[#34D399] disabled:opacity-50"
        >
          <RefreshCw className={cn('h-4 w-4', entriesQuery.isFetching && 'animate-spin')} />
        </button>
      </header>

      <label className="relative block" htmlFor="base-search">
        <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[#9CA3AF]" />
        <input
          id="base-search"
          type="search"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="Поиск по базе…"
          className="w-full rounded-2xl border border-[#232832] bg-[#14171D] py-3 pl-10 pr-10 text-sm text-[#F3F4F6] placeholder-[#9CA3AF] focus:border-[#34D399]"
        />
        {search && (
          <button
            type="button"
            aria-label="Очистить поиск"
            onClick={() => setSearch('')}
            className="absolute right-3 top-1/2 flex h-6 w-6 -translate-y-1/2 items-center justify-center rounded-lg text-[#9CA3AF] hover:text-[#F3F4F6]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </label>

      <div
        role="tablist"
        aria-label="Фильтр базы"
        className="grid grid-cols-4 gap-1 rounded-2xl border border-[#232832] bg-[#14171D] p-1"
      >
        {BASE_TABS.map((tab) => {
          const active = category === tab.id
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => {
                triggerHaptic('selection')
                setCategory(tab.id)
                setDetailsOpen(false)
              }}
              className={cn(
                'relative rounded-xl px-1 py-2.5 text-[11px] font-medium transition-colors sm:text-xs',
                active ? 'font-semibold text-[#0D0F12]' : 'text-[#9CA3AF] hover:text-[#F3F4F6]',
              )}
            >
              {active && (
                <motion.span
                  layoutId="base-tab-indicator"
                  transition={{ type: 'spring', stiffness: 420, damping: 34 }}
                  className="absolute inset-0 rounded-xl bg-[#34D399]"
                />
              )}
              <span className="relative z-10">{tab.label}</span>
            </button>
          )
        })}
      </div>

      <div className="flex items-center justify-between px-0.5 text-xs text-[#9CA3AF]">
        <span className="inline-flex items-center gap-1.5">
          <CategoryIcon className="h-3.5 w-3.5" />
          {BASE_TABS.find((tab) => tab.id === category)?.label}
        </span>
        {entriesQuery.isSuccess && <span className="num">{entries.length}</span>}
      </div>

      {entriesQuery.isPending && <BaseListSkeleton />}
      {entriesQuery.isError && (
        <ErrorState
          error={entriesQuery.error}
          onRetry={() => void entriesQuery.refetch()}
          isRetrying={entriesQuery.isFetching}
        />
      )}
      {entriesQuery.isSuccess && entries.length === 0 && (
        <EmptyState
          icon={search ? Search : CategoryIcon}
          title={search ? 'Ничего не найдено' : emptyCopy.title}
          description={search ? 'Попробуйте другой запрос или очистите поиск.' : emptyCopy.description}
          action={
            search ? (
              <button
                type="button"
                onClick={() => setSearch('')}
                className="rounded-xl border border-[#34D399]/35 bg-[#34D399]/12 px-3.5 py-1.5 text-xs font-semibold text-[#34D399]"
              >
                Очистить поиск
              </button>
            ) : undefined
          }
        />
      )}
      {entriesQuery.isSuccess && entries.length > 0 && (
        <div className="space-y-2.5">
          {entries.map((entry) => (
            <EntryCard key={entry.id} entry={entry} onOpen={() => openEntry(entry)} />
          ))}
        </div>
      )}

      <BottomSheet
        open={detailsOpen}
        onClose={() => setDetailsOpen(false)}
        title={selectedEntry?.title ?? 'Запись'}
        description={selectedEntry ? `${entryKindLabel(selectedEntry.kind)} · ${formatDateShortRu(selectedEntry.created_at)}` : undefined}
      >
        {selectedEntry && <EntryDetails entry={selectedEntry} />}
      </BottomSheet>
    </section>
  )
}

function BaseListSkeleton() {
  return (
    <div className="space-y-2.5" aria-label="Загрузка записи базы">
      {[0, 1, 2].map((index) => (
        <div key={index} className="flex items-center gap-3 rounded-2xl border border-[#232832] bg-[#14171D] p-3.5">
          <SkeletonBlock className="h-12 w-12 shrink-0 rounded-xl" />
          <div className="flex-1 space-y-2">
            <SkeletonBlock className="h-4 w-2/3" />
            <SkeletonBlock className="h-3 w-full" />
            <SkeletonBlock className="h-3 w-1/2" />
          </div>
        </div>
      ))}
    </div>
  )
}

function EntryCard({ entry, onOpen }: { entry: EntryOut; onOpen: () => void }) {
  const image = entry.poster_url || entry.image_url
  const status = entryStatusLabel(entry.status)
  return (
    <button
      type="button"
      onClick={onOpen}
      className="w-full rounded-2xl border border-[#232832] bg-[#14171D] p-3.5 text-left transition-colors hover:border-[#2E3543] hover:bg-[#191D25]"
    >
      <div className="flex items-start gap-3">
        {image ? (
          <img src={image} alt="" loading="lazy" className="h-14 w-12 shrink-0 rounded-xl border border-[#232832] object-cover" />
        ) : (
          <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl border border-[#232832] bg-[#0D0F12] text-[#34D399]">
            {entry.kind === 'movie' ? <Film className="h-5 w-5" /> : entry.kind === 'product' ? <ShoppingBag className="h-5 w-5" /> : entry.kind === 'video' ? <Play className="h-5 w-5" /> : <FileText className="h-5 w-5" />}
          </span>
        )}
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[10px] font-semibold uppercase tracking-wide text-[#9CA3AF]">{entryKindLabel(entry.kind)}</span>
            {status && <span className="rounded-full bg-[#34D399]/12 px-2 py-0.5 text-[10px] text-[#34D399]">{status}</span>}
            {entry.year && <span className="num text-[10px] text-[#9CA3AF]">{entry.year}</span>}
          </div>
          <h2
            className={cn(
              'mt-1 text-sm font-semibold text-[#F3F4F6]',
              // A video title is now a short description sentence: let it
              // wrap to two lines instead of cutting it to a single line.
              entry.kind === 'video' ? 'line-clamp-2 break-words' : 'truncate',
            )}
          >
            {entry.title}
          </h2>
          <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-[#9CA3AF]">
            {entryCardPreviewText(entry)}
          </p>
          {entry.kind === 'product' && (
            <p className="num mt-2 text-xs font-medium text-[#34D399]">{formatEntryPrice(entry)}</p>
          )}
          {entry.kind === 'movie' && entry.rating !== null && (
            <p className="num mt-2 inline-flex items-center gap-1 text-[11px] text-[#FBBF24]">
              <Star className="h-3 w-3" /> {entry.rating}/10
            </p>
          )}
        </div>
        <ChevronRight className="mt-1 h-4 w-4 shrink-0 text-[#9CA3AF]" />
      </div>
    </button>
  )
}

function EntryDetails({ entry }: { entry: EntryOut }) {
  const image = entry.poster_url || entry.image_url
  const status = entryStatusLabel(entry.status)
  const comments = Array.isArray(entry.metadata.comments)
    ? entry.metadata.comments
        .map((comment) => {
          if (typeof comment === 'string') return comment
          if (!comment || typeof comment !== 'object') return null
          const text = (comment as Record<string, unknown>).text
          return typeof text === 'string' ? text : null
        })
        .filter((comment): comment is string => Boolean(comment))
    : []
  // Video cards get the clean section set (no duplicated transcript, no
  // raw URL line, no «Описание» repeating the title); other kinds keep
  // their historical sections. See entryDetailSections in lib/base.
  const sections = entryDetailSections(entry)
  const urlButton = entry.url ? (
    <a href={entry.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-2 rounded-xl border border-[#34D399]/35 bg-[#34D399]/10 px-3.5 py-2.5 text-xs font-semibold text-[#34D399] hover:bg-[#34D399]/18">
      <ExternalLink className="h-4 w-4" />
      {entry.kind === 'video' ? 'Открыть оригинал' : 'Открыть ссылку'}
    </a>
  ) : null

  return (
    <div className="space-y-4">
      {image && <img src={image} alt={entry.title} className="max-h-64 w-full rounded-2xl border border-[#232832] object-cover" />}
      <div className="flex flex-wrap gap-2">
        <span className="rounded-full border border-[#232832] bg-[#0D0F12] px-2.5 py-1 text-[11px] text-[#9CA3AF]">{entryKindLabel(entry.kind)}</span>
        {status && <span className="rounded-full bg-[#34D399]/12 px-2.5 py-1 text-[11px] text-[#34D399]">{status}</span>}
        {entry.year && <span className="num rounded-full border border-[#232832] px-2.5 py-1 text-[11px] text-[#9CA3AF]">{entry.year}</span>}
        {entry.rating !== null && <span className="num inline-flex items-center gap-1 rounded-full bg-[#FBBF24]/10 px-2.5 py-1 text-[11px] text-[#FBBF24]"><Star className="h-3 w-3" />{entry.rating}/10</span>}
        {entry.kind === 'product' && <span className="num rounded-full bg-[#34D399]/12 px-2.5 py-1 text-[11px] text-[#34D399]">{formatEntryPrice(entry)}</span>}
      </div>

      {sections.length > 0 ? (
        <div className="space-y-3">
          {sections.map((section) => (
            <section key={section.label}>
              <h3 className="text-[11px] font-semibold uppercase tracking-wide text-[#9CA3AF]">{section.label}</h3>
              <p className="mt-1 whitespace-pre-wrap text-sm leading-relaxed text-[#F3F4F6]">{section.value}</p>
            </section>
          ))}
        </div>
      ) : (
        <p className="text-sm text-[#9CA3AF]">Дополнительного текста для этой записи нет.</p>
      )}

      {comments.length > 0 && (
        <section>
          <h3 className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-[#9CA3AF]"><MessageSquare className="h-3.5 w-3.5" />Комментарии</h3>
          <ul className="mt-2 space-y-2">
            {comments.map((comment, index) => <li key={`${index}-${comment.slice(0, 20)}`} className="rounded-xl bg-[#0D0F12] px-3 py-2 text-xs leading-relaxed text-[#F3F4F6]">{comment}</li>)}
          </ul>
        </section>
      )}

      {(entry.genres.length > 0 || entry.tags.length > 0) && (
        <div className="flex flex-wrap gap-1.5">
          {[...entry.genres, ...entry.tags].map((tag) => <span key={tag} className="rounded-lg bg-[#0D0F12] px-2 py-1 text-[11px] text-[#9CA3AF]">#{tag}</span>)}
        </div>
      )}

      {entry.kind !== 'video' && urlButton}
      <p className="num text-[11px] text-[#9CA3AF]">
        Сохранено: {formatDateShortRu(entry.created_at)}, {formatTimeRu(entry.created_at)}
      </p>
      {/* For video the original link is the very last element, after tags. */}
      {entry.kind === 'video' && urlButton}
    </div>
  )
}
