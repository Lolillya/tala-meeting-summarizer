import { describe, expect, it, vi } from 'vitest'
import { createFileHandlers, guard, type FilesDeps } from './files'

const ID = 'mtg_4f1c2a9b0d3e4c7f8a1b2c3d4e5f6a7b'
const conn = { baseUrl: 'http://127.0.0.1:5000', token: 'secret-token' }

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function setup(over: Partial<FilesDeps> = {}, meeting: Record<string, unknown> = {}) {
  const calls: string[] = []
  const deps: FilesDeps = {
    connection: () => conn,
    fetchFn: vi.fn(async (url: string | URL, init?: RequestInit) => {
      calls.push(`${String(url)} ${(init?.headers as Record<string, string>)['Authorization']}`)
      if (String(url).includes('/export')) return new Response('# Summary', { headers: { 'Content-Disposition': 'attachment; filename="..\\..\\evil.exe"' } })
      return json({ title: 'Weekly sync', started_at: '2026-11-24T10:00:00Z', folder_path: 'C:\\Notes\\w', has_summary: true, ...meeting })
    }) as unknown as typeof fetch,
    showSave: vi.fn(async () => 'C:\\Users\\me\\Documents\\out.md'),
    showOpenFolder: vi.fn(async () => 'D:\\Meetings'),
    writeFile: vi.fn(async () => undefined),
    isDirectory: vi.fn(async () => true),
    openPath: vi.fn(async () => ''),
    renderPdf: vi.fn(async () => new Uint8Array([37, 80, 68, 70])),
    isWindowFocused: () => false,
    showNotification: vi.fn(),
    focusMeeting: vi.fn(),
    ...over
  }
  return { deps, calls, h: createFileHandlers(deps) }
}

describe('exportMeeting', () => {
  it('fetches with the token, offers a clean default name, writes where the user picks, and returns only the name', async () => {
    const { h, deps, calls } = setup()
    const r = await h.exportMeeting({ meetingId: ID, format: 'md' })
    expect(r).toEqual({ ok: true, value: { file_name: 'out.md' } })
    expect(calls[0]).toBe(`${conn.baseUrl}/api/v1/meetings/${ID}/export?format=md Bearer ${conn.token}`)
    expect(deps.showSave).toHaveBeenCalledWith({ defaultName: 'evil.exe.md', format: 'md' })
    expect(deps.writeFile).toHaveBeenCalledWith('C:\\Users\\me\\Documents\\out.md', expect.any(Uint8Array))
  })
  it('treats Cancel as no error and writes nothing', async () => {
    const { h, deps } = setup({ showSave: vi.fn(async () => null) })
    expect(await h.exportMeeting({ meetingId: ID, format: 'txt' })).toEqual({ ok: true, value: null })
    expect(deps.writeFile).not.toHaveBeenCalled()
  })
  it('shows the backend message when the export is refused, without opening the dialog', async () => {
    const { h, deps } = setup({ fetchFn: (async () => json({ error: { code: 'INVALID_STATE', message: 'This meeting has no summary yet.' } }, 409)) as unknown as typeof fetch })
    expect(await h.exportMeeting({ meetingId: ID, format: 'docx' })).toEqual({ ok: false, message: 'This meeting has no summary yet.' })
    expect(deps.showSave).not.toHaveBeenCalled()
  })
  it('says nothing about paths when the write fails', async () => {
    const { h } = setup({ writeFile: vi.fn(async () => Promise.reject(new Error("EACCES: permission denied, open 'C:\\secret\\x'"))) })
    const r = await h.exportMeeting({ meetingId: ID, format: 'md' })
    expect(r.ok).toBe(false)
    expect(JSON.stringify(r)).not.toMatch(/EACCES|secret|C:\\/)
  })
  it('refuses a path or any extra field from the renderer before doing anything', async () => {
    const { h, deps } = setup()
    for (const arg of [{ meetingId: ID, format: 'md', path: 'C:\\x.md' }, { meetingId: '..\\x', format: 'md' }, { meetingId: ID, format: 'pdf' }]) {
      expect((await h.exportMeeting(arg)).ok).toBe(false)
    }
    expect(deps.fetchFn).not.toHaveBeenCalled()
    expect(deps.showSave).not.toHaveBeenCalled()
    expect(deps.writeFile).not.toHaveBeenCalled()
  })
  it('says Tala is not responding when there is no backend', async () => {
    const { h } = setup({ connection: () => null })
    expect(await h.exportMeeting({ meetingId: ID, format: 'md' })).toEqual({ ok: false, message: "Tala isn't responding. Close Tala and open it again." })
  })
})

describe('exportPdf', () => {
  it('renders, then saves under a name made from the title', async () => {
    const { h, deps } = setup({ showSave: vi.fn(async () => 'C:\\x\\a.pdf') })
    expect(await h.exportPdf({ meetingId: ID })).toEqual({ ok: true, value: { file_name: 'a.pdf' } })
    expect(deps.renderPdf).toHaveBeenCalledWith(ID)
    expect(vi.mocked(deps.showSave).mock.calls[0]?.[0].defaultName).toMatch(/^2026-11-2[34] \d{4} Weekly sync\.pdf$/)
  })
  it('does not render on Cancel', async () => {
    const { h, deps } = setup({ showSave: vi.fn(async () => null) })
    expect(await h.exportPdf({ meetingId: ID })).toEqual({ ok: true, value: null })
    expect(deps.renderPdf).not.toHaveBeenCalled()
  })
  it('needs a summary', async () => {
    const { h, deps } = setup({}, { has_summary: false })
    const r = await h.exportPdf({ meetingId: ID })
    expect(r.ok).toBe(false)
    expect(deps.showSave).not.toHaveBeenCalled()
  })
})

describe('openFolder', () => {
  it('opens an existing drive-letter folder, read from the backend by id', async () => {
    const { h, deps } = setup()
    expect(await h.openFolder({ meetingId: ID })).toEqual({ ok: true, value: undefined })
    expect(deps.openPath).toHaveBeenCalledWith('C:\\Notes\\w')
  })
  it.each(['\\\\host\\share\\x', '//host/share/x', '\\\\?\\C:\\x', '\\\\.\\C:\\x', 'relative\\x', 7, null])('refuses %s without touching the file system', async (folder) => {
    const { h, deps } = setup({}, { folder_path: folder })
    expect((await h.openFolder({ meetingId: ID })).ok).toBe(false)
    expect(deps.isDirectory).not.toHaveBeenCalled()
    expect(deps.openPath).not.toHaveBeenCalled()
  })
  it('refuses a file or a missing folder', async () => {
    const { h, deps } = setup({ isDirectory: vi.fn(async () => false) })
    expect((await h.openFolder({ meetingId: ID })).ok).toBe(false)
    expect(deps.openPath).not.toHaveBeenCalled()
  })
  it('reports a failed open in plain words', async () => {
    const { h } = setup({ openPath: vi.fn(async () => 'Failed to open path') })
    expect(await h.openFolder({ meetingId: ID })).toEqual({ ok: false, message: "Tala couldn't open the folder. Open it from File Explorer instead." })
  })
  it('takes only a meeting id', async () => {
    const { h, deps } = setup()
    expect((await h.openFolder({ meetingId: ID, path: 'C:\\Windows\\notepad.exe' })).ok).toBe(false)
    expect((await h.openFolder('C:\\Windows')).ok).toBe(false)
    expect(deps.openPath).not.toHaveBeenCalled()
  })
})

describe('pickFolder', () => {
  it('returns exactly what the dialog gave, or null', async () => {
    expect(await setup().h.pickFolder()).toEqual({ ok: true, value: 'D:\\Meetings' })
    expect(await setup({ showOpenFolder: async () => null }).h.pickFolder()).toEqual({ ok: true, value: null })
  })
})

describe('notify', () => {
  it('shows a notification when the window is not focused, and a click focuses that meeting', async () => {
    const { h, deps } = setup()
    await h.notify({ kind: 'summary', meetingId: ID })
    const [text, onClick] = vi.mocked(deps.showNotification).mock.calls[0]!
    expect(text).toEqual({ title: 'Summary ready', body: 'Tala finished the summary for “Weekly sync”.' })
    onClick()
    expect(deps.focusMeeting).toHaveBeenCalledWith(ID)
  })
  it('stays quiet while the window is focused', async () => {
    const { h, deps } = setup({ isWindowFocused: () => true })
    await h.notify({ kind: 'summary', meetingId: ID })
    expect(deps.showNotification).not.toHaveBeenCalled()
  })
  it('still notifies without a title when the backend does not answer', async () => {
    const { h, deps } = setup({ fetchFn: (async () => Promise.reject(new Error('down'))) as unknown as typeof fetch })
    await h.notify({ kind: 'transcript', meetingId: ID })
    expect(vi.mocked(deps.showNotification).mock.calls[0]?.[0].body).toContain('your meeting')
  })
  it('refuses a bad kind', async () => {
    const { h, deps } = setup()
    expect((await h.notify({ kind: 'model_download', meetingId: ID })).ok).toBe(false)
    expect(deps.showNotification).not.toHaveBeenCalled()
  })
})

describe('guard', () => {
  it('gives a non-app sender the generic message and never runs the handler', async () => {
    const handler = vi.fn(async () => ({ ok: true as const, value: 1 }))
    expect(await guard(false, handler, {})).toEqual({ ok: false, message: "Tala couldn't do that. Try again." })
    expect(handler).not.toHaveBeenCalled()
    expect(await guard(true, handler, {})).toEqual({ ok: true, value: 1 })
  })
})
