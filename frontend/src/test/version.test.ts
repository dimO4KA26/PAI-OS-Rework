import { describe, expect, it } from 'vitest'
import type { HealthResponse } from '../api/types'
import { resolveAppVersionDisplay } from '../lib/version'

const sampleBuild = {
  version: '0.8.0',
  sha: 'd3abfd7',
  date: '2026-12-24',
}

describe('resolveAppVersionDisplay', () => {
  it('prefers real backend /api/health response when available', () => {
    const health: HealthResponse = {
      status: 'ok',
      version: '0.8.0',
      app_version: '0.8.0',
      APP_VERSION: '0.8.0',
      sha: 'abcdef1',
      SHA: 'abcdef1',
      date: '2026-12-25',
      build_date: '2026-12-25',
    }
    expect(resolveAppVersionDisplay(health, sampleBuild)).toEqual({
      version: '0.8.0',
      sha: 'abcdef1',
      date: '2026-12-25',
      source: 'backend',
      label: 'v0.8.0 · abcdef1',
    })
  })

  it('falls back to build-time VERSION + git SHA when backend is offline', () => {
    expect(resolveAppVersionDisplay(null, sampleBuild)).toEqual({
      version: '0.8.0',
      sha: 'd3abfd7',
      date: '2026-12-24',
      source: 'build',
      label: 'v0.8.0 · d3abfd7',
    })
  })

  it('omits unknown SHA instead of showing fake placeholders', () => {
    const result = resolveAppVersionDisplay(null, {
      version: '0.8.0',
      sha: 'unknown',
      date: null,
    })
    expect(result.sha).toBeNull()
    expect(result.label).toBe('v0.8.0')
  })
})
