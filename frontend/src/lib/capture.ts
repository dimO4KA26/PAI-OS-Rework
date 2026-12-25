import { getReadableErrorMessage, isApiError } from '../api/client'

const VIDEO_HOSTS = [
  'tiktok.com',
  'instagram.com',
  'youtube.com',
  'youtu.be',
  'youtube-nocookie.com',
  'youtube.googleapis.com',
] as const

const PHOTO_MIME = new Set([
  'image/jpeg',
  'image/png',
  'image/webp',
  'image/gif',
  'image/heic',
  'image/heif',
])

const VOICE_MIME = new Set([
  'audio/ogg',
  'audio/mpeg',
  'audio/mp4',
  'audio/x-m4a',
  'audio/wav',
  'audio/x-wav',
  'audio/webm',
  'audio/aac',
  'audio/opus',
])

export const MAX_PHOTO_BYTES = 8 * 1024 * 1024
export const MAX_VOICE_BYTES = 15 * 1024 * 1024

function hostnameMatches(hostname: string, domain: string): boolean {
  const host = hostname.toLowerCase().replace(/^www\./, '')
  return host === domain || host.endsWith(`.${domain}`)
}

export function isSupportedVideoUrl(value: string): boolean {
  try {
    const url = new URL(value.trim())
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return false
    return VIDEO_HOSTS.some((domain) => hostnameMatches(url.hostname, domain))
  } catch {
    return false
  }
}

/** Client-side validation mirrors the real captures API; the server remains authoritative. */
export function validateCaptureLink(value: string, kind: 'link' | 'video'): string | null {
  const cleaned = value.trim()
  if (!cleaned) return 'Введите ссылку'
  let url: URL
  try {
    url = new URL(cleaned)
  } catch {
    return 'Введите корректную ссылку, начиная с http:// или https://'
  }
  if (url.protocol !== 'https:' && url.protocol !== 'http:') {
    return 'Поддерживаются только http:// и https://'
  }
  if (!url.hostname || url.username || url.password) return 'Эта ссылка не поддерживается'
  if (kind === 'video' && !isSupportedVideoUrl(cleaned)) {
    return 'Видео поддерживает только TikTok, Instagram и YouTube. Для остальных ссылок выберите «Ссылка».'
  }
  return null
}

export function validateUploadFile(
  kind: 'photo' | 'voice',
  file: File | null,
): string | null {
  if (!file) return kind === 'photo' ? 'Выберите фото' : 'Запишите голос'
  const mime = file.type.split(';', 1)[0].trim().toLowerCase()
  const allowed = kind === 'photo' ? PHOTO_MIME : VOICE_MIME
  if (!allowed.has(mime)) {
    return kind === 'photo'
      ? 'Поддерживаются JPEG, PNG, WebP, GIF, HEIC и HEIF'
      : 'Поддерживаются OGG, MP3, M4A, WAV, WebM, AAC и Opus'
  }
  const maxBytes = kind === 'photo' ? MAX_PHOTO_BYTES : MAX_VOICE_BYTES
  if (file.size > maxBytes) {
    return kind === 'photo' ? 'Фото не должно быть больше 8 МБ' : 'Голос не должен быть больше 15 МБ'
  }
  if (file.size === 0) return 'Файл пуст'
  return null
}

/** Human-readable toast for the capture that was just created. */
export function captureSuccessMessage(source: string): string {
  if (source === 'video') return 'Видео отправлено на обработку'
  if (source === 'link') return 'Ссылка сохранена'
  if (source === 'photo') return 'Фото отправлено на обработку'
  if (source === 'voice') return 'Голос отправлен на транскрипцию'
  return 'Запись отправлена на обработку'
}

export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 КБ'
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} КБ`
  return `${(bytes / (1024 * 1024)).toFixed(1).replace('.', ',')} МБ`
}

export function getCaptureErrorMessage(error: unknown): string {
  const detail = isApiError(error) ? error.detail : null
  if (detail?.includes('Unsupported video platform')) {
    return 'Это видео не поддерживается. Выберите TikTok, Instagram или YouTube, либо сохраните ссылку как обычную.'
  }
  if (detail?.includes('Unsupported file type')) return 'Формат файла не поддерживается сервером'
  if (detail?.includes('File is too large')) return 'Файл слишком большой'
  if (detail?.includes('File is empty')) return 'Файл пуст'
  if (detail?.includes('text is required')) return 'Введите текст'
  if (detail?.includes('URL is required')) return 'Введите ссылку'
  if (detail?.includes('URL is not allowed')) return 'Сервер не разрешил этот адрес. Проверьте ссылку.'
  if (isApiError(error)) return getReadableErrorMessage(error)
  if (error instanceof Error && error.message.trim()) return error.message
  return 'Не удалось сохранить запись. Попробуйте ещё раз'
}
