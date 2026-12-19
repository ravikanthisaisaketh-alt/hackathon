import path from 'node:path'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { '@': path.resolve(__dirname, './src') },
  },
  server: {
    port: 5173,
    // Dev: forward API calls to the FastAPI backend so the browser sees one origin.
    proxy: { '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true } },
  },
  // `npm run build && npm run preview` serves the production build (needed for offline use: the service worker only runs there).
  preview: { port: 4173, proxy: { '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true } } },
})
