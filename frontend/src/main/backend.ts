import { randomBytes } from 'node:crypto'
import { execFile, spawn, type ChildProcess } from 'node:child_process'
import type { BackendState } from '../shared/backend-state'
import { join } from 'node:path'
import { createLineReader, exitMessage, isRecording, parsePortLine, START_BUDGET_MS, STOP_BUDGET_MS, waitForHealth, type SpawnPlan } from './backend-logic'

const hasExited = (p: ChildProcess): boolean => p.exitCode !== null || p.signalCode !== null
const TASKKILL = join(process.env['SystemRoot'] ?? 'C:\\Windows', 'System32', 'taskkill.exe')

/** Kills the process and its children. A venv's python.exe on Windows is a launcher that starts the real one. */
async function killTree(p: ChildProcess): Promise<void> {
  if (hasExited(p) || !p.pid) return // no pid: it never started (spawn failed), so there is nothing to wait for
  const done = new Promise<void>((r) => p.once('exit', () => r()))
  if (process.platform === 'win32') execFile(TASKKILL, ['/pid', String(p.pid), '/T', '/F'], { windowsHide: true }).on('error', () => p.kill())
  else p.kill()
  await Promise.race([done, new Promise((r) => setTimeout(r, 5000))])
}

/** Starts, watches and stops Tala's local backend. Never logs the token, the environment or the API key. */
export function createBackend(plan: () => SpawnPlan, onChange: (state: BackendState) => void) {
  let state: BackendState = { state: 'starting' }
  let child: ChildProcess | null = null
  let run = 0
  let closing = false
  const set = (next: BackendState): void => {
    if (next.state === 'starting' && state.state === 'starting') return // retry() already said so
    state = next
    onChange(next)
  }

  async function start(): Promise<void> {
    if (closing) return
    const id = ++run
    set({ state: 'starting' })
    let p: SpawnPlan
    try {
      p = plan()
    } catch (e) {
      set({ state: 'failed', message: (e as Error).message })
      return
    }
    const token = randomBytes(32).toString('hex')
    const proc = spawn(p.command, p.args, {
      cwd: p.cwd,
      env: { ...process.env, TALA_SESSION_TOKEN: token, TALA_ALLOWED_ORIGIN: p.allowedOrigin },
      stdio: ['pipe', 'pipe', 'pipe'], // the backend stops when stdin closes, so it must be a pipe
      windowsHide: true
    })
    child = proc
    let stderrLine = ''
    let exit: { code: number | null; spawnFailed: boolean } | null = null
    let onPort: (port: number) => void = () => undefined
    const portLine = new Promise<number>((r) => (onPort = r))
    // Both pipes are read until the child exits: a full pipe would block the backend.
    const outLines = createLineReader((line) => {
      const port = parsePortLine(line)
      if (port) onPort(port)
    })
    const errLines = createLineReader((line) => {
      if (line.trim()) stderrLine = line.trim()
    })
    proc.stdout.setEncoding('utf8').on('data', outLines)
    proc.stderr.setEncoding('utf8').on('data', errLines)
    proc.stdin.on('error', () => undefined)
    const exited = new Promise<void>((r) => {
      proc.once('exit', (code) => {
        exit ??= { code, spawnFailed: false }
        r()
      })
      proc.once('error', () => {
        exit ??= { code: null, spawnFailed: true }
        r()
      })
    })
    void exited.then(() => {
      if (id === run && state.state === 'ready') set({ state: 'failed', message: 'Tala stopped unexpectedly. Try again, or quit Tala and open it again.' })
    })

    const deadline = Date.now() + START_BUDGET_MS
    const stopped = (): boolean => exit !== null || id !== run
    const ready = (async (): Promise<number | null> => {
      const port = await Promise.race([portLine, new Promise<null>((r) => setTimeout(() => r(null), START_BUDGET_MS))])
      if (!port) return null
      const ok = await waitForHealth(`http://127.0.0.1:${port}`, { fetchFn: fetch, budgetMs: deadline - Date.now(), stopped })
      return ok ? port : null
    })()
    const port = await Promise.race([ready, exited.then(() => null)])
    if (id !== run) {
      if (child !== proc) await killTree(proc) // replaced by a newer start: never leave two backends
      return
    }
    if (port) {
      set({ state: 'ready', baseUrl: `http://127.0.0.1:${port}`, token })
      return
    }
    const gone = exit as { code: number | null; spawnFailed: boolean } | null
    await killTree(proc)
    if (id !== run) return
    set({
      state: 'failed',
      message: gone?.spawnFailed
        ? "Tala can't find its background service. Reinstall Tala, then open it again."
        : gone
          ? exitMessage(gone.code, stderrLine)
          : "Tala didn't start within a minute. Try again, or quit Tala and open it again."
    })
  }

  return {
    start,
    state: (): BackendState => state,
    /** Try again: ends any process left over, then starts a new one. */
    async retry(): Promise<void> {
      if (state.state === 'starting' || closing) return
      const old = child
      run++ // state is 'starting' from here on, so a second click or a late exit can't start a second backend
      set({ state: 'starting' })
      if (old) await killTree(old)
      if (!closing) await start()
    },
    /** True while a recording runs, so the quit can ask first. */
    async recording(): Promise<boolean> {
      return state.state === 'ready' && isRecording(state.baseUrl, state.token, fetch)
    },
    /** POST /shutdown, wait up to 30 s for the process to exit, else kill it. No process is left behind. */
    async stop(): Promise<void> {
      const proc = child
      const current = state
      closing = true // no start or retry may begin from here
      run++ // a start still running must not report back
      if (!proc || hasExited(proc)) return
      // Listen before asking: a process that exits during the request must not cost the full wait.
      const exited = new Promise<void>((r) => proc.once('exit', () => r()))
      if (current.state === 'ready') {
        await fetch(`${current.baseUrl}/api/v1/shutdown`, { method: 'POST', headers: { Authorization: `Bearer ${current.token}` }, signal: AbortSignal.timeout(5000) }).catch(() => undefined)
      } else {
        proc.stdin?.end()
      }
      let timer: NodeJS.Timeout | undefined
      const budget = current.state === 'ready' ? STOP_BUDGET_MS : 3000
      await Promise.race([exited, new Promise((r) => (timer = setTimeout(r, budget)))])
      clearTimeout(timer)
      await killTree(proc)
    }
  }
}
