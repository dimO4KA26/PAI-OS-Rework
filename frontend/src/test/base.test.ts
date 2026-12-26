import { describe, expect, it } from 'vitest'
import type { EntryOut } from '../api/types'
import {
  cleanVideoContent,
  entryCardPreviewText,
  entryDetailComments,
  entryDetailSections,
  failedVideoMessage,
  filterBaseEntries,
  formatEntryPrice,
} from '../lib/base'

function entry(overrides: Partial<EntryOut> = {}): EntryOut {
  return {
    id: 1,
    kind: 'note',
    source: 'base',
    title: 'Идея',
    content: '',
    summary: '',
    url: null,
    status: null,
    rating: null,
    note: null,
    poster_url: null,
    year: null,
    genres: [],
    overview: null,
    vote_average: null,
    price: null,
    currency: null,
    image_url: null,
    description: null,
    tags: [],
    tmdb_status: null,
    offers_checked_at: null,
    metadata: {},
    created_at: '2026-12-25T10:00:00Z',
    updated_at: '2026-12-25T10:00:00Z',
    ...overrides,
  }
}

describe('filterBaseEntries', () => {
  const entries = [
    entry({ id: 1, kind: 'video', title: 'Разбор видео', summary: 'TikTok' }),
    entry({ id: 2, kind: 'movie', title: 'Фильм', note: 'Посмотреть позже' }),
    entry({ id: 3, kind: 'product', title: 'Наушники', price: 1200, currency: 'MDL' }),
  ]

  it('filters by the real backend category', () => {
    expect(filterBaseEntries(entries, 'movie').map((item) => item.id)).toEqual([2])
    expect(filterBaseEntries(entries, 'video').map((item) => item.id)).toEqual([1])
  })

  it('searches titles, notes and metadata without fake matches', () => {
    expect(filterBaseEntries(entries, 'recent', 'позже').map((item) => item.id)).toEqual([2])
    expect(filterBaseEntries(entries, 'recent', 'наушники').map((item) => item.id)).toEqual([3])
    expect(filterBaseEntries(entries, 'recent', 'несуществующее')).toEqual([])
  })

  it('formats a real price without inventing a currency', () => {
    expect(formatEntryPrice(entries[2])).toBe('1 200 MDL')
    expect(formatEntryPrice(entry({ price: 10 }))).toBe('10')
    expect(formatEntryPrice(entry())).toBe('Цена не указана')
  })
})

const VIDEO_URL = 'https://www.tiktok.com/@user/video/7723288837308370215'

describe('entryDetailSections for video', () => {
  it('shows clean content once: no URL line, no duplicate transcript, no description repeating the title', () => {
    const sections = entryDetailSections(
      entry({
        kind: 'video',
        title: 'Короткое описание видео про пасту',
        url: VIDEO_URL,
        summary: '• Сварить пасту.\n• Сделать соус.',
        // Old card: the raw link was stored as the first content line and
        // the transcript also lived in metadata (shown twice before).
        content: `${VIDEO_URL}\n\nЧистая транскрибация про пасту`,
        description: 'Короткое описание видео про пасту',
        metadata: { transcript: 'Чистая транскрибация про пасту' },
      }),
    )
    expect(sections.map((section) => section.label)).toEqual(['Выжимка', 'Содержимое'])
    expect(sections[1].value).toBe('Чистая транскрибация про пасту')
  })

  it('hides a bare-link summary and still keeps the user note from old content', () => {
    const sections = entryDetailSections(
      entry({
        kind: 'video',
        title: 'Видео',
        url: VIDEO_URL,
        summary: VIDEO_URL,
        content: `${VIDEO_URL}\nМой комментарий\n\nТекст речи`,
        metadata: { transcript: 'Текст речи' },
      }),
    )
    expect(sections).toEqual([{ label: 'Содержимое', value: 'Мой комментарий\n\nТекст речи' }])
  })

  it('falls back to metadata transcript when content is empty after URL cleaning', () => {
    const article = entryDetailSections(
      entry({
        kind: 'video',
        title: 'Видео',
        url: VIDEO_URL,
        summary: '• Главная мысль.',
        content: VIDEO_URL,
        metadata: { transcript: 'Текст из metadata' },
      }),
    )
    expect(article).toEqual([
      { label: 'Выжимка', value: '• Главная мысль.' },
      { label: 'Содержимое', value: 'Текст из metadata' },
    ])
  })

  it('keeps a real description that differs from the title, after Содержимое', () => {
    const sections = entryDetailSections(
      entry({
        kind: 'video',
        title: 'Заголовок',
        url: VIDEO_URL,
        summary: '',
        content: 'Транскрибация',
        description: 'Отдельное описание автора',
        metadata: { transcript: 'Транскрибация' },
      }),
    )
    expect(sections.map((section) => section.label)).toEqual(['Содержимое', 'Описание'])
  })

  it('cleanVideoContent only drops the line matching the entry URL', () => {
    expect(cleanVideoContent(`хвост\n${VIDEO_URL}\nречь`, VIDEO_URL)).toBe('хвост\nречь')
    expect(cleanVideoContent('https://example.com/other\nречь', VIDEO_URL)).toBe(
      'https://example.com/other\nречь',
    )
  })
})

describe('entryDetailSections for non-video entries stays unchanged', () => {
  it('keeps the historical order including Транскрипт and Описание even if it repeats the title', () => {
    const sections = entryDetailSections(
      entry({
        kind: 'movie',
        title: 'Фильм',
        summary: 'Выжимка',
        content: 'Содержимое',
        description: 'Фильм',
        note: 'Заметка',
        overview: 'Обзор',
        metadata: { transcript: 'Транскрипт' },
      }),
    )
    expect(sections.map((section) => section.label)).toEqual([
      'Выжимка',
      'Содержимое',
      'Описание',
      'Заметка',
      'Обзор фильма',
      'Транскрипт',
    ])
  })

  it('keeps plain notes untouched', () => {
    const sections = entryDetailSections(
      entry({ kind: 'note', title: 'Идея', summary: 'Кратко', content: 'Полный текст' }),
    )
    expect(sections).toEqual([
      { label: 'Выжимка', value: 'Кратко' },
      { label: 'Содержимое', value: 'Полный текст' },
    ])
  })
})

describe('entryDetailComments', () => {
  const stored = [{ author: 'a', text: 'круто' }, 'второй комментарий']

  it('hides comments for video entries, even ones saved with comments', () => {
    expect(
      entryDetailComments(entry({ kind: 'video', metadata: { comments: stored } })),
    ).toEqual([])
  })

  it('keeps comments for other kinds unchanged', () => {
    expect(
      entryDetailComments(entry({ kind: 'note', metadata: { comments: stored } })),
    ).toEqual(['круто', 'второй комментарий'])
    expect(entryDetailComments(entry({ kind: 'note', metadata: {} }))).toEqual([])
  })
})

describe('failedVideoMessage', () => {
  it('explains the YouTube not-a-bot wall on a failed video card', () => {
    const message = failedVideoMessage(
      entry({
        kind: 'video',
        url: 'https://www.youtube.com/shorts/abc123',
        metadata: {
          enrichment_status: 'failed',
          enrichment_error: "ERROR: Sign in to confirm you're not a bot",
        },
      }),
    )
    expect(message).toContain('YouTube запросил проверку «не бот» на сервере')
    expect(message).toContain('cookies')
    expect(failedVideoMessage(
      entry({
        kind: 'video',
        metadata: {
          enrichment_status: 'failed',
          enrichment_errors: { metadata: { message: '...not a bot...' } },
        },
      }),
    )).toContain('не бот')
  })

  it('falls back to a generic reason for other failed videos', () => {
    expect(
      failedVideoMessage(
        entry({
          kind: 'video',
          metadata: { enrichment_status: 'failed', enrichment_error: 'yt-dlp is not installed' },
        }),
      ),
    ).toBe('Не удалось загрузить видео с платформы. Попробуй открыть оригинал.')
  })

  it('stays null for non-video entries and non-failed videos', () => {
    expect(
      failedVideoMessage(
        entry({ kind: 'note', metadata: { enrichment_status: 'failed', enrichment_error: 'not a bot' } }),
      ),
    ).toBeNull()
    expect(
      failedVideoMessage(entry({ kind: 'video', metadata: { enrichment_status: 'done' } })),
    ).toBeNull()
    expect(failedVideoMessage(entry({ kind: 'video', metadata: {} }))).toBeNull()
  })
})

describe('entryCardPreviewText', () => {
  it('does not preview an old video card as a raw URL', () => {
    const text = entryCardPreviewText(
      entry({
        kind: 'video',
        title: 'Короткое описание',
        url: VIDEO_URL,
        summary: VIDEO_URL,
        content: `${VIDEO_URL}\n\nЧистая транскрибация`,
      }),
    )
    expect(text).toBe('Чистая транскрибация')
    expect(text).not.toContain(VIDEO_URL)
  })

  it('keeps the historical preview chain for other entries', () => {
    expect(entryCardPreviewText(entry({ kind: 'note', summary: 'Кратко', content: 'Текст' }))).toBe(
      'Кратко',
    )
    expect(entryCardPreviewText(entry({ kind: 'movie', content: 'Текст фильма' }))).toBe(
      'Текст фильма',
    )
  })
})
