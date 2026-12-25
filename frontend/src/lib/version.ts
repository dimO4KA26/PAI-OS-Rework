import type { HealthResponse } from '../api/types'

export interface BuildVersionConfig {
  version: string
  sha: string
  date: string | null
}

export interface VersionDisplay {
  version: string
  sha: string | null
  date: string | null
  source: 'backend' | 'build' | 'unknown'
  label: string
}

function cleanSha(raw: string | null | undefined): string | null {
  if (!raw) return null
  const trimmed = raw.trim()
  if (!trimmed || trimmed.toLowerCase() === 'unknown') return null
  return trimmed.slice(0, 7)
}

export function resolveAppVersionDisplay(
  health: HealthResponse | null | undefined,
  buildConfig: BuildVersionConfig,
): VersionDisplay {
  const backendVersion = health?.app_version || health?.version || null
  const backendSha = cleanSha(health?.sha || health?.SHA)

  if (backendVersion && backendVersion.trim()) {
    const version = backendVersion.trim()
    const sha = backendSha ?? cleanSha(buildConfig.sha)
    const date = health?.build_date || health?.date || buildConfig.date || null
    return {
      version,
      sha,
      date,
      source: 'backend',
      label: sha ? `v${version} · ${sha}` : `v${version}`,
    }
  }

  const buildVersion = buildConfig.version?.trim()
  if (buildVersion && buildVersion !== '0.0.0') {
    const sha = cleanSha(buildConfig.sha)
    return {
      version: buildVersion,
      sha,
      date: buildConfig.date || null,
      source: 'build',
      label: sha ? `v${buildVersion} · ${sha}` : `v${buildVersion}`,
    }
  }

  return {
    version: buildVersion || '—',
    sha: cleanSha(buildConfig.sha),
    date: buildConfig.date || null,
    source: 'unknown',
    label: buildVersion && buildVersion !== '0.0.0' ? `v${buildVersion}` : 'Версия недоступна',
  }
}
