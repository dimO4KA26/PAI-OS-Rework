import { describe, expect, it } from 'vitest'
import type { EntryOut } from '../api/types'
import { filterBaseEntries, formatEntryPrice } from '../lib/base'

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
