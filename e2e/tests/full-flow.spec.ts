import { _electron as electron, expect, test, type ElectronApplication, type Page } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

// Phase 5 F4b: the whole flow through the UI on the real backend (tests/e2e_server.py: fake audio, Whisper and
// Claude). Data, output and Electron's user-data all live in fresh folders under the system temp dir.

const FRONTEND = resolve(__dirname, '../../frontend').replace(/^[a-z]:/, (d) => d.toUpperCase())
const PYTHON = /^pythonw?[\d.]*\.exe$/i
const REAL_MEETING_NOTES = join(homedir(), 'Documents', 'Meeting Notes')

interface Proc {
  ProcessId: number
  ParentProcessId: number
  Name: string
}

function processes(): Proc[] {
  const out = execFileSync('powershell', ['-NoProfile', '-Command', 'Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name | ConvertTo-Json -Compress'], { encoding: 'utf8', maxBuffer: 32 * 1024 * 1024 })
  const all = JSON.parse(out) as Proc[]
  return Array.isArray(all) ? all : [all]
}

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

function listFiles(dir: string): string[] {
  if (!existsSync(dir)) return []
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n)
    return statSync(p).isDirectory() ? listFiles(p) : [p]
  })
}

const mtime = (p: string): number | null => (existsSync(p) ? statSync(p).mtimeMs : null)
const calls = (dataDir: string): string => readFileSync(join(dataDir, 'claude_calls.txt'), 'utf8').trim()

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

test('record, stop, transcript ready, then Generate summary: the whole flow on the real backend', async () => {
  test.setTimeout(180_000)
  const root = mkdtempSync(join(tmpdir(), 'tala-e2e-full-'))
  dirs.push(root)
  const dataDir = join(root, 'data')
  const userData = join(root, 'electron')
  const notesBefore = mtime(REAL_MEETING_NOTES)

  const env: Record<string, string> = {}
  for (const [k, v] of Object.entries(process.env)) if (v !== undefined && k !== 'TALA_NO_BACKEND') env[k] = v
  Object.assign(env, { TALA_BACKEND_MODULE: 'tests.e2e_server', TALA_DATA_DIR: dataDir, ANTHROPIC_API_KEY: 'sk-ant-e2e-not-a-real-key' })
  app = await electron.launch({ executablePath: join(FRONTEND, 'node_modules/electron/dist/electron.exe'), args: [`--user-data-dir=${userData}`, FRONTEND], cwd: FRONTEND, env })
  const page: Page = await app.firstWindow()
  const pid = await app.evaluate(() => process.pid)
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(String(e)))
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text())
  })

  // 1. Reach Record. Skip First run (its own tests are in settings-first-run.spec.ts) with the flag it keeps.
  await expect.poll(async () => (await page.evaluate(() => window.tala.backend())).state, { timeout: 60_000 }).toBe('ready')
  await page.evaluate(() => localStorage.setItem('tala-first-run-done', '1'))
  await page.reload()
  await expect(page.getByRole('heading', { name: 'New recording' })).toBeVisible({ timeout: 30_000 })
  await expect(page.getByText(/Microphone Array/)).toBeVisible({ timeout: 15_000 })
  await expect(page.getByText(/Speakers \(Realtek\)/)).toBeVisible()

  // 2. Consent gates Start.
  const start = page.getByRole('button', { name: 'Start recording' })
  await expect(start).toBeDisabled()
  await page.getByRole('checkbox', { name: /I've told everyone/ }).check()
  await expect(start).toBeEnabled()

  // 3. Record: the timer runs.
  await page.getByLabel('Title').fill('Budget: a/b? *')
  await start.click()
  const timer = page.getByRole('timer', { name: 'Recording time' })
  await expect(timer).toBeVisible({ timeout: 15_000 })
  await expect(page.getByRole('status').filter({ hasText: 'Recording' }).first()).toBeVisible()
  const first = await timer.textContent()
  await expect.poll(async () => await timer.textContent(), { timeout: 15_000 }).not.toBe(first)
  // Both live levels move (the fake audio is not silent).
  for (const name of ['Your mic level', 'Computer audio level']) {
    await expect.poll(async () => Number(await page.getByRole('meter', { name }).getAttribute('aria-valuenow')), { timeout: 15_000 }).toBeGreaterThan(0)
  }
  await page.getByRole('button', { name: 'Stop recording' }).click()
  await expect(page.getByText('Saving audio').or(page.getByText('Audio saved')).first()).toBeVisible({ timeout: 15_000 })
  // Processing: Transcribing with a percent (the fake Whisper takes about 4 s a track).
  await expect(page.getByRole('status').filter({ hasText: /Transcribing\s*\d+\s*%/ }).first()).toBeVisible({ timeout: 60_000 })

  // 4. Processing, then Meeting in Transcript ready with the fake lines.
  await expect(page.getByText(/Transcript ready/).first()).toBeVisible({ timeout: 90_000 })
  const generate = page.getByRole('button', { name: 'Generate summary' })
  await expect(generate).toBeVisible()
  await page.getByRole('tab', { name: 'Transcript' }).click()
  await expect(page.getByText('Me', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('Others', { exact: true }).first()).toBeVisible()
  await expect(page.getByText("Let's talk about the consent wording.")).toBeVisible()
  await expect(page.getByText('That is the whole story.')).toBeVisible()

  // 5. No transcript has gone to Claude.
  expect(calls(dataDir)).toBe('0')
  expect(listFiles(root).some((f) => f.endsWith('summary.md'))).toBe(false)

  // 6. The click sends it.
  await page.getByRole('tab', { name: 'Summary' }).click()
  await expect(page.getByText('Uses Claude Sonnet 5.5.', { exact: false })).toBeVisible() // the label, never the raw id
  await page.evaluate(() => {
    const w = window as unknown as { __wrote: boolean }
    w.__wrote = false
    new MutationObserver(() => {
      if (document.body.innerText.includes('Writing summary')) w.__wrote = true
    }).observe(document.body, { subtree: true, childList: true, characterData: true })
  })
  await generate.click()
  await expect(page.getByText('Writing summary').first()).toBeVisible({ timeout: 15_000 }) // the fake Claude waits 1.5 s
  const overview = page.getByRole('heading', { name: 'Overview' })
  await expect(overview).toBeVisible({ timeout: 60_000 })
  expect(await page.evaluate(() => (window as unknown as { __wrote: boolean }).__wrote)).toBe(true)
  // Overview is the first heading of the summary text.
  expect(await overview.evaluate((el) => el.parentElement?.querySelector('h2') === el)).toBe(true)
  await expect(page.getByText(/Written by Claude Sonnet 5\.5/)).toBeVisible() // the finished summary names the model too
  await expect(page.getByText(/claude-sonnet-[\w.-]+/)).toHaveCount(0)
  expect(calls(dataDir)).toBe('1')

  // 7. Meetings list shows it as Done; "minutes" appears nowhere (except "within N minutes").
  await page.getByRole('button', { name: 'Meetings' }).first().click()
  const row = page.getByText('Budget: a/b? *').first()
  await expect(row).toBeVisible()
  await expect(page.getByRole('row').filter({ hasText: 'Budget: a/b? *' }).getByText('Done', { exact: true })).toBeVisible()
  const text = (await page.locator('body').innerText()).replace(/within \d+ minutes/gi, '')
  expect(text).not.toMatch(/minutes/i)
  expect(errors.filter((e) => !/favicon/i.test(e))).toEqual([])

  // 8. Files only under the temp folders; real Documents untouched; no python left.
  const files = listFiles(root).map((f) => f.split(/[\\/]/).pop())
  for (const name of ['mic.wav', 'computer.wav', 'transcript.txt', 'summary.md']) expect(files).toContain(name)
  expect(mtime(REAL_MEETING_NOTES)).toBe(notesBefore)
  const pythons = pythonsUnder(pid)
  expect(pythons.length).toBeGreaterThan(0)
  const exited = new Promise<void>((r) => app!.process().once('exit', () => r()))
  await app.evaluate(({ app: a }) => a.quit())
  await exited
  await expect.poll(() => alive(pythons), { timeout: 40_000 }).toEqual([])
})
