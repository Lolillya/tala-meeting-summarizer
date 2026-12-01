import { _electron as electron, expect, test, type ElectronApplication, type Page } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

// Phase 5 F3: export, PDF, Open folder and the folder picker, on the real backend (tests/e2e_server.py). The
// native dialogs and shell.openPath are stubbed in the main process; everything else is the real code path.

const FRONTEND = resolve(__dirname, '../../frontend').replace(/^[a-z]:/, (d) => d.toUpperCase())

let app: ElectronApplication | undefined
const dirs: string[] = []

test.afterEach(async () => {
  const a = app
  app = undefined
  if (a) {
    const pid = await a.evaluate(() => process.pid).catch(() => 0)
    if (pid) execFileSync('taskkill', ['/pid', String(pid), '/T', '/F'], { stdio: 'ignore' })
  }
})
test.afterAll(() => {
  for (const d of dirs) {
    try {
      rmSync(d, { recursive: true, force: true, maxRetries: 10, retryDelay: 500 })
    } catch {
      // A just-killed process can hold the folder for a moment; it is under temp, so leaving it is harmless.
    }
  }
})

interface Stubs {
  saves: { defaultPath?: string; filters?: { name: string; extensions: string[] }[] }[]
  opens: { properties?: string[] }[]
  opened: string[]
  nextSave: string | null
  nextPick: string | null
}
const stubs = (a: ElectronApplication): Promise<Stubs> => a.evaluate(() => (globalThis as unknown as { __stubs: Stubs }).__stubs)

/** Replaces the three native calls in main. `nextSave` and `nextPick` say what the user "chooses"; null is Cancel. */
async function stubNative(a: ElectronApplication): Promise<void> {
  await a.evaluate(({ dialog, shell }) => {
    const s: Stubs = { saves: [], opens: [], opened: [], nextSave: null, nextPick: null }
    ;(globalThis as unknown as { __stubs: Stubs }).__stubs = s
    const d = dialog as unknown as Record<string, unknown>
    d['showSaveDialog'] = async (...args: unknown[]) => {
      s.saves.push(args[args.length - 1] as Stubs['saves'][number])
      return s.nextSave ? { canceled: false, filePath: s.nextSave } : { canceled: true, filePath: '' }
    }
    d['showOpenDialog'] = async (...args: unknown[]) => {
      s.opens.push(args[args.length - 1] as Stubs['opens'][number])
      return s.nextPick ? { canceled: false, filePaths: [s.nextPick] } : { canceled: true, filePaths: [] }
    }
    ;(shell as unknown as Record<string, unknown>)['openPath'] = async (p: string) => {
      s.opened.push(p)
      return ''
    }
  })
}
const setNext = (a: ElectronApplication, next: Partial<Pick<Stubs, 'nextSave' | 'nextPick'>>): Promise<void> =>
  a.evaluate((_, n) => Object.assign((globalThis as unknown as { __stubs: Stubs }).__stubs, n), next)

/** One backend call from the page, with the session token (the page is allowed by CORS; the test is not). */
const api = <T>(page: Page, method: string, path: string, body?: object): Promise<T> =>
  page.evaluate(
    async ({ method, path, body }) => {
      const b = await window.tala.backend()
      if (b.state !== 'ready') throw new Error('backend not ready')
      const res = await fetch(`${b.baseUrl}/api/v1${path}`, { method, headers: { Authorization: `Bearer ${b.token}`, 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined })
      if (!res.ok) throw new Error(`${method} ${path} ${res.status}`)
      return res.status === 204 ? undefined : await res.json()
    },
    { method, path, body }
  ) as Promise<T>

interface MeetingNow {
  id: string
  status: string
  folder_path: string
}

test('export md, docx, txt and pdf, Open folder, and the folder picker', async () => {
  test.setTimeout(240_000)
  const root = mkdtempSync(join(tmpdir(), 'tala-e2e-files-'))
  dirs.push(root)
  const saveDir = join(root, 'saved')
  const pickDir = join(root, 'picked')
  mkdirSync(saveDir)
  mkdirSync(pickDir)

  const env: Record<string, string> = {}
  for (const [k, v] of Object.entries(process.env)) if (v !== undefined && k !== 'TALA_NO_BACKEND') env[k] = v
  Object.assign(env, { TALA_BACKEND_MODULE: 'tests.e2e_server', TALA_DATA_DIR: join(root, 'data'), ANTHROPIC_API_KEY: 'sk-ant-e2e-not-a-real-key' })
  app = await electron.launch({ executablePath: join(FRONTEND, 'node_modules/electron/dist/electron.exe'), args: [`--user-data-dir=${join(root, 'electron')}`, FRONTEND], cwd: FRONTEND, env })
  const page = await app.firstWindow()
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(String(e)))
  await stubNative(app)

  // A finished meeting with a summary: record a few seconds, stop, wait for the transcript, ask for the summary.
  await expect.poll(async () => (await page.evaluate(() => window.tala.backend())).state, { timeout: 60_000 }).toBe('ready')
  await page.evaluate(() => {
    localStorage.setItem('tala-first-run-done', '1')
    localStorage.setItem('tala-theme', 'dark') // the app is dark; the PDF must still be light
  })
  await page.reload()
  await expect(page.getByRole('heading', { name: 'New recording' })).toBeVisible({ timeout: 30_000 })
  await api(page, 'POST', '/recordings', { title: 'Files: a/b? *', attendees: '', notes: '', consent_confirmed: true })
  await page.waitForTimeout(3000)
  const stopped = await api<{ meeting_id: string }>(page, 'POST', '/recordings/current/stop')
  const id = stopped.meeting_id
  await expect.poll(async () => (await api<MeetingNow>(page, 'GET', `/meetings/${id}`)).status, { timeout: 90_000 }).toBe('transcript_ready')
  await api(page, 'POST', `/meetings/${id}/summary`, {})
  await expect.poll(async () => (await api<MeetingNow>(page, 'GET', `/meetings/${id}`)).status, { timeout: 60_000 }).toBe('done')
  const meeting = await api<MeetingNow>(page, 'GET', `/meetings/${id}`)

  // Open the meeting from the list.
  await page.getByRole('button', { name: 'Meetings' }).first().click()
  await page.getByText('Files: a/b? *').first().click()
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible({ timeout: 15_000 })

  const exportAs = async (item: RegExp): Promise<void> => {
    await page.getByRole('button', { name: 'Export' }).click()
    await page.getByRole('menuitem', { name: item }).click()
  }

  // Cancel is not an error: no file, no message.
  await setNext(app, { nextSave: null })
  await exportAs(/Markdown/)
  await page.waitForTimeout(500)
  expect(readdirSync(saveDir)).toEqual([])
  await expect(page.getByText(/couldn't export/)).toHaveCount(0)

  // md, docx, txt: the Save dialog offers a clean name, and main writes where the user picked.
  for (const [item, ext, name] of [[/Markdown/, 'md', 'one.md'], [/Word document/, 'docx', 'two.docx'], [/Plain text/, 'txt', 'three.txt']] as const) {
    await setNext(app, { nextSave: join(saveDir, name) })
    await exportAs(item)
    await expect(page.getByText(`Saved ${name}`)).toBeVisible({ timeout: 15_000 })
    const file = join(saveDir, name)
    expect(existsSync(file)).toBe(true)
    const bytes = readFileSync(file)
    if (ext === 'docx') expect(bytes.subarray(0, 2).toString()).toBe('PK') // a zip
    else expect(bytes.toString('utf8')).toContain('Overview')
    const s = await stubs(app)
    const offered = s.saves[s.saves.length - 1]
    // Only a file name under Documents, with the right extension, whatever the title held ("a/b? *").
    expect(offered?.defaultPath?.endsWith(`.${ext}`)).toBe(true)
    expect(offered?.defaultPath).not.toMatch(/[<>"|?*]/)
    expect(offered?.filters?.[0]?.extensions).toEqual([ext])
  }

  // PDF: a real PDF at the chosen path.
  await setNext(app, { nextSave: join(saveDir, 'four.pdf') })
  await exportAs(/PDF/)
  await expect(page.getByText('Saved four.pdf')).toBeVisible({ timeout: 30_000 })
  const pdf = readFileSync(join(saveDir, 'four.pdf'))
  expect(pdf.subarray(0, 5).toString()).toBe('%PDF-')
  expect(statSync(join(saveDir, 'four.pdf')).size).toBeGreaterThan(5000)
  // The offered name keeps its date and the title's "a/b" part: "<date> <time> Files a-b.pdf" (the title is "Files: a/b? *").
  const pdfOffer = (await stubs(app)).saves.at(-1)?.defaultPath
  expect(pdfOffer).toMatch(/[\\/]\d{4}-\d{2}-\d{2} \d{4} Files a-b\.pdf$/)

  // The page behind the PDF: light theme while the app is dark, the summary only, no sidebar, tabs or buttons.
  const printed = await openPrintPage(app, id)
  await expect(printed.getByRole('heading', { name: 'Overview' })).toBeVisible({ timeout: 20_000 })
  await expect(printed.locator('html')).toHaveAttribute('data-theme', 'light')
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  const [r, g, b] = (await printed.evaluate(() => getComputedStyle(document.body).backgroundColor)).match(/\d+/g)!.map(Number)
  expect(Math.min(r!, g!, b!)).toBeGreaterThan(200) // a light page background
  await expect(printed.getByRole('heading', { level: 1, name: 'Files: a/b? *' })).toBeVisible()
  for (const role of ['button', 'tab', 'navigation', 'tablist'] as const) await expect(printed.getByRole(role)).toHaveCount(0)
  await expect(printed.getByText('Meetings', { exact: true })).toHaveCount(0)

  // Open folder: main reads the folder from the backend by id and opens that exact directory.
  await page.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Open folder' }).click()
  await expect.poll(async () => (await stubs(app!)).opened).toEqual([meeting.folder_path])

  // Folder picker: Settings > Change saves the folder the dialog gave.
  await setNext(app, { nextPick: pickDir })
  await page.getByRole('button', { name: 'Settings' }).first().click()
  await page.getByRole('button', { name: 'Change' }).click()
  await expect(page.getByLabel('Folder')).toHaveValue(pickDir, { timeout: 15_000 })
  expect((await stubs(app)).opens[0]?.properties).toEqual(['openDirectory', 'createDirectory'])
  await expect.poll(async () => (await api<{ output_folder: string }>(page, 'GET', '/settings')).output_folder).toBe(pickDir)

  // Cancel in the picker changes nothing.
  await setNext(app, { nextPick: null })
  await page.getByRole('button', { name: 'Change' }).click()
  await page.waitForTimeout(500)
  await expect(page.getByLabel('Folder')).toHaveValue(pickDir)

  expect(errors.filter((e) => !/favicon/i.test(e))).toEqual([])
})

/** The page main prints for Export > PDF, in a window of its own, so its content can be looked at. */
async function openPrintPage(a: ElectronApplication, id: string): Promise<Page> {
  const opened = a.waitForEvent('window')
  await a.evaluate(({ BrowserWindow, app: electronApp }, meetingId) => {
    const w = new BrowserWindow({ show: false, webPreferences: { preload: `${electronApp.getAppPath()}/out/preload/index.js`, sandbox: true, contextIsolation: true } })
    void w.loadURL(`app://tala/index.html?print=${meetingId}`)
  }, id)
  const page = await opened
  await page.waitForLoadState('domcontentloaded')
  return page
}
