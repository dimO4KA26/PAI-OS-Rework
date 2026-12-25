import type { BaseCategory, EntryOut } from '../api/types'

export const BASE_TABS: ReadonlyArray<{ id: BaseCategory; label: string }> = [
  { id: 'recent', label: 'Недавние' },
  { id: 'video', label: 'Видео' },
  { id: 'movie', label: 'Фильмы' },
  { id: 'product', label: 'Товары' },
]

function normalizeSearch(value: string): string {
  return value.trim().toLocaleLowerCase('ru-RU')
}

function metadataSearchText(entry: EntryOut): string {
  const transcript = entry.metadata.transcript
  if (typeof transcript === 'string') return transcript
  const comments = entry.metadata.comments
  if (!Array.isArray(comments)) return ''
  return comments
    .map((comment) => {
      if (typeof comment === 'string') return comment
      if (!comment || typeof comment !== 'object') return ''
      const record = comment as Record<string, unknown>
      return typeof record.text === 'string' ? record.text : ''
    })
    .join(' ')
}

/**
 * Pure client-side predicate used after the real /entries request. The API
 * performs the category/FTS filtering; this also makes the visible result
 * deterministic while a deferred search value is catching up.
 */
export function filterBaseEntries(
  entries: ReadonlyArray<EntryOut>,
  category: BaseCategory = 'recent',
  query = '',
): EntryOut[] {
  const normalizedQuery = normalizeSearch(query)
  return entries.filter((entry) => {
    if (category !== 'recent' && entry.kind !== category) return false
    if (!normalizedQuery) return true
    const haystack = normalizeSearch(
      [
        entry.title,
        entry.content,
        entry.summary,
        entry.url ?? '',
        entry.note ?? '',
        entry.description ?? '',
        entry.overview ?? '',
        entry.genres.join(' '),
        entry.tags.join(' '),
        metadataSearchText(entry),
      ].join(' '),
    )
    return haystack.includes(normalizedQuery)
  })
}

export function entryKindLabel(kind: EntryOut['kind']): string {
  switch (kind) {
    case 'video':
      return 'Видео'
    case 'movie':
      return 'Фильм'
    case 'product':
      return 'Товар'
    case 'note':
      return 'Заметка'
    default:
      return 'Запись'
  }
}

export function entryStatusLabel(status: string | null): string | null {
  switch (status) {
    case 'want':
      return 'Хочу'
    case 'watched':
      return 'Посмотрел'
    case 'bought':
      return 'Купил'
    default:
      return status
  }
}

export function formatEntryPrice(entry: EntryOut): string {
  if (entry.price === null || !Number.isFinite(entry.price)) return 'Цена не указана'
  const price = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })
    .format(entry.price)
    .replace(/\u00a0/g, ' ')
  return entry.currency ? `${price} ${entry.currency}` : price
}
