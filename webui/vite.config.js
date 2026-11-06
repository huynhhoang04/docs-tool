import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  base: './',
  build: {
    outDir: '../static',
    emptyOutDir: true,
  },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:9110',
      '/health': 'http://127.0.0.1:9110',
      '/ws': { target: 'ws://127.0.0.1:9110', ws: true },
    },
  },
})
