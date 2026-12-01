import { _electron as electron, expect, test, type ElectronApplication, type Page } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

// Phase 5 F3 QA: error paths and hostile input, on the real backend (tests/e2e_server.py). The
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


const rejection = (p: Promise<unknown>): Promise<string> => p.then(() => 'RESOLVED', (e: Error) => e.message)

test('error paths show plain messages, and odd input from the page opens nothing', async () => {
  test.setTimeout(300_000)
  const root = mkdtempSync(join(tmpdir(), 'tala-e2e-files-err-'))
  dirs.push(root)
  const saveDir = join(root, 'saved')
  mkdirSync(saveDir)
  const env: Record<string, string> = {}
  for (const [k, v] of Object.entries(process.env)) if (v !== undefined && k !== 'TALA_NO_BACKEND') env[k] = v
  Object.assign(env, { TALA_BACKEND_MODULE: 'tests.e2e_server', TALA_DATA_DIR: join(root, 'data'), ANTHROPIC_API_KEY: 'sk-ant-e2e-not-a-real-key' })
  app = await electron.launch({ executablePath: join(FRONTEND, 'node_modules/electron/dist/electron.exe'), args: [`--user-data-dir=${join(root, 'electron')}`, FRONTEND], cwd: FRONTEND, env })
  const page = await app.firstWindow()
  await stubNative(app)
  await expect.poll(async () => (await page.evaluate(() => window.tala.backend())).state, { timeout: 60_000 }).toBe('ready')
  await page.evaluate(() => localStorage.setItem('tala-first-run-done', '1'))
  await page.reload()
  await expect(page.getByRole('heading', { name: 'New recording' })).toBeVisible({ timeout: 30_000 })

  await api(page, 'POST', '/recordings', { title: 'Errors', attendees: '', notes: '', consent_confirmed: true })
  await page.waitForTimeout(3000)
  const id = (await api<{ meeting_id: string }>(page, 'POST', '/recordings/current/stop')).meeting_id
  await expect.poll(async () => (await api<MeetingNow>(page, 'GET', `/meetings/${id}`)).status, { timeout: 90_000 }).toBe('transcript_ready')
  const noSummary = await api<MeetingNow>(page, 'GET', `/meetings/${id}`)

  // 1. No summary yet: every format says so in plain words, and no Save dialog opens.
  await setNext(app, { nextSave: join(saveDir, 'x.md') })
  for (const call of [
    () => page.evaluate((i) => window.tala.exportMeeting(i, 'md'), id),
    () => page.evaluate((i) => window.tala.exportMeeting(i, 'docx'), id),
    () => page.evaluate((i) => window.tala.exportPdf(i), id)
  ]) {
    const msg = await rejection(call())
    expect(msg).toMatch(/no summary/i)
    expect(msg).not.toMatch(/Error invoking|\.ts|\.js|node_modules/)
    expect(msg).not.toMatch(/[\\/]/)
  }
  expect((await stubs(app)).saves).toEqual([])
  expect(readdirSync(saveDir)).toEqual([])

  // 2. Hostile input from the page: ids that are not ids, objects and paths. Nothing opens, nothing is saved.
  const odd: unknown[] = ['..\\..\\Windows', 'C:\\Windows\\System32\\calc.exe', '\\\\evil\\share', `${id}/../x`, `${id}?x=1`, '', { path: 'C:\\Windows' }, { meetingId: id, path: 'C:\\Windows' }, [id], null, 42]
  for (const v of odd) {
    const msgs = await page.evaluate(async (x) => {
      const t = window.tala as unknown as Record<string, (...a: unknown[]) => Promise<unknown>>
      const out: string[] = []
      for (const [fn, args] of [['openFolder', [x]], ['exportPdf', [x]], ['exportMeeting', [x, 'md']], ['exportMeeting', [x, '../../evil']], ['notify', ['summary', x]], ['notify', ['bogus', x]]] as const) {
        out.push(await t[fn]!(...args).then(() => 'RESOLVED', (e: Error) => e.message))
      }
      return out
    }, v)
    // Same generic text for every bad input: nothing about what was wrong.
    for (const m of msgs) expect(m).toBe("Tala couldn't do that. Try again.")
  }
  const afterOdd = await stubs(app)
  expect(afterOdd.opened).toEqual([])
  expect(afterOdd.saves).toEqual([])

  // 3. Open folder after the folder was deleted: a plain message in the UI, nothing opened.
  await page.getByRole('button', { name: 'Meetings' }).first().click()
  await page.getByText('Errors', { exact: true }).first().click()
  await expect(page.getByRole('heading', { name: 'Errors' }).first()).toBeVisible({ timeout: 15_000 })
  rmSync(noSummary.folder_path, { recursive: true, force: true, maxRetries: 10, retryDelay: 500 })
  const direct = await rejection(page.evaluate((i) => window.tala.openFolder(i), id))
  expect(direct).toMatch(/can't find this meeting's folder/)
  expect(direct).not.toContain(noSummary.folder_path)
  expect((await stubs(app)).opened).toEqual([])
  await page.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Open folder' }).click()
  const notice = page.getByText(/couldn't open the folder/)
  await expect(notice).toBeVisible({ timeout: 10_000 })
  expect(await notice.innerText()).not.toMatch(/[A-Za-z]:\\|EACCES|ENOENT|Error:/)
  expect((await stubs(app)).opened).toEqual([])

  mkdirSync(noSummary.folder_path) // put the folder back so the summary can be written for the next step

  // 4. A write failure (the target folder does not exist): plain message, no path.
  await api(page, 'POST', `/meetings/${id}/summary`, {})
  await expect.poll(async () => (await api<MeetingNow>(page, 'GET', `/meetings/${id}`)).status, { timeout: 60_000 }).toBe('done')
  await setNext(app, { nextSave: join(root, 'no-such-folder', 'out.md') })
  const failMsg = await rejection(page.evaluate((i) => window.tala.exportMeeting(i, 'md'), id))
  expect(failMsg).toMatch(/couldn't save the file/)
  expect(failMsg).not.toMatch(/ENOENT|[A-Za-z]:\\|no-such-folder/)
  await page.reload()
  await page.getByRole('button', { name: 'Meetings' }).first().click()
  await page.getByText('Errors', { exact: true }).first().click()
  await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible({ timeout: 15_000 })
  await page.getByRole('button', { name: 'Export' }).click()
  await page.getByRole('menuitem', { name: /Markdown/ }).click()
  const shown = page.getByText(/couldn't export this meeting/)
  await expect(shown).toBeVisible({ timeout: 10_000 })
  expect(await shown.innerText()).not.toMatch(/ENOENT|[A-Za-z]:\\|no-such-folder|Error:/)

  // 5. PDF files for a person to look at: the app Light, then the app Dark. Only when TALA_QA_PDF_DIR is set.
  const out = process.env['TALA_QA_PDF_DIR']
  if (out) {
    mkdirSync(out, { recursive: true })
    for (const [theme, name] of [['light', 'summary-light-app.pdf'], ['dark', 'summary-dark-app.pdf']] as const) {
      await page.evaluate((t) => localStorage.setItem('tala-theme', t), theme)
      await page.reload()
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme, { timeout: 15_000 })
      await page.getByRole('button', { name: 'Meetings' }).first().click()
      await page.getByText('Errors', { exact: true }).first().click()
      await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible({ timeout: 15_000 })
      await setNext(app, { nextSave: join(out, name) })
      await page.getByRole('button', { name: 'Export' }).click()
      await page.getByRole('menuitem', { name: /PDF/ }).click()
      await expect(page.getByText(`Saved ${name}`)).toBeVisible({ timeout: 30_000 })
    }
  }
})
