import { BrowserWindow } from 'electron'
import { join } from 'node:path'
import { UserError } from './files-logic'

const WAIT_MS = 20_000
const FAILED = "Tala couldn't make the PDF. Try again."

/** The slice of a window that `renderPdf` uses, so a test can fake it. */
export interface PrintWindow {
  loadURL: (url: string) => Promise<unknown>
  state: () => Promise<unknown>
  toPdf: () => Promise<Uint8Array>
  onGone: (cb: () => void) => void
  destroy: () => void
}

/** Runs the whole render against one deadline and a crashed renderer. The window is always destroyed. */
export async function renderPdf(win: PrintWindow, url: string, waitMs = WAIT_MS): Promise<Uint8Array> {
  let timer: ReturnType<typeof setTimeout> | undefined
  let stop = false
  const limit = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new UserError("Tala couldn't make the PDF in time. Try again.")), waitMs)
    win.onGone(() => reject(new UserError(FAILED)))
  })
  const work = (async () => {
    await win.loadURL(url)
    for (;;) {
      const state = await win.state()
      if (state === 'ready') break
      if (state === 'error') throw new UserError(FAILED)
      if (stop) throw new UserError(FAILED)
      await new Promise((r) => setTimeout(r, 100))
    }
    return win.toPdf()
  })()
  work.catch(() => undefined) // a late failure after the race is settled is not unhandled
  try {
    return await Promise.race([work, limit])
  } finally {
    stop = true
    clearTimeout(timer)
    win.destroy()
  }
}

/**
 * The summary as a PDF. A hidden window loads the app's own page in print mode (`?print=<id>`): it shows only the
 * summary, always in the light theme, with no sidebar, tabs or buttons. It sets `data-print` on <html> when it is done.
 */
export function renderSummaryPdf(pageUrl: string, meetingId: string): Promise<Uint8Array> {
  const url = new URL(pageUrl)
  url.searchParams.set('print', meetingId)
  const win = new BrowserWindow({
    show: false,
    width: 900,
    height: 1200,
    webPreferences: { preload: join(__dirname, '../preload/index.js'), sandbox: true, contextIsolation: true, backgroundThrottling: false }
  })
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  win.webContents.on('will-navigate', (e) => e.preventDefault())
  return renderPdf(
    {
      loadURL: (u) => win.loadURL(u),
      state: () => win.webContents.executeJavaScript('document.documentElement.dataset.print'),
      toPdf: () => win.webContents.printToPDF({ pageSize: 'A4', printBackground: true }),
      onGone: (cb) => win.webContents.once('render-process-gone', cb),
      destroy: () => win.destroy()
    },
    url.toString()
  )
}
