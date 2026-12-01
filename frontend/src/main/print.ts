import { BrowserWindow } from 'electron'
import { join } from 'node:path'
import { UserError } from './files-logic'

const WAIT_MS = 20_000

/**
 * The summary as a PDF. A hidden window loads the app's own page in print mode (`?print=<id>`): it shows only the
 * summary, always in the light theme, with no sidebar, tabs or buttons. It sets `data-print` on <html> when it is done.
 */
export async function renderSummaryPdf(pageUrl: string, meetingId: string): Promise<Uint8Array> {
  const url = new URL(pageUrl)
  url.searchParams.set('print', meetingId)
  const win = new BrowserWindow({
    show: false,
    width: 900,
    height: 1200,
    webPreferences: { preload: join(__dirname, '../preload/index.js'), sandbox: true, contextIsolation: true, backgroundThrottling: false }
  })
  try {
    win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
    win.webContents.on('will-navigate', (e) => e.preventDefault())
    await win.loadURL(url.toString())
    const deadline = Date.now() + WAIT_MS
    for (;;) {
      const state: unknown = await win.webContents.executeJavaScript('document.documentElement.dataset.print')
      if (state === 'ready') break
      if (state === 'error') throw new UserError("Tala couldn't make the PDF. Try again.")
      if (Date.now() > deadline) throw new UserError("Tala couldn't make the PDF in time. Try again.")
      await new Promise((r) => setTimeout(r, 100))
    }
    return await win.webContents.printToPDF({ pageSize: 'A4', printBackground: true })
  } finally {
    win.destroy()
  }
}
