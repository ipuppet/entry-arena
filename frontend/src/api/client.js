import axios from 'axios'
import router from '../router'
import { useAuthStore } from '../stores/auth'
import { notify } from '../notify'

// The frontend is deployed independently.  VITE_API_BASE_URL is a build-time
// setting: keep `/api` when a reverse proxy maps it to Flask, or use an
// absolute URL such as https://api.example.com/api for a separate API host.
const rawApiBase = (import.meta.env.VITE_API_BASE_URL || '/api').trim()
export const API_BASE_URL = (rawApiBase || '/api').replace(/\/+$/, '')

export function apiUrl(path) {
  const suffix = path.startsWith('/') ? path : `/${path}`
  return `${API_BASE_URL}${suffix}`
}

// Derive ws:// or wss:// from the same API base so local development, a
// same-origin reverse proxy and a separate HTTPS API host all work.
export function websocketUrl(path) {
  const url = new URL(apiUrl(path), window.location.origin)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return url.toString()
}

const api = axios.create({
  baseURL: API_BASE_URL,
  withCredentials: true,
  timeout: 20000,
})

api.interceptors.response.use(
  (response) => response,
  (error) => {
    const response = error.response
    const status = response?.status
    const body = response?.data
    const message = body?.error?.message || (status ? `请求失败（${status}）` : '网络异常，请检查后端服务')
    error.apiCode = body?.error?.code
    error.apiMessage = message

    if (status === 401) {
      const auth = useAuthStore()
      auth.clear()
      if (!error.config?.skipAuthRedirect) {
        const current = router.currentRoute.value
        if (current.name !== 'login') {
          router.push({ name: 'login', query: { redirect: current.fullPath } })
        }
      }
      if (!error.config?.skipAuthRedirect) notify(message, 'error')
    } else if (!error.config?.silent) {
      notify(message, 'error')
    }
    return Promise.reject(error)
  }
)

export default api
