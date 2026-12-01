import { _electron as electron, type ElectronApplication, type Page } from '@playwright/test'
import { join, resolve } from 'node:path'

const FRONTEND = resolve(__dirname, '../../frontend').replace(/^[a-z]:/, (d) => d.toUpperCase())
/** The same folder with a lower-case drive letter, as a shell opened in "c:\..." would pass it. */
const FRONTEND_LOWER = FRONTEND.replace(/^[A-Z]:/, (d) => d.toLowerCase())
export const SHOTS = process.env['TALA_SHOTS'] ?? resolve(__dirname, '../shots')

export interface Launched {
  app: ElectronApplication
  page: Page
  errors: string[]
}

/** Starts the built app on the placeholder API in one scenario. No backend, no network. */
export async function launch(scenario: string, theme: 'light' | 'dark' | 'system' = 'light', size?: [number, number], lowerCaseDrive = false): Promise<Launched> {
  const root = lowerCaseDrive ? FRONTEND_LOWER : FRONTEND
  const app = await electron.launch({ executablePath: join(FRONTEND, 'node_modules/electron/dist/electron.exe'), args: [root], cwd: root, env: { ...process.env, TALA_NO_BACKEND: '1' } })
  const page = await app.firstWindow()
  await page.waitForLoadState('load') // a second load during the first one aborts with -3
  const errors: string[] = []
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text())
  })
  page.on('pageerror', (e) => errors.push(String(e)))
  await app.evaluate(
    async ({ BrowserWindow }, { url, size }) => {
      const win = BrowserWindow.getAllWindows()[0]
      if (size) win.setContentSize(size[0], size[1])
      await win.loadURL(url)
    },
    { url: `app://tala/index.html?${new URLSearchParams({ scenario, theme })}`, size }
  )
  await page.waitForSelector('#root > *')
  return { app, page, errors }
}
