import { ref } from 'vue'

import { authHeaders, notifyUnauthorized } from '../api'

/**
 * 发送 POST 请求并以 SSE 方式读取事件流。
 * 后端 sse-starlette 以 `data: {json}\n\n` 推送事件，这里逐个解析并回调 onEvent。
 */
export function useAgentStream() {
  const streaming = ref(false)
  const error = ref('')
  let controller = null

  function abort() {
    if (controller) {
      try {
        controller.abort()
      } catch {
        /* ignore */
      }
      controller = null
    }
    streaming.value = false
  }

  async function run(url, payload, onEvent) {
    abort()
    error.value = ''
    streaming.value = true
    controller = new AbortController()
    try {
      const res = await fetch(url, {
        method: 'POST',
        headers: authHeaders({
          'Content-Type': 'application/json',
          Accept: 'text/event-stream',
        }),
        body: JSON.stringify(payload || {}),
        signal: controller.signal,
      })
      if (res.status === 401) {
        notifyUnauthorized()
        throw new Error('未登录或登录已过期')
      }
      if (!res.ok) {
        let detail = `请求失败（${res.status}）`
        try {
          const data = await res.json()
          if (data && data.detail) {
            detail = typeof data.detail === 'string' ? data.detail : detail
          }
        } catch {
          /* ignore */
        }
        throw new Error(detail)
      }
      if (!res.body) throw new Error('当前浏览器不支持流式响应')

      const reader = res.body.getReader()
      const decoder = new TextDecoder('utf-8')
      let buffer = ''

      const dispatch = (block) => {
        if (!block) return
        const dataLines = block
          .split(/\r?\n/)
          .filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).replace(/^ /, ''))
        if (!dataLines.length) return
        const raw = dataLines.join('\n')
        let event
        try {
          event = JSON.parse(raw)
        } catch {
          return
        }
        if (onEvent) onEvent(event)
      }

      while (true) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        let match = buffer.match(/\r?\n\r?\n/)
        while (match) {
          const index = match.index
          const sepLen = match[0].length
          dispatch(buffer.slice(0, index))
          buffer = buffer.slice(index + sepLen)
          match = buffer.match(/\r?\n\r?\n/)
        }
      }
      buffer += decoder.decode()
      if (buffer.trim()) {
        for (const block of buffer.split(/\r?\n\r?\n/)) dispatch(block)
      }
    } catch (err) {
      if (err && err.name === 'AbortError') return
      error.value = (err && err.message) || String(err)
    } finally {
      streaming.value = false
      controller = null
    }
  }

  return { streaming, error, run, abort }
}
