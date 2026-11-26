/** 统一的 fetch 封装：错误响应转成 ApiError（保留后端 code），上传用 FormData。 */

export class ApiError extends Error {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

interface ErrorDetail {
  code?: string
  message?: string
}

/** 演示身份：后端用 X-User-Email 头识别；真实 SSO 接入后这里换成凭据。 */
export const IDENTITY_STORAGE_KEY = 'zhixing.demo_email'

export function identityHeaders(): Record<string, string> {
  try {
    const email = window.localStorage.getItem(IDENTITY_STORAGE_KEY)
    return email ? { 'X-User-Email': email } : {}
  } catch {
    return {}
  }
}

function parseBody(text: string): unknown {
  if (!text) return null
  try {
    return JSON.parse(text)
  } catch {
    return text
  }
}

function toApiError(status: number, body: unknown, fallbackMessage: string): ApiError {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (detail && typeof detail === 'object') {
    const typed = detail as ErrorDetail
    return new ApiError(status, typed.code ?? `HTTP_${status}`, typed.message ?? fallbackMessage)
  }
  if (typeof detail === 'string') {
    return new ApiError(status, `HTTP_${status}`, detail)
  }
  return new ApiError(status, `HTTP_${status}`, fallbackMessage)
}

async function handle<T>(response: Response): Promise<T> {
  const text = await response.text()
  const body = parseBody(text)
  if (!response.ok) {
    throw toApiError(response.status, body, `请求失败（HTTP ${response.status}）`)
  }
  return body as T
}

/** 同源请求：开发期由 vite proxy 把 /api 转到 8000，生产由 FastAPI 同进程托管。 */
export const api = {
  async get<T>(path: string): Promise<T> {
    const response = await fetch(path, {
      credentials: 'same-origin',
      headers: { Accept: 'application/json', ...identityHeaders() },
    })
    return handle<T>(response)
  },

  async post<T>(path: string, payload?: unknown): Promise<T> {
    const response = await fetch(path, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', ...identityHeaders() },
      body: payload === undefined ? undefined : JSON.stringify(payload),
    })
    return handle<T>(response)
  },

  async put<T>(path: string, payload?: unknown): Promise<T> {
    const response = await fetch(path, {
      method: 'PUT',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', ...identityHeaders() },
      body: payload === undefined ? undefined : JSON.stringify(payload),
    })
    return handle<T>(response)
  },

  async delete<T>(path: string): Promise<T> {
    const response = await fetch(path, {
      method: 'DELETE',
      credentials: 'same-origin',
      headers: { Accept: 'application/json', ...identityHeaders() },
    })
    return handle<T>(response)
  },

  /** 文件上传：不要手写 Content-Type，浏览器会自动带 boundary。 */
  async upload<T>(path: string, file: File, fields: Record<string, string> = {}): Promise<T> {
    const form = new FormData()
    form.append('file', file)
    for (const [key, value] of Object.entries(fields)) {
      if (value !== undefined && value !== null && value !== '') form.append(key, value)
    }
    const response = await fetch(path, { method: 'POST', credentials: 'same-origin', headers: identityHeaders(), body: form })
    return handle<T>(response)
  },
}
