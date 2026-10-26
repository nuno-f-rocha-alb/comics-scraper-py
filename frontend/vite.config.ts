import path from 'node:path'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// Dev API backend (uvicorn or mock_api.py). API_PORT overrides when 8000 is taken.
const api = `http://127.0.0.1:${process.env.API_PORT ?? '8000'}`

// https://vite.dev/config/
export default defineConfig({
  // SPA is served at the root by FastAPI in prod (Jinja UI retired). base '/'
  // for both dev and build; the router basename derives from BASE_URL (main.tsx).
  base: '/',
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { '@': path.resolve(__dirname, './src') },
  },
  server: {
    // SPA owns the page routes (/, /series, …); only data lives under /api.
    // 127.0.0.1 (not localhost) — Windows resolves localhost to IPv6 ::1 first,
    // which uvicorn isn't bound to, causing the proxy to 502.
    proxy: {
      '/api': { target: api, changeOrigin: true },
      '/health': { target: api, changeOrigin: true },
    },
  },
})
