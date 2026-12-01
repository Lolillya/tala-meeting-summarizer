import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { APP_ID, backendDisabled, backendModule, createLineReader, exitMessage, isAppUrl, isRecording, parsePortLine, resolveAppFile, spawnPlan, waitForHealth } from './backend-logic'

describe('installer config', () => {
  it('uses the same app id as main', () => {
    const yml = readFileSync(join(__dirname, '../../electron-builder.yml'), 'utf8')
    expect(/^appId:\s*(\S+)/m.exec(yml)?.[1]).toBe(APP_ID)
  })
})

const res = (status: number, body: unknown = {}): Response => new Response(JSON.stringify(body), { status })

describe('parsePortLine', () => {
  it('accepts 1 to 65535 only', () => {
    expect(parsePortLine('TALA_PORT=51234')).toBe(51234)
    expect(parsePortLine('TALA_PORT=51234\r')).toBe(51234)
    for (const bad of ['TALA_PORT=0', 'TALA_PORT=65536', 'TALA_PORT=12a', 'TALA_PORT=', 'TALA_PORT=1.5', 'TALA_PORT=-1', 'port=80', 'x TALA_PORT=80']) expect(parsePortLine(bad)).toBeNull()
  })
})

describe('createLineReader', () => {
  it('joins chunks and drops an over-long line', () => {
    const got: string[] = []
    const read = createLineReader((l) => got.push(l), 12)
    read('TALA_')
    read('PORT=5\r\nnext')
    read(' line\n' + 'x'.repeat(30))
    read('\nok\n')
    expect(got).toEqual(['TALA_PORT=5', 'next line', 'ok'])
  })
})

describe('backendModule', () => {
  it('defaults to tala and rejects odd names', () => {
    expect(backendModule(undefined)).toBe('tala')
    expect(backendModule('tests.fake_backend')).toBe('tests.fake_backend')
    for (const bad of ['Tala', '1x', 'a b', 'a;b', '-c', 'a/b']) expect(() => backendModule(bad)).toThrow()
  })
})

describe('exitMessage', () => {
  it('uses the backend line, else a plain message', () => {
    expect(exitMessage(3, "Tala can't start: it can't write to its data folder.")).toBe("Tala can't start: it can't write to its data folder.")
    expect(exitMessage(2, '')).toMatch(/settings are not valid/)
    expect(exitMessage(1, 'Traceback (most recent call last)')).toMatch(/background service/)
  })
})

describe('waitForHealth', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('polls until 200, without a token', async () => {
    const fetchFn = vi.fn().mockRejectedValueOnce(new Error('refused')).mockResolvedValueOnce(res(503)).mockResolvedValue(res(200))
    const p = waitForHealth('http://127.0.0.1:1', { fetchFn, budgetMs: 60_000 })
    await vi.advanceTimersByTimeAsync(1000)
    expect(await p).toBe(true)
    expect(fetchFn).toHaveBeenCalledTimes(3)
    expect(fetchFn.mock.calls[0][0]).toBe('http://127.0.0.1:1/api/v1/health')
    expect(fetchFn.mock.calls[0][1]).not.toHaveProperty('headers')
  })

  it('gives up when the budget runs out', async () => {
    const fetchFn = vi.fn().mockResolvedValue(res(503))
    const p = waitForHealth('http://127.0.0.1:1', { fetchFn, budgetMs: 60_000 })
    await vi.advanceTimersByTimeAsync(61_000)
    expect(await p).toBe(false)
  })

  it('stops at once when told to', async () => {
    const fetchFn = vi.fn()
    expect(await waitForHealth('http://127.0.0.1:1', { fetchFn, budgetMs: 60_000, stopped: () => true })).toBe(false)
    expect(fetchFn).not.toHaveBeenCalled()
  })
})

describe('isRecording (the quit decision)', () => {
  it('is true only for recording: true, and sends the token', async () => {
    const fetchFn = vi.fn().mockResolvedValue(res(200, { recording: true }))
    expect(await isRecording('http://127.0.0.1:1', 'tok', fetchFn)).toBe(true)
    expect(fetchFn.mock.calls[0][1].headers).toEqual({ Authorization: 'Bearer tok' })
    expect(await isRecording('u', 't', vi.fn().mockResolvedValue(res(200, { recording: false })))).toBe(false)
    expect(await isRecording('u', 't', vi.fn().mockResolvedValue(res(200, { recording: 'true' })))).toBe(false)
    expect(await isRecording('u', 't', vi.fn().mockResolvedValue(res(401)))).toBe(false)
    expect(await isRecording('u', 't', vi.fn().mockRejectedValue(new Error('down')))).toBe(false)
  })
})

describe('isAppUrl', () => {
  it('accepts the app origin, and the dev origin only when given', () => {
    expect(isAppUrl('app://tala/index.html?scenario=ready')).toBe(true)
    expect(isAppUrl('app://tala')).toBe(true)
    for (const bad of ['app://evil/index.html', 'file:///C:/x/index.html', 'https://example.com/', 'http://localhost:5173/', 'not a url', '']) expect(isAppUrl(bad)).toBe(false)
    expect(isAppUrl('http://localhost:5173/x', 'http://localhost:5173')).toBe(true)
    expect(isAppUrl('http://localhost:5174/x', 'http://localhost:5173')).toBe(false)
  })
})

describe('resolveAppFile', () => {
  const root = process.platform === 'win32' ? 'C:\\app\\out\\renderer' : '/app/out/renderer'
  it('serves files under the root and index for a folder', () => {
    expect(resolveAppFile(root, '/index.html')).toMatch(/renderer[\\/]index\.html$/)
    expect(resolveAppFile(root, '/')).toMatch(/renderer[\\/]index\.html$/)
    expect(resolveAppFile(root, '/assets/a%20b.js')).toMatch(/assets[\\/]a b\.js$/)
  })
  it('refuses anything that leaves the root', () => {
    for (const bad of ['/../secret', '/%2e%2e/secret', '/..%2fsecret', '/..%5csecret', '/a/../../x', '/a%00b', '/%E0%A4%A']) expect(resolveAppFile(root, bad)).toBeNull()
    expect(resolveAppFile(root, '/../renderer-evil/x')).toBeNull()
  })
})

describe('spawnPlan', () => {
  const base = { resourcesPath: 'C:\\Tala\\resources', appPath: 'C:\\repo\\frontend' }
  it('unpackaged uses the venv, the test module and the dev origin', () => {
    const p = spawnPlan({ ...base, isPackaged: false, env: { TALA_BACKEND_MODULE: 'tests.e2e_server' }, devOrigin: 'http://localhost:5173' })
    expect(p.command).toMatch(/backend[\\/]\.venv[\\/]Scripts[\\/]python\.exe$/)
    expect(p.args).toEqual(['-m', 'tests.e2e_server', '--port', '0'])
    expect(p.allowedOrigin).toBe('http://localhost:5173')
    expect(spawnPlan({ ...base, isPackaged: false, env: {} }).args).toEqual(['-m', 'tala', '--port', '0'])
  })
  it('packaged runs the bundled exe and ignores the dev switches', () => {
    const env = { TALA_BACKEND_MODULE: 'evil', TALA_NO_BACKEND: '1' }
    const p = spawnPlan({ ...base, isPackaged: true, env, devOrigin: 'http://localhost:5173' })
    expect(p.command).toMatch(/resources[\\/]backend[\\/]tala-backend\.exe$/)
    expect(p.args).toEqual(['--port', '0'])
    expect(p.allowedOrigin).toBe('app://tala')
    expect(backendDisabled({ isPackaged: true, env })).toBe(false)
    expect(backendDisabled({ isPackaged: false, env })).toBe(true)
  })
})
