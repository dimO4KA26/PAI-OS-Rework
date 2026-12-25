import { describe, expect, it } from 'vitest'
import {
  captureSuccessMessage,
  isSupportedVideoUrl,
  validateCaptureLink,
  validateUploadFile,
} from '../lib/capture'

describe('capture validation', () => {
  it('accepts only the real video platforms', () => {
    expect(isSupportedVideoUrl('https://www.youtube.com/watch?v=abc')).toBe(true)
    expect(isSupportedVideoUrl('https://vt.tiktok.com/ZS123/')).toBe(true)
    expect(isSupportedVideoUrl('https://youtube.com.evil.example/watch')).toBe(false)
    expect(isSupportedVideoUrl('https://vimeo.com/123')).toBe(false)
  })

  it('returns a clear error for an unsupported video link', () => {
    expect(validateCaptureLink('https://vimeo.com/123', 'video')).toContain('TikTok')
    expect(validateCaptureLink('https://example.com/article', 'link')).toBeNull()
    expect(validateCaptureLink('not a url', 'link')).toContain('корректную')
  })

  it('checks upload type and size before multipart request', () => {
    const photo = { type: 'image/jpeg', size: 100 } as File
    const voice = { type: 'audio/webm', size: 100 } as File
    expect(validateUploadFile('photo', photo)).toBeNull()
    expect(validateUploadFile('voice', voice)).toBeNull()
    expect(validateUploadFile('photo', { ...photo, type: 'application/pdf' })).toContain('JPEG')
    expect(validateUploadFile('voice', { ...voice, size: 16 * 1024 * 1024 })).toContain('15 МБ')
  })
})


describe('captureSuccessMessage', () => {
  it('maps the resolved capture source to a Russian toast', () => {
    expect(captureSuccessMessage('video')).toBe('Видео отправлено на обработку')
    expect(captureSuccessMessage('link')).toBe('Ссылка сохранена')
    expect(captureSuccessMessage('photo')).toBe('Фото отправлено на обработку')
    expect(captureSuccessMessage('voice')).toBe('Голос отправлен на транскрипцию')
    expect(captureSuccessMessage('text')).toBe('Запись отправлена на обработку')
    expect(captureSuccessMessage('anything-else')).toBe('Запись отправлена на обработку')
  })
})
