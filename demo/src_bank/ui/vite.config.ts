import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Bản build ghi vào demo/src_bank/web; FastAPI phục vụ index.html tại "/" và tài nguyên tại "/static".
export default defineConfig({
  base: './',
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(import.meta.dirname, './src') } },
  build: { outDir: '../web', assetsDir: 'static/assets', emptyOutDir: true },
  server: { proxy: { '/api': 'http://127.0.0.1:8010' } },
})
