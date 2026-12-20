import { defineStore } from 'pinia'
import api from '../api/client'

export const useAuthStore = defineStore('auth', {
  state: () => ({
    user: null,
    loaded: false,
  }),
  getters: {
    isAuthenticated: (state) => !!state.user,
    isAdmin: (state) => state.user?.role === 'admin',
    isReviewer: (state) => state.user?.role === 'reviewer',
    canReview: (state) => ['admin', 'reviewer'].includes(state.user?.role),
  },
  actions: {
    /** Called once by the router guard; restores the session from the Cookie. */
    async ensureLoaded() {
      if (this.loaded) return
      try {
        const { data } = await api.get('/auth/me', { skipAuthRedirect: true, silent: true })
        this.user = data.user
      } catch {
        this.user = null
      } finally {
        this.loaded = true
      }
    },
    setUser(user) {
      this.user = user
      this.loaded = true
    },
    async login(payload) {
      const { data } = await api.post('/auth/login', payload)
      this.setUser(data.user)
      return data.user
    },
    async register(payload) {
      const { data } = await api.post('/auth/register', payload)
      this.setUser(data.user)
      return data.user
    },
    async updatePreferences(payload) {
      const { data } = await api.patch('/auth/preferences', payload)
      this.setUser(data.user)
      return data.user
    },
    async updateProfile(payload) {
      const { data } = await api.patch('/auth/profile', payload)
      this.setUser(data.user)
      return data.user
    },
    async logout() {
      try {
        await api.post('/auth/logout', null, { silent: true })
      } catch {
        // Even if the call fails, drop local state.
      }
      this.clear()
    },
    clear() {
      this.user = null
      this.loaded = true
    },
  },
})
