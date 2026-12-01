import { stat, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { app, BrowserWindow, dialog, ipcMain, nativeTheme, net, Notification, protocol, session, shell } from 'electron'
import type { BackendState } from '../shared/backend-state'
import { createBackend } from './backend'
import { createFileHandlers, guard, type Result } from './files'
import { renderSummaryPdf } from './print'
import { APP_ID, APP_ORIGIN, backendDisabled, isAppUrl as isAppUrlIn, resolveAppFile, spawnPlan } from './backend-logic'

// Toasts show "Tala" and a click opens Tala only when this matches the installer's shortcut.
// In dev there is no matching shortcut, so dev uses its own id and never borrows the installed app's.
app.setAppUserModelId(app.isPackaged ? APP_ID : process.execPath)

// The page loads from app://tala, not file://: a file page sends "Origin: null", which the backend refuses on purpose.
protocol.registerSchemesAsPrivileged([{ scheme: 'app', privileges: { standard: true, secure: true, supportFetchAPI: true } }])

// Only these Windows settings pages may be opened from the UI.
const SETTINGS_PAGES = new Set(['ms-settings:privacy-microphone', 'ms-settings:sound'])
const THEMES = new Set(['light', 'dark', 'system'])

const devUrl = !app.isPackaged ? process.env['ELECTRON_RENDERER_URL'] : undefined
const devOrigin = devUrl ? new URL(devUrl).origin : undefined
const rendererRoot = join(__dirname, '../renderer')
// Dev and test switch. It does nothing in an installed Tala.
const noBackend = backendDisabled({ isPackaged: app.isPackaged, env: process.env })
// Quit goes through before-quit: ask first if a recording runs, then stop the backend. 'done' lets the windows close.
let quitStage: 'idle' | 'stopping' | 'done' = 'idle'

/** The app's own page or the dev server. Nothing else may load in the window. */
const isAppUrl = (url: string): boolean => isAppUrlIn(url, devOrigin)

const backend = createBackend(
  () => spawnPlan({ isPackaged: app.isPackaged, env: process.env, resourcesPath: process.resourcesPath, appPath: app.getAppPath(), devOrigin }),
  (state) => {
    for (const w of BrowserWindow.getAllWindows()) if (isAppUrl(w.webContents.getURL())) w.webContents.send('tala:backend-state', state)
  }
)

// The app's own window. The hidden PDF window is never this one.
let mainWindow: BrowserWindow | null = null
const FORMAT_NAMES: Record<string, string> = { md: 'Markdown', docx: 'Word document', txt: 'Text file', pdf: 'PDF' }
const shownNotifications = new Set<Notification>() // held until closed, or Windows drops the click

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
  mainWindow = win
  win.on('closed', () => {
    if (mainWindow === win) mainWindow = null
  })
  win.once('ready-to-show', () => win.show())
  // Closing the window is a quit, so the "Tala is recording" question runs while the window still exists.
  win.on('close', (e) => {
    if (quitStage === 'done' || noBackend) return
    e.preventDefault()
    app.quit()
  })
  // The page title stays "Tala" whatever the HTML says.
  win.on('page-title-updated', (e) => e.preventDefault())
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  // A file dropped on the window, or a link, must not replace the app.
  win.webContents.on('will-navigate', (e, url) => {
    if (!isAppUrl(url)) e.preventDefault()
  })
  win.webContents.on('will-attach-webview', (e) => e.preventDefault())

  if (!app.isPackaged && devUrl) void win.loadURL(devUrl)
  else void win.loadURL(`${APP_ORIGIN}/index.html`)
  return win
}

// A second Tala would run a second backend over the first one's files: focus the first window and quit.
const gotLock = app.requestSingleInstanceLock()
if (!gotLock) app.quit()
app.on('second-instance', () => {
  const win = mainWindow ?? (app.isReady() && quitStage === 'idle' ? createWindow() : undefined)
  if (!win) return
  if (win.isMinimized()) win.restore()
  win.focus()
})

app.whenReady().then(() => {
  if (!gotLock) return
  protocol.handle('app', (req) => {
    const url = new URL(req.url)
    const file = url.host === 'tala' ? resolveAppFile(rendererRoot, url.pathname) : null
    return file ? net.fetch(pathToFileURL(file).toString()) : new Response('Not found', { status: 404 })
  })

  // The renderer never gets the microphone or any other permission: Tala records through the backend.
  // The one exception is writing to the clipboard from the app's own page, for Copy notes.
  const allowed = (permission: string, url: string | undefined): boolean => permission === 'clipboard-sanitized-write' && isAppUrl(url ?? '')
  session.defaultSession.setPermissionRequestHandler((_webContents, permission, callback, details) => callback(allowed(permission, details.requestingUrl)))
  session.defaultSession.setPermissionCheckHandler((_webContents, permission, _origin, details) => allowed(permission, details.requestingUrl))

  const fromApp = (senderUrl: string | undefined): boolean => isAppUrl(senderUrl ?? '')

  // Files and folders. Main holds the token and does the backend calls; the renderer sends a meeting id, never a path.
  const files = createFileHandlers({
    connection: () => {
      const s = backend.state()
      return s.state === 'ready' ? { baseUrl: s.baseUrl, token: s.token } : null
    },
    fetchFn: fetch,
    showSave: async ({ defaultName, format }) => {
      const options = { defaultPath: join(app.getPath('documents'), defaultName), filters: [{ name: FORMAT_NAMES[format] ?? 'File', extensions: [format] }] }
      const { canceled, filePath } = await (mainWindow ? dialog.showSaveDialog(mainWindow, options) : dialog.showSaveDialog(options))
      return canceled || !filePath ? null : filePath
    },
    showOpenFolder: async () => {
      const options = { properties: ['openDirectory' as const, 'createDirectory' as const] }
      const { canceled, filePaths } = await (mainWindow ? dialog.showOpenDialog(mainWindow, options) : dialog.showOpenDialog(options))
      return canceled ? null : (filePaths[0] ?? null)
    },
    writeFile: (path, data) => writeFile(path, data),
    isDirectory: (path) => stat(path).then((s) => s.isDirectory(), () => false),
    openPath: (path) => shell.openPath(path),
    renderPdf: (id) => renderSummaryPdf(devUrl ?? `${APP_ORIGIN}/index.html`, id),
    isWindowFocused: () => mainWindow?.isFocused() ?? false,
    showNotification: ({ title, body }, onClick) => {
      if (!Notification.isSupported()) return
      const n = new Notification({ title, body })
      shownNotifications.add(n)
      n.on('click', onClick)
      n.on('close', () => shownNotifications.delete(n))
      n.show()
    },
    focusMeeting: (id) => {
      if (!mainWindow) return
      if (mainWindow.isMinimized()) mainWindow.restore()
      mainWindow.show()
      mainWindow.focus()
      mainWindow.webContents.send('tala:open-meeting', id)
    }
  })
  const fileChannels: Record<string, (arg: unknown) => Promise<Result<unknown>>> = {
    'tala:export': files.exportMeeting,
    'tala:export-pdf': files.exportPdf,
    'tala:open-folder': files.openFolder,
    'tala:pick-folder': files.pickFolder,
    'tala:notify': files.notify
  }
  for (const [channel, handler] of Object.entries(fileChannels)) {
    ipcMain.handle(channel, (e, arg: unknown) => guard(fromApp(e.senderFrame?.url), handler, arg))
  }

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
  ipcMain.handle('tala:backend', (e): BackendState | undefined => (fromApp(e.senderFrame?.url) ? (noBackend ? { state: 'off' } : backend.state()) : undefined))
  ipcMain.handle('tala:backend-retry', (e) => {
    if (fromApp(e.senderFrame?.url) && !noBackend) return backend.retry()
  })
  ipcMain.handle('tala:quit', (e) => {
    if (fromApp(e.senderFrame?.url)) app.quit()
  })
  if (!noBackend) void backend.start()
  createWindow()
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow()
  })
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})

// Quit: ask first if a recording runs, then stop the backend (POST /shutdown, up to 30 s, then kill) before exiting.
app.on('before-quit', (e) => {
  if (quitStage === 'done' || noBackend) return
  e.preventDefault()
  if (quitStage === 'stopping') return
  quitStage = 'stopping'
  void (async () => {
    if (await backend.recording()) {
      const win = mainWindow
      const options = {
        type: 'question' as const,
        title: 'Tala',
        message: 'Tala is recording',
        detail: 'Stop and quit saves the audio from this meeting on this PC, then closes Tala.',
        buttons: ['Stop and quit', 'Keep recording'],
        defaultId: 1,
        cancelId: 1,
        noLink: true
      }
      const { response } = await (win ? dialog.showMessageBox(win, options) : dialog.showMessageBox(options))
      if (response !== 0) {
        quitStage = 'idle'
        return
      }
    }
    await backend.stop()
    quitStage = 'done'
    app.quit()
  })()
})
