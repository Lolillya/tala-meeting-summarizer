import { join, resolve, sep } from 'node:path'

// Pure pieces of the backend start/stop (docs/packaging-notes.md, Phase 5). No Electron here, so they test alone.

export const APP_ORIGIN = 'app://tala'
/** Windows app id: the Start-menu shortcut and toasts match on it. Same value as `appId` in electron-builder.yml. */
export const APP_ID = 'io.github.lolillya.tala'
export const START_BUDGET_MS = 60_000
export const STOP_BUDGET_MS = 30_000

/** `TALA_PORT=<n>` with n an integer from 1 to 65535, else null. */
export function parsePortLine(line: string): number | null {
  const m = /^TALA_PORT=(\d{1,5})$/.exec(line.trim())
  const port = m ? Number(m[1]) : 0
  return port >= 1 && port <= 65535 ? port : null
}

/** Splits a pipe into lines. A line longer than `max` is dropped whole, so a chatty child can't grow the buffer. */
export function createLineReader(onLine: (line: string) => void, max = 8192): (chunk: string) => void {
  let rest = ''
  let skipping = false
  return (chunk) => {
    const parts = chunk.split(/\r?\n/)
    for (let i = 0; i < parts.length; i++) {
      if (!skipping) rest += parts[i]
      if (rest.length > max) {
        rest = ''
        skipping = true
      }
      if (i < parts.length - 1) {
        if (!skipping) onLine(rest)
        rest = ''
        skipping = false
      }
    }
  }
}

/** The module `python -m <module>` runs. Dev and test only: the caller never uses it when packaged. */
export function backendModule(raw: string | undefined): string {
  if (!raw) return 'tala'
  if (!/^[a-z_][a-z0-9_.]*$/.test(raw)) throw new Error('TALA_BACKEND_MODULE is not a valid module name.')
  return raw
}

/** A plain message for a backend that exited before it was ready. The backend's own stderr line is already plain. */
export function exitMessage(code: number | null, stderrLine: string): string {
  if (/^Tala can't start: .{1,200}$/.test(stderrLine)) return stderrLine
  if (code === 2) return "Tala can't start because its settings are not valid. Quit Tala and open it again."
  return "Tala couldn't start its background service. Quit Tala and open it again, or restart this PC."
}

export interface HealthOptions {
  fetchFn: typeof fetch
  budgetMs: number
  intervalMs?: number
  /** True when polling is pointless (the process exited, or a newer start replaced this one). */
  stopped?: () => boolean
}

/** Polls GET /health (no token) until 200. False when the budget runs out or `stopped` says so. */
export async function waitForHealth(baseUrl: string, { fetchFn, budgetMs, intervalMs = 250, stopped = () => false }: HealthOptions): Promise<boolean> {
  const deadline = Date.now() + budgetMs
  while (!stopped()) {
    try {
      if ((await fetchFn(`${baseUrl}/api/v1/health`, { signal: AbortSignal.timeout(2000) })).status === 200) return true
    } catch {
      // not listening yet
    }
    if (Date.now() >= deadline) return false
    await new Promise((r) => setTimeout(r, intervalMs))
  }
  return false
}

/** GET /status: is a recording running? Any failure counts as no, so a stuck backend can't block quitting. */
export async function isRecording(baseUrl: string, token: string, fetchFn: typeof fetch): Promise<boolean> {
  try {
    const res = await fetchFn(`${baseUrl}/api/v1/status`, { headers: { Authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(3000) })
    return res.ok && ((await res.json()) as { recording?: unknown }).recording === true
  } catch {
    return false
  }
}

/** The app's own page, or the dev server's. Nothing else may load in the window or use the IPC. */
export function isAppUrl(url: string, devOrigin?: string): boolean {
  try {
    const parsed = new URL(url)
    if (devOrigin && parsed.origin === devOrigin) return true
    return parsed.protocol === 'app:' && parsed.host === 'tala'
  } catch {
    return false
  }
}

/** The file under `root` that an app:// path names, or null when it would leave `root`. */
export function resolveAppFile(root: string, pathname: string): string | null {
  let decoded: string
  try {
    decoded = decodeURIComponent(pathname)
  } catch {
    return null
  }
  if (decoded.includes('\0')) return null
  const base = resolve(root)
  const file = resolve(base, '.' + (decoded.endsWith('/') ? decoded + 'index.html' : decoded))
  return file.toLowerCase().startsWith((base + sep).toLowerCase()) ? file : null
}

export interface SpawnPlan {
  command: string
  args: string[]
  cwd: string
  allowedOrigin: string
}

export interface PlanInput {
  isPackaged: boolean
  env: Record<string, string | undefined>
  resourcesPath: string
  appPath: string
  devOrigin?: string
}

/** The dev/test switch that skips the backend. An installed Tala ignores it. */
export const backendDisabled = ({ isPackaged, env }: Pick<PlanInput, 'isPackaged' | 'env'>): boolean => !isPackaged && env['TALA_NO_BACKEND'] === '1'

/** What to run. Installed: the bundled exe only. Unpackaged: the dev venv, with an optional test module and the dev-server origin. */
export function spawnPlan({ isPackaged, env, resourcesPath, appPath, devOrigin }: PlanInput): SpawnPlan {
  if (isPackaged) {
    const dir = join(resourcesPath, 'backend')
    return { command: join(dir, 'tala-backend.exe'), args: ['--port', '0'], cwd: dir, allowedOrigin: APP_ORIGIN }
  }
  const dir = join(appPath, '..', 'backend')
  return {
    command: join(dir, '.venv', 'Scripts', 'python.exe'),
    args: ['-m', backendModule(env['TALA_BACKEND_MODULE']), '--port', '0'],
    cwd: dir,
    allowedOrigin: devOrigin ?? APP_ORIGIN
  }
}
