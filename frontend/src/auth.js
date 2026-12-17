import { reactive } from 'vue'

import { api, clearAuth, getStoredUser, getToken, setStoredUser, setToken } from './api'

export const auth = reactive({
  user: getStoredUser(),
  meta: null,
  ready: false,
})

export async function bootstrapAuth() {
  try {
    auth.meta = await api.meta()
  } catch {
    auth.meta = null
  }
  if (auth.meta && !auth.meta.auth_enabled) {
    try {
      const me = await api.me()
      auth.user = me.user
    } catch {
      auth.user = { display_name: '本地用户', username: 'local', role: 'admin' }
    }
    auth.ready = true
    return
  }
  if (getToken()) {
    try {
      const me = await api.me()
      auth.user = me.user
      setStoredUser(me.user)
    } catch {
      clearAuth()
      auth.user = null
    }
  } else {
    auth.user = null
  }
  auth.ready = true
}

export async function login(username, password) {
  const data = await api.login(username, password)
  setToken(data.access_token)
  setStoredUser(data.user)
  auth.user = data.user
  if (!auth.meta) {
    try {
      auth.meta = await api.meta()
    } catch {
      /* ignore */
    }
  }
  return data
}

export function logout() {
  clearAuth()
  auth.user = null
}
