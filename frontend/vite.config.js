import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// The frontend is an independent deployment. In dev, Vite proxies /api and its
// WebSocket upgrades to Flask so cookies stay same-origin. For production set
// VITE_API_BASE_URL at build time (absolute API URL for a separate API host).
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: process.env.VITE_API_TARGET || 'http://127.0.0.1:5000',
        ws: true,
        // Keep the browser's Host so the backend Origin/CORS check sees the
        // Vite origin instead of a mismatched backend port.
        changeOrigin: false,
      },
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
})
