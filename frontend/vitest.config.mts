import { resolve } from 'node:path'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react()],
  resolve: { alias: { '@': resolve('src/renderer'), '@api': resolve('src/api') } },
  test: { environment: 'jsdom', globals: true, setupFiles: ['./vitest.setup.ts'], css: false }
})
