const TOKEN_KEY = 'book_agent_token'
const USER_KEY = 'book_agent_user'

export function getToken() {
  return localStorage.getItem(TOKEN_KEY) || ''
}

export function setToken(token) {
  if (token) localStorage.setItem(TOKEN_KEY, token)
  else localStorage.removeItem(TOKEN_KEY)
}

export function getStoredUser() {
  try {
    return JSON.parse(localStorage.getItem(USER_KEY) || 'null')
  } catch {
    return null
  }
}

export function setStoredUser(user) {
  if (user) localStorage.setItem(USER_KEY, JSON.stringify(user))
  else localStorage.removeItem(USER_KEY)
}

export function clearAuth() {
  setToken('')
  setStoredUser(null)
}

export function authHeaders(extra = {}) {
  const headers = { ...extra }
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  return headers
}

export function notifyUnauthorized() {
  window.dispatchEvent(new CustomEvent('bookagent:unauthorized'))
}

async function parseError(res) {
  let detail = ''
  try {
    const data = await res.json()
    if (data && data.detail) {
      detail = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail)
    }
  } catch {
    /* ignore */
  }
  return detail || `请求失败（${res.status}）`
}

async function request(path, { method = 'GET', body, auth = true } = {}) {
  const headers = auth ? authHeaders() : {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const res = await fetch('/api/v1' + path, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (res.status === 401) {
    notifyUnauthorized()
    throw new Error(await parseError(res))
  }
  let data = null
  try {
    data = await res.json()
  } catch {
    data = null
  }
  if (!res.ok) {
    const detail = data && data.detail
    throw new Error(typeof detail === 'string' ? detail : `请求失败（${res.status}）`)
  }
  return data
}

export const api = {
  meta: () => request('/meta', { auth: false }),
  login: (username, password) =>
    request('/auth/login', { method: 'POST', body: { username, password }, auth: false }),
  me: () => request('/auth/me'),
  dashboard: () => request('/dashboard'),
  sessions: (limit = 50) => request(`/sessions?limit=${limit}`),
  createSession: (title = '') => request('/sessions', { method: 'POST', body: { title } }),
  sessionDetail: (id) => request(`/sessions/${encodeURIComponent(id)}`),
  updateSession: (id, title) =>
    request(`/sessions/${encodeURIComponent(id)}`, { method: 'PATCH', body: { title } }),
  deleteSession: (id) => request(`/sessions/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  reports: (params = {}) => {
    const query = new URLSearchParams()
    Object.entries(params).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== '') query.set(key, value)
    })
    const suffix = query.toString() ? `?${query.toString()}` : ''
    return request('/reports' + suffix)
  },
  report: (id) => request(`/reports/${encodeURIComponent(id)}`),
  pending: (sessionId) => request(`/chat/pending/${encodeURIComponent(sessionId)}`),
}
