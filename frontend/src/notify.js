import { reactive } from 'vue'

let seq = 0

export const toasts = reactive([])

/** Show a transient message. type: 'error' | 'success' | 'info' */
export function notify(message, type = 'error', timeout = 3600) {
  const id = ++seq
  toasts.push({ id, message, type })
  window.setTimeout(() => {
    const idx = toasts.findIndex((t) => t.id === id)
    if (idx >= 0) toasts.splice(idx, 1)
  }, timeout)
}
