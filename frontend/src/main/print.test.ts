import { describe, expect, it, vi } from 'vitest'

vi.mock('electron', () => ({ BrowserWindow: class {} }))

import { renderPdf, type PrintWindow } from './print'

const never = <T>(): Promise<T> => new Promise<T>(() => undefined)

function fake(over: Partial<PrintWindow> = {}): PrintWindow {
  return { loadURL: async () => undefined, state: async () => 'ready', toPdf: async () => new Uint8Array([37]), onGone: () => undefined, destroy: vi.fn(), ...over }
}

describe('renderPdf', () => {
  it('returns the pdf and destroys the window', async () => {
    const w = fake()
    expect(await renderPdf(w, 'app://x')).toEqual(new Uint8Array([37]))
    expect(w.destroy).toHaveBeenCalledTimes(1)
  })
  it('times out when the page never loads, and still destroys the window', async () => {
    const w = fake({ loadURL: never })
    await expect(renderPdf(w, 'app://x', 20)).rejects.toThrow(/in time/)
    expect(w.destroy).toHaveBeenCalledTimes(1)
  })
  it('gives up when the renderer crashes', async () => {
    let gone: () => void = () => undefined
    const w = fake({ loadURL: never, onGone: (cb) => (gone = cb) })
    const p = renderPdf(w, 'app://x', 5_000)
    gone()
    await expect(p).rejects.toThrow(/couldn't make the PDF/)
    expect(w.destroy).toHaveBeenCalledTimes(1)
  })
  it('fails plainly when the page reports an error', async () => {
    await expect(renderPdf(fake({ state: async () => 'error' }), 'app://x')).rejects.toThrow(/couldn't make the PDF/)
  })
})
