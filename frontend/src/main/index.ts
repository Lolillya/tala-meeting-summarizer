import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { app, BrowserWindow, ipcMain, nativeTheme, session, shell } from 'electron'

// Phase 5 starts the Python backend here. Phase 4 runs on the in-memory fake API only.

// Only these Windows settings pages may be opened from the UI.
const SETTINGS_PAGES = new Set(['ms-settings:privacy-microphone', 'ms-settings:sound'])
const THEMES = new Set(['light', 'dark', 'system'])

const devUrl = process.env['ELECTRON_RENDERER_URL']
// Windows paths ignore case, and a shell can start Electron from "c:\..." while Chromium reports "C:/...",
// so paths are compared decoded and lower-cased.
const samePath = (a: string, b: string): boolean => decodeURIComponent(a).toLowerCase() === decodeURIComponent(b).toLowerCase()
const indexPath = pathToFileURL(join(__dirname, '../renderer/index.html')).pathname

/** The app's own page (its index file, with any query) or the dev server. Nothing else may load in the window. */
function isAppUrl(url: string): boolean {
  try {
    const parsed = new URL(url)
    if (!app.isPackaged && devUrl && parsed.origin === new URL(devUrl).origin) return true
    return parsed.protocol === 'file:' && parsed.host === '' && samePath(parsed.pathname, indexPath)
  } catch {
    return false
  }
}

function createWindow(): BrowserWindow {
  const win = new BrowserWindow({
    title: 'Tala',
    width: 1280,
    height: 800,
    // The minimum is the content area, not the frame: 960 x 600 is what the screens are designed for.
    useContentSize: true,
    minWidth: 960,
    minHeight: 600,
    show: false,
    autoHideMenuBar: true,
    webPreferences: { preload: join(__dirname, '../preload/index.js'), sandbox: true, contextIsolation: true }
  })
  win.once('ready-to-show', () => win.show())
  // The page title stays "Tala" whatever the HTML says.
  win.on('page-title-updated', (e) => e.preventDefault())
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  // A file dropped on the window, or a link, must not replace the app.
  win.webContents.on('will-navigate', (e, url) => {
    if (!isAppUrl(url)) e.preventDefault()
  })
  win.webContents.on('will-attach-webview', (e) => e.preventDefault())

  if (!app.isPackaged && devUrl) void win.loadURL(devUrl)
  else void win.loadFile(join(__dirname, '../renderer/index.html'))
  return win
}

app.whenReady().then(() => {
  // The renderer never gets the microphone or any other permission: Tala records through the backend.
  // The one exception is writing to the clipboard from the app's own page, for Copy notes.
  const allowed = (permission: string, url: string | undefined): boolean => permission === 'clipboard-sanitized-write' && isAppUrl(url ?? '')
  session.defaultSession.setPermissionRequestHandler((_webContents, permission, callback, details) => callback(allowed(permission, details.requestingUrl)))
  session.defaultSession.setPermissionCheckHandler((_webContents, permission, _origin, details) => allowed(permission, details.requestingUrl))

  const fromApp = (senderUrl: string | undefined): boolean => isAppUrl(senderUrl ?? '')

  ipcMain.handle('tala:open-settings-page', (e, page: unknown) => {
    if (fromApp(e.senderFrame?.url) && typeof page === 'string' && SETTINGS_PAGES.has(page)) return shell.openExternal(page)
  })
  // Keeps the native title bar in step with the app theme.
  ipcMain.handle('tala:set-theme', (e, theme: unknown) => {
    if (fromApp(e.senderFrame?.url) && typeof theme === 'string' && THEMES.has(theme)) nativeTheme.themeSource = theme as 'light' | 'dark' | 'system'
  })
  // Dev only: lets QA show the 960 x 600 minimum window from the scenario switch.
  ipcMain.handle('tala:dev-resize', (e, width: unknown, height: unknown) => {
    if (app.isPackaged || !fromApp(e.senderFrame?.url)) return
    if (typeof width !== 'number' || typeof height !== 'number' || !Number.isInteger(width) || !Number.isInteger(height)) return
    if (width < 960 || height < 600 || width > 10_000 || height > 10_000) return
    BrowserWindow.fromWebContents(e.sender)?.setContentSize(width, height)
  })
  createWindow()
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow()
  })
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})
