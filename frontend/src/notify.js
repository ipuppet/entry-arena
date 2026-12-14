import { reactive } from 'vue'

let seq = 0
const timers = new Map()

export const toasts = reactive([])

/** Remove one toast (also used by its close button). */
export function dismissToast(id) {
  const idx = toasts.findIndex((t) => t.id === id)
  if (idx >= 0) toasts.splice(idx, 1)
  const timer = timers.get(id)
  if (timer) {
    window.clearTimeout(timer)
    timers.delete(id)
  }
}

/** Show a transient message. type: 'error' | 'success' | 'info' */
export function notify(message, type = 'error', timeout = 3600) {
  const id = ++seq
  toasts.push({ id, message, type })
  const timer = window.setTimeout(() => dismissToast(id), timeout)
  timers.set(id, timer)
}
