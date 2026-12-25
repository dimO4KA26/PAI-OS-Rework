import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

const frontendDir = fileURLToPath(new URL('.', import.meta.url))
const repoRoot = resolve(frontendDir, '..')

function readVersionFromRepo(): string {
  try {
    return readFileSync(resolve(repoRoot, 'VERSION'), 'utf-8').trim()
  } catch {
    return '0.0.0'
  }
}

function readGitShortSha(): string {
  try {
    return execFileSync('git', ['-C', repoRoot, 'rev-parse', '--short=7', 'HEAD'], {
      encoding: 'utf-8',
      timeout: 3000,
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim()
  } catch {
    return 'unknown'
  }
}

function readGitCommitDate(): string {
  try {
    return execFileSync('git', ['-C', repoRoot, 'show', '-s', '--format=%cs', 'HEAD'], {
      encoding: 'utf-8',
      timeout: 3000,
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim()
  } catch {
    return ''
  }
}

const appVersion = readVersionFromRepo()
const buildSha = readGitShortSha()
const buildDate = readGitCommitDate()
const devBackendTarget = process.env.VITE_DEV_API_PROXY || 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  define: {
    __APP_VERSION__: JSON.stringify(appVersion),
    __BUILD_SHA__: JSON.stringify(buildSha),
    __BUILD_DATE__: JSON.stringify(buildDate),
  },
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: false,
    allowedHosts: true,
    proxy: {
      '/api': {
        target: devBackendTarget,
        changeOrigin: true,
      },
    },
  },
  preview: {
    host: '0.0.0.0',
    port: 4173,
    strictPort: false,
    allowedHosts: true,
    proxy: {
      '/api': {
        target: devBackendTarget,
        changeOrigin: true,
      },
    },
  },
  test: {
    environment: 'node',
    include: ['src/**/*.test.ts'],
    globals: true,
  },
})
