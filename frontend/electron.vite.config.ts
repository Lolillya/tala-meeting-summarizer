import { resolve } from 'node:path'
import { defineConfig } from 'electron-vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  main: {},
  preload: {},
  renderer: {
    root: resolve('src/renderer'),
    resolve: {
      alias: { '@': resolve('src/renderer'), '@api': resolve('src/api') }
    },
    server: { fs: { allow: [resolve('.')] } },
    plugins: [react(), tailwindcss()]
  }
})
