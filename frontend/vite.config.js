import { resolve } from 'node:path'
import { defineConfig } from 'vite'
export default defineConfig({
  server: { proxy: { '/api': 'http://localhost:8078' } },
  build: { rollupOptions: { input: { main: resolve(import.meta.dirname, 'index.html'), app: resolve(import.meta.dirname, 'app.html') } } },
  test: { environment: 'jsdom' },
})
