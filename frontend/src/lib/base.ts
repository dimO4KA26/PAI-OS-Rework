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

export interface EntryDetailSection {
  label: string
  value: string
}

function metadataTranscript(entry: EntryOut): string {
  const transcript = entry.metadata.transcript
  return typeof transcript === 'string' ? transcript : ''
}

function metadataSlideTexts(entry: EntryOut): string[] {
  if (!Array.isArray(entry.metadata.slide_texts)) return []
  return entry.metadata.slide_texts
    .filter((item): item is string => typeof item === 'string')
    .map((item) => item.trim())
    .filter(Boolean)
}

/** True when the whole value is just one bare http(s) link, nothing else. */
export function isBareUrlText(value: string | null | undefined): boolean {
  return /^https?:\/\/\S+$/i.test((value ?? '').trim())
}

/**
 * Remove lines that are exactly the entry URL. Old video cards stored the
 * link as the first line of ``content``; the user note and the transcript
 * around it must stay untouched.
 */
export function cleanVideoContent(content: string, url: string | null | undefined): string {
  const target = (url ?? '').trim()
  if (!target) return content.trim()
  return content
    .split('\n')
    .filter((line) => line.trim() !== target)
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

/**
 * Sections of the entry details sheet, in display order.
 *
 * Non-video entries keep the historical order and set exactly. Video
 * entries get the clean card: «Выжимка» (never a bare link), then a single
 * «Содержимое» with the cleaned content/transcript (never a second
 * «Транскрипт» block, never the duplicated URL line from old cards), and
 * «Описание» only when it does not repeat the title.
 */
export function entryDetailSections(entry: EntryOut): EntryDetailSection[] {
  const transcript = metadataTranscript(entry)
  if (entry.kind !== 'video') {
    return [
      { label: 'Выжимка', value: entry.summary },
      { label: 'Содержимое', value: entry.content },
      { label: 'Описание', value: entry.description ?? '' },
      { label: 'Заметка', value: entry.note ?? '' },
      { label: 'Обзор фильма', value: entry.overview ?? '' },
      { label: 'Транскрипт', value: transcript },
    ].filter((section) => Boolean(section.value?.trim()))
  }

  const sections: EntryDetailSection[] = []
  const entryUrl = (entry.url ?? '').trim()
  const summary = (entry.summary ?? '').trim()
  if (summary && summary !== entryUrl && !isBareUrlText(summary)) {
    sections.push({ label: 'Выжимка', value: summary })
  }

  let contentValue = cleanVideoContent(entry.content ?? '', entry.url)
  const transcriptText = transcript.trim()
  if (!contentValue) {
    const parts: string[] = []
    if (transcriptText) parts.push(transcriptText)
    const slidesText = metadataSlideTexts(entry).join('\n')
    if (slidesText && slidesText !== transcriptText) parts.push(slidesText)
    contentValue = parts.join('\n\n')
  } else if (transcriptText && !contentValue.includes(transcriptText)) {
    contentValue = `${contentValue}\n\n${transcriptText}`
  }
  if (contentValue.trim()) {
    sections.push({ label: 'Содержимое', value: contentValue })
  }

  const description = (entry.description ?? '').trim()
  if (
    description &&
    description !== entry.title.trim() &&
    description !== entryUrl &&
    !isBareUrlText(description)
  ) {
    sections.push({ label: 'Описание', value: description })
  }
  if (entry.note?.trim()) {
    sections.push({ label: 'Заметка', value: entry.note })
  }
  if (entry.overview?.trim()) {
    sections.push({ label: 'Обзор фильма', value: entry.overview })
  }
  return sections
}

/**
 * Short preview text under the card title. For other entries this is the
 * historical summary → content → description → note chain; for video a
 * bare URL (or the title repeated as description) is skipped so old cards
 * do not preview as a raw link.
 */
export function entryCardPreviewText(entry: EntryOut): string {
  if (entry.kind !== 'video') {
    return entry.summary || entry.content || entry.description || entry.note || 'Откройте, чтобы посмотреть детали'
  }
  const entryUrl = (entry.url ?? '').trim()
  const title = entry.title.trim()
  const candidates = [
    entry.summary,
    cleanVideoContent(entry.content ?? '', entry.url),
    entry.description ?? '',
    entry.note ?? '',
  ]
  for (const candidate of candidates) {
    const value = candidate.trim()
    if (value && value !== entryUrl && value !== title && !isBareUrlText(value)) {
      return candidate
    }
  }
  return 'Откройте, чтобы посмотреть детали'
}

/**
 * Comments shown in the entry details sheet. Video comments are hidden
 * entirely (including on cards saved before comments were disabled), so
 * old Reels/TikTok/Shorts cards keep showing only the clean sections;
 * every other kind keeps its comments exactly as stored.
 */
export function entryDetailComments(entry: EntryOut): string[] {
  if (entry.kind === 'video') return []
  if (!Array.isArray(entry.metadata.comments)) return []
  return entry.metadata.comments
    .map((comment) => {
      if (typeof comment === 'string') return comment
      if (!comment || typeof comment !== 'object') return null
      const text = (comment as Record<string, unknown>).text
      return typeof text === 'string' ? text : null
    })
    .filter((comment): comment is string => Boolean(comment))
}

function metadataString(entry: EntryOut, key: string): string {
  const value = entry.metadata[key]
  return typeof value === 'string' ? value : ''
}

function metadataErrorText(entry: EntryOut): string {
  const direct = metadataString(entry, 'enrichment_error')
  if (direct) return direct
  // Fallback shape: enrichment_errors: { metadata: { message: '…' } }.
  const errors = entry.metadata.enrichment_errors
  if (!errors || typeof errors !== 'object' || Array.isArray(errors)) return ''
  const step = (errors as Record<string, unknown>).metadata
  if (typeof step === 'string') return step
  if (step && typeof step === 'object' && !Array.isArray(step)) {
    const message = (step as Record<string, unknown>).message
    return typeof message === 'string' ? message : ''
  }
  return ''
}

/**
 * Short Russian reason for a failed video card with no other text to show
 * (e.g. a YouTube Shorts card blocked by the "not a bot" check). Returns
 * null for non-video entries and for cards that did not fail, so callers
 * keep their usual empty text there.
 */
export function failedVideoMessage(entry: EntryOut): string | null {
  if (entry.kind !== 'video') return null
  if (metadataString(entry, 'enrichment_status') !== 'failed') return null
  const error = metadataErrorText(entry).toLowerCase()
  if (error.includes('not a bot') || error.includes('sign in')) {
    return 'YouTube запросил проверку «не бот» на сервере. Можно открыть оригинал или подключить cookies в настройках сервера.'
  }
  return 'Не удалось загрузить видео с платформы. Попробуй открыть оригинал.'
}

export function formatEntryPrice(entry: EntryOut): string {
  if (entry.price === null || !Number.isFinite(entry.price)) return 'Цена не указана'
  const price = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })
    .format(entry.price)
    .replace(/\u00a0/g, ' ')
  return entry.currency ? `${price} ${entry.currency}` : price
}
