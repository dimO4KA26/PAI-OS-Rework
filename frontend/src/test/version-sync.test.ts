import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const testDir = fileURLToPath(new URL('.', import.meta.url))
const frontendDir = resolve(testDir, '../..')
const repoRoot = resolve(frontendDir, '..')

describe('version sync', () => {
  it('package.json version matches the root VERSION file', () => {
    const pkg = JSON.parse(readFileSync(resolve(frontendDir, 'package.json'), 'utf-8')) as {
      version: string
    }
    const rootVersion = readFileSync(resolve(repoRoot, 'VERSION'), 'utf-8').trim()
    expect(pkg.version).toBe(rootVersion)
  })
})
