import { _electron as electron, expect, test, type ElectronApplication, type Page } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdtempSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

// Phase 5 F1: Electron starts and stops the real backend. The backend is tests/e2e_server.py (fake audio,
// Whisper and Claude), with its data in a fresh folder under the system temp dir. Never the user's Documents or %LOCALAPPDATA%\Tala.

const FRONTEND = resolve(__dirname, '../../frontend').replace(/^[a-z]:/, (d) => d.toUpperCase())
const STOP_WAIT_MS = 40_000 // the app's own stop budget is 30 s

/** A venv's python.exe is a launcher; the real interpreter is its child, named python3.13.exe. Both count. */
const PYTHON = /^pythonw?[\d.]*\.exe$/i

interface Proc {
  ProcessId: number
  ParentProcessId: number
  Name: string
}
interface Ready {
  state: 'ready'
  baseUrl: string
  token: string
}

let app: ElectronApplication | undefined
let dataDir = ''
const dataDirs: string[] = []

function processes(): Proc[] {
  const out = execFileSync('powershell', ['-NoProfile', '-Command', 'Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name | ConvertTo-Json -Compress'], { encoding: 'utf8', maxBuffer: 32 * 1024 * 1024 })
  const all = JSON.parse(out) as Proc[]
  return Array.isArray(all) ? all : [all]
}

/** Every python.exe below `root` (the launcher and its children), found by parent PID. */
function pythonsUnder(root: number): number[] {
  const all = processes()
  const found: number[] = []
  const walk = (pid: number): void => {
    for (const p of all) {
      if (p.ParentProcessId !== pid) continue
      if (PYTHON.test(p.Name)) found.push(p.ProcessId)
      walk(p.ProcessId)
    }
  }
  walk(root)
  return found
}

const alive = (pids: number[]): number[] => {
  const now = new Set(processes().filter((p) => PYTHON.test(p.Name)).map((p) => p.ProcessId))
  return pids.filter((p) => now.has(p))
}

async function launch(env: Record<string, string | undefined>): Promise<{ app: ElectronApplication; page: Page; pid: number }> {
  const e: Record<string, string> = {}
  for (const [k, v] of Object.entries({ ...process.env, ...env })) if (v !== undefined && k !== 'TALA_NO_BACKEND') e[k] = v
  app = await electron.launch({ executablePath: join(FRONTEND, 'node_modules/electron/dist/electron.exe'), args: [FRONTEND], cwd: FRONTEND, env: e })
  const page = await app.firstWindow()
  const pid = await app.evaluate(() => process.pid)
  return { app, page, pid }
}

const fresh = (): string => {
  const d = mkdtempSync(join(tmpdir(), 'tala-e2e-'))
  dataDirs.push(d)
  return d
}

async function readyState(page: Page): Promise<Ready> {
  await expect.poll(async () => (await page.evaluate(() => window.tala.backend())).state, { timeout: 60_000 }).toBe('ready')
  return (await page.evaluate(() => window.tala.backend())) as Ready
}

const api = (s: Ready, path: string, init: RequestInit = {}): Promise<Response> =>
  fetch(`${s.baseUrl}/api/v1${path}`, { ...init, headers: { Authorization: `Bearer ${s.token}`, 'Content-Type': 'application/json' } })

async function startRecording(s: Ready, title = 'Budget: a/b? *'): Promise<void> {
  const res = await api(s, '/recordings', { method: 'POST', body: JSON.stringify({ title, attendees: '', notes: '', consent_confirmed: true }) })
  expect(res.status).toBe(201)
}

/** Stubs dialog.showMessageBox: records its options, answers with globalThis.__choice. */
async function stubDialog(a: ElectronApplication, choice: number): Promise<void> {
  await a.evaluate(({ dialog }, c) => {
    const g = globalThis as unknown as { __dlg: unknown[]; __choice: number }
    g.__dlg = []
    g.__choice = c
    dialog.showMessageBox = (async (...args: unknown[]) => {
      g.__dlg.push(args[args.length - 1])
      return { response: g.__choice, checkboxChecked: false }
    }) as never
  }, choice)
}
const dialogs = (a: ElectronApplication): Promise<Array<{ message: string; detail: string; buttons: string[] }>> => a.evaluate(() => (globalThis as unknown as { __dlg: never }).__dlg)

function find(dir: string, name: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n)
    return statSync(p).isDirectory() ? find(p, name) : n === name ? [p] : []
  })
}

test.afterEach(async () => {
  const a = app
  app = undefined
  if (a) {
    const pid = await a.evaluate(() => process.pid).catch(() => 0)
    if (pid) execFileSync('taskkill', ['/pid', String(pid), '/T', '/F'], { stdio: 'ignore' })
  }
})
test.afterAll(() => {
  for (const d of dataDirs) rmSync(d, { recursive: true, force: true })
})

test('reaches ready: starting screen, then the app, /health 200, page is app://tala', async () => {
  dataDir = fresh()
  const { page, pid } = await launch({ TALA_BACKEND_MODULE: 'tests.e2e_server', TALA_DATA_DIR: dataDir })
  await expect(page.getByText('Tala is starting...')).toBeVisible()
  await expect(page.getByRole('status')).toHaveText('Tala is starting...')
  const s = await readyState(page)
  await expect(page.getByText('Tala is starting...')).toHaveCount(0)
  expect(page.url()).toBe('app://tala/index.html')
  expect((await fetch(`${s.baseUrl}/api/v1/health`)).status).toBe(200)
  expect(s.baseUrl).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/)
  expect(s.token.length).toBeGreaterThanOrEqual(32)
  expect((await fetch(`${s.baseUrl}/api/v1/status`)).status).toBe(401) // the token is required
  expect(pythonsUnder(pid).length).toBeGreaterThanOrEqual(2) // the launcher and the real python3.x.exe
})

test('quit with no recording: no dialog (a dialog answered "Keep recording" would stop the exit), no python.exe left', async () => {
  dataDir = fresh()
  const { app: a, page, pid } = await launch({ TALA_BACKEND_MODULE: 'tests.e2e_server', TALA_DATA_DIR: dataDir })
  await readyState(page)
  const pythons = pythonsUnder(pid)
  expect(pythons.length).toBeGreaterThan(0)
  await stubDialog(a, 1)
  const t0 = Date.now()
  const exited = new Promise<void>((r) => a.process().once('exit', () => r()))
  await a.evaluate(({ app }) => app.quit())
  await exited
  // The exit listener is attached before /shutdown, so a quick exit never waits out the 30 s budget.
  expect(Date.now() - t0).toBeLessThan(10_000)
  await expect.poll(() => alive(pythons), { timeout: STOP_WAIT_MS }).toEqual([])
})

test('quit during a recording: Keep recording keeps everything, Stop and quit saves and leaves no python.exe', async () => {
  test.setTimeout(150_000)
  dataDir = fresh()
  const { app: a, page, pid } = await launch({ TALA_BACKEND_MODULE: 'tests.e2e_server', TALA_DATA_DIR: dataDir })
  const s = await readyState(page)
  await startRecording(s)
  const pythons = pythonsUnder(pid)
  expect(pythons.length).toBeGreaterThan(0)

  // Keep recording
  await stubDialog(a, 1)
  await a.evaluate(({ app }) => app.quit())
  await expect.poll(async () => (await dialogs(a)).length).toBe(1)
  const [d] = await dialogs(a)
  expect(d.message).toBe('Tala is recording')
  expect(d.buttons).toEqual(['Stop and quit', 'Keep recording'])
  expect(d.detail).not.toMatch(/minutes/i)
  expect(await a.evaluate(() => process.pid)).toBe(pid) // still alive
  expect(alive(pythons)).toEqual(pythons)
  const status = (await (await api(s, '/status')).json()) as { recording: boolean }
  expect(status.recording).toBe(true)

  // Stop and quit
  await a.evaluate(() => ((globalThis as unknown as { __choice: number }).__choice = 0))
  const exited = new Promise<void>((r) => a.process().once('exit', () => r()))
  await a.evaluate(({ app }) => app.quit())
  await exited
  await expect.poll(() => alive(pythons), { timeout: STOP_WAIT_MS }).toEqual([])
  expect(find(join(dataDir, 'meetings'), 'mic.wav').length).toBe(1)
  expect(find(join(dataDir, 'meetings'), 'computer.wav').length).toBe(1)
  // no transcript text went anywhere: Claude was never called
  expect(readFileOr(join(dataDir, 'claude_calls.txt'))).toBe('0')
})

test('closing the window during a recording asks first; Keep recording keeps the window and the recording', async () => {
  test.setTimeout(150_000)
  dataDir = fresh()
  const { app: a, page, pid } = await launch({ TALA_BACKEND_MODULE: 'tests.e2e_server', TALA_DATA_DIR: dataDir })
  const s = await readyState(page)
  await startRecording(s)
  const pythons = pythonsUnder(pid)
  const windows = (): Promise<number> => a.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows().length)

  await stubDialog(a, 1) // Keep recording
  await a.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].close())
  await expect.poll(async () => (await dialogs(a)).length).toBe(1)
  expect((await dialogs(a))[0].message).toBe('Tala is recording')
  expect(await windows()).toBe(1)
  expect(alive(pythons)).toEqual(pythons)
  expect(((await (await api(s, '/status')).json()) as { recording: boolean }).recording).toBe(true)

  // Stop and quit, from the window's close button again
  await a.evaluate(() => ((globalThis as unknown as { __choice: number }).__choice = 0))
  const exited = new Promise<void>((r) => a.process().once('exit', () => r()))
  await a.evaluate(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].close())
  await exited
  await expect.poll(() => alive(pythons), { timeout: STOP_WAIT_MS }).toEqual([])
  expect(find(join(dataDir, 'meetings'), 'mic.wav').length).toBe(1)
})

function readFileOr(p: string): string {
  try {
    return require('node:fs').readFileSync(p, 'utf8')
  } catch {
    return ''
  }
}

test('failed start (exit 2): "Tala isn\'t ready" with a plain message; Try again restarts; Quit leaves nothing', async () => {
  const { app: a, page, pid } = await launch({ TALA_BACKEND_MODULE: 'tests.e2e_server', TALA_DATA_DIR: '' })
  await expect(page.getByRole('heading', { name: "Tala isn't ready" })).toBeVisible({ timeout: 30_000 })
  const alert = page.getByRole('alert')
  await expect(alert).toContainText("Tala can't start because its settings are not valid. Quit Tala and open it again.")
  await expect(alert).not.toContainText(/Traceback|TALA_|python|\.py/i)
  await expect(page.getByRole('button', { name: 'Try again' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Quit' })).toBeVisible()
  // Try again restarts: the main process pushes starting, then failed again.
  await page.evaluate(() => {
    const w = window as unknown as { __states: string[] }
    w.__states = []
    window.tala.onBackendState((s) => w.__states.push(s.state))
  })
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect.poll(() => page.evaluate(() => (window as unknown as { __states: string[] }).__states)).toEqual(['starting', 'failed'])
  expect(pythonsUnder(pid)).toEqual([])
  const exited = new Promise<void>((r) => a.process().once('exit', () => r()))
  await page.getByRole('button', { name: 'Quit' }).click()
  await exited
})

test('Try again can recover: a start that failed once starts on the next try', async () => {
  // A file where the data folder should be makes the first start crash; removing it lets the retry work.
  const base = fresh()
  const blocker = join(base, 'data')
  writeFileSync(blocker, 'x')
  const { page } = await launch({ TALA_BACKEND_MODULE: 'tests.e2e_server', TALA_DATA_DIR: blocker })
  await expect(page.getByRole('heading', { name: "Tala isn't ready" })).toBeVisible({ timeout: 30_000 })
  await expect(page.getByRole('alert')).not.toContainText(/Traceback|Error:|\.py/i)
  rmSync(blocker)
  await page.getByRole('button', { name: 'Try again' }).click()
  await readyState(page)
  await expect(page.getByRole('heading', { name: "Tala isn't ready" })).toHaveCount(0)
})

test('killing Electron hard makes the backend exit on its own (stdin EOF)', async () => {
  dataDir = fresh()
  const { page, pid } = await launch({ TALA_BACKEND_MODULE: 'tests.e2e_server', TALA_DATA_DIR: dataDir })
  await readyState(page)
  const pythons = pythonsUnder(pid)
  expect(pythons.length).toBeGreaterThan(0)
  process.kill(pid, 'SIGKILL') // the main process only, not its tree
  await expect.poll(() => alive(pythons), { timeout: STOP_WAIT_MS }).toEqual([])
})

test('a bad TALA_BACKEND_MODULE is refused and nothing is started', async () => {
  dataDir = fresh()
  const { page, pid } = await launch({ TALA_BACKEND_MODULE: 'os; x', TALA_DATA_DIR: dataDir })
  await expect(page.getByRole('heading', { name: "Tala isn't ready" })).toBeVisible({ timeout: 30_000 })
  expect(pythonsUnder(pid)).toEqual([])
})
