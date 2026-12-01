import { defineConfig } from '@playwright/test'

// Runs the built app (frontend/out). Build first: cd frontend && npm run build:e2e (the test build with scenarios).
export default defineConfig({
  testDir: './tests',
  workers: 1,
  timeout: 60_000,
  reporter: [['list']]
})
