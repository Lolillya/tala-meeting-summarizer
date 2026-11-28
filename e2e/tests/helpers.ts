import { _electron as electron, type ElectronApplication, type Page } from '@playwright/test'
import { join, resolve } from 'node:path'

const FRONTEND = resolve(__dirname, '../../frontend')
export const SHOTS = process.env['TALA_SHOTS'] ?? resolve(__dirname, '../shots')

export interface Launched {
  app: ElectronApplication
  page: Page
  errors: string[]
}

/** Starts the built app on the placeholder API in one scenario. No backend, no network. */
export async function launch(scenario: string, theme: 'light' | 'dark' | 'system' = 'light', size?: [number, number]): Promise<Launched> {
  const app = await electron.launch({ executablePath: join(FRONTEND, 'node_modules/electron/dist/electron.exe'), args: [FRONTEND] })
  const page = await app.firstWindow()
  await page.waitForLoadState('load') // a second load during the first one aborts with -3
  const errors: string[] = []
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text())
  })
  page.on('pageerror', (e) => errors.push(String(e)))
  await app.evaluate(
    async ({ BrowserWindow }, { file, query, size }) => {
      const win = BrowserWindow.getAllWindows()[0]
      if (size) win.setContentSize(size[0], size[1])
      await win.loadFile(file, { query })
    },
    { file: join(FRONTEND, 'out/renderer/index.html'), query: { scenario, theme }, size }
  )
  await page.waitForSelector('#root > *')
  return { app, page, errors }
}
