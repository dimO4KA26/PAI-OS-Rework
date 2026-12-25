import { getInitDataRaw } from './telegram'

const RAW_BASE_URL = (import.meta.env.VITE_API_BASE_URL || '/api/v1').trim()

export const API_V1_BASE_URL = RAW_BASE_URL.replace(/\/+$/, '')

export const TELEGRAM_INIT_DATA_HEADER = 'X-Telegram-Init-Data'

export type ApiErrorCode =
  | 'MISSING_INIT_DATA'
  | 'UNAUTHORIZED'
  | 'FORBIDDEN'
  | 'HTTP_ERROR'
  | 'NETWORK_ERROR'
  | 'PARSE_ERROR'

export class ApiError extends Error {
  readonly status: number | null
  readonly code: ApiErrorCode
  readonly detail: string | null

  constructor(
    message: string,
    options: {
      status: number | null
      code: ApiErrorCode
      detail?: string | null
      cause?: unknown
    },
  ) {
    super(message, options.cause ? { cause: options.cause } : undefined)
    this.name = 'ApiError'
    this.status = options.status
    this.code = options.code
    this.detail = options.detail ?? null
  }
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError
}

export function isMissingInitDataError(error: unknown): boolean {
  return isApiError(error) && error.code === 'MISSING_INIT_DATA'
}

export function isAuthError(error: unknown): boolean {
  return (
    isApiError(error) &&
    (error.code === 'MISSING_INIT_DATA' ||
      error.code === 'UNAUTHORIZED' ||
      error.code === 'FORBIDDEN')
  )
}

export function getReadableErrorMessage(error: unknown): string {
  if (!isApiError(error)) {
    if (error instanceof Error && error.message.trim()) {
      return error.message
    }
    return 'Не удалось загрузить данные с сервера'
  }

  switch (error.code) {
    case 'MISSING_INIT_DATA':
      return 'Откройте Mini App внутри Telegram для авторизации владельца'
    case 'UNAUTHORIZED':
      return 'Сессия Telegram не подтверждена или истекла. Переоткройте Mini App из бота'
    case 'FORBIDDEN':
      return 'Доступ разрешён только владельцу приложения'
    case 'NETWORK_ERROR':
      return 'Сервер недоступен. Проверьте соединение и попробуйте ещё раз'
    case 'HTTP_ERROR':
    case 'PARSE_ERROR':
    default:
      return error.detail || error.message || 'Ошибка ответа сервера'
  }
}

function extractDetailFromBody(body: unknown): string | null {
  if (!body || typeof body !== 'object') return null
  const record = body as Record<string, unknown>
  if (typeof record.detail === 'string' && record.detail.trim()) {
    return record.detail.trim()
  }
  if (Array.isArray(record.detail)) {
    const messages = record.detail
      .map((item) => {
        if (item && typeof item === 'object' && 'msg' in item) {
          return String((item as { msg: unknown }).msg)
        }
        return null
      })
      .filter((item): item is string => Boolean(item))
    if (messages.length > 0) return messages.join('; ')
  }
  return null
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'DELETE'
  body?: unknown
  requiresAuth?: boolean
  signal?: AbortSignal
  headers?: Record<string, string>
}

function resolveUrl(baseUrl: string, path: string): string {
  const normalizedPath = path.startsWith('/') ? path : `/${path}`
  return `${baseUrl.replace(/\/+$/, '')}${normalizedPath}`
}

export async function apiRequest<T>(
  path: string,
  options: RequestOptions = {},
  baseUrl: string = API_V1_BASE_URL,
): Promise<T> {
  const { method = 'GET', body, requiresAuth = true, signal, headers: extraHeaders } = options
  const headers: Record<string, string> = {
    Accept: 'application/json',
    ...extraHeaders,
  }

  if (requiresAuth) {
    const initData = getInitDataRaw()
    if (!initData) {
      throw new ApiError('Telegram initData is not available outside Telegram', {
        status: null,
        code: 'MISSING_INIT_DATA',
      })
    }
    headers[TELEGRAM_INIT_DATA_HEADER] = initData
  }

  let serializedBody: BodyInit | undefined
  const isFormData = typeof FormData !== 'undefined' && body instanceof FormData
  if (body !== undefined) {
    if (isFormData) {
      // The browser must set the multipart boundary itself.
      serializedBody = body as FormData
    } else {
      headers['Content-Type'] = 'application/json'
      serializedBody = JSON.stringify(body)
    }
  }

  let response: Response
  try {
    response = await fetch(resolveUrl(baseUrl, path), {
      method,
      headers,
      body: serializedBody,
      signal,
    })
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === 'AbortError') {
      throw cause
    }
    throw new ApiError('Network request failed', {
      status: null,
      code: 'NETWORK_ERROR',
      cause,
    })
  }

  if (response.status === 204) {
    return undefined as T
  }

  let parsed: unknown = null
  const contentType = response.headers.get('content-type') || ''
  if (contentType.includes('application/json')) {
    try {
      parsed = await response.json()
    } catch (cause) {
      if (response.ok) {
        throw new ApiError('Invalid JSON response from server', {
          status: response.status,
          code: 'PARSE_ERROR',
          cause,
        })
      }
    }
  } else if (!response.ok) {
    try {
      const text = await response.text()
      parsed = text ? { detail: text.slice(0, 200) } : null
    } catch {
      parsed = null
    }
  }

  if (!response.ok) {
    const detail = extractDetailFromBody(parsed)
    if (response.status === 401) {
      throw new ApiError(detail || 'Telegram authentication required', {
        status: 401,
        code: 'UNAUTHORIZED',
        detail,
      })
    }
    if (response.status === 403) {
      throw new ApiError(detail || 'Owner access required', {
        status: 403,
        code: 'FORBIDDEN',
        detail,
      })
    }
    throw new ApiError(detail || `HTTP ${response.status}`, {
      status: response.status,
      code: 'HTTP_ERROR',
      detail,
    })
  }

  return parsed as T
}

export const apiClient = {
  get<T>(path: string, options?: Omit<RequestOptions, 'method' | 'body'>, baseUrl?: string) {
    return apiRequest<T>(path, { ...options, method: 'GET' }, baseUrl)
  },
  post<T>(path: string, body?: unknown, options?: Omit<RequestOptions, 'method' | 'body'>, baseUrl?: string) {
    return apiRequest<T>(path, { ...options, method: 'POST', body }, baseUrl)
  },
  patch<T>(path: string, body?: unknown, options?: Omit<RequestOptions, 'method' | 'body'>, baseUrl?: string) {
    return apiRequest<T>(path, { ...options, method: 'PATCH', body }, baseUrl)
  },
  delete<T = void>(path: string, options?: Omit<RequestOptions, 'method' | 'body'>, baseUrl?: string) {
    return apiRequest<T>(path, { ...options, method: 'DELETE' }, baseUrl)
  },
}
