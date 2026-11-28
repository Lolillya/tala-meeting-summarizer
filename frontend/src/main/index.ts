import { join } from 'node:path'
import { app, BrowserWindow, ipcMain, nativeTheme, shell } from 'electron'

// Phase 5 starts the Python backend here. Phase 4 runs on the in-memory fake API only.

// Only these Windows settings pages may be opened from the UI.
const SETTINGS_PAGES = new Set(['ms-settings:privacy-microphone', 'ms-settings:sound'])
const THEMES = new Set(['light', 'dark', 'system'])

function createWindow(): BrowserWindow {
  const win = new BrowserWindow({
    title: 'Tala',
    width: 1280,
    height: 800,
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

  const devUrl = process.env['ELECTRON_RENDERER_URL']
  if (!app.isPackaged && devUrl) void win.loadURL(devUrl)
  else void win.loadFile(join(__dirname, '../renderer/index.html'))
  return win
}

app.whenReady().then(() => {
  ipcMain.handle('tala:open-settings-page', (_e, page: string) => {
    if (SETTINGS_PAGES.has(page)) return shell.openExternal(page)
  })
  // Keeps the native title bar in step with the app theme.
  ipcMain.handle('tala:set-theme', (_e, theme: string) => {
    if (THEMES.has(theme)) nativeTheme.themeSource = theme as 'light' | 'dark' | 'system'
  })
  // Dev only: lets QA show the 960 x 600 minimum window from the scenario switch.
  ipcMain.handle('tala:dev-resize', (e, width: number, height: number) => {
    if (!app.isPackaged) BrowserWindow.fromWebContents(e.sender)?.setContentSize(width, height)
  })
  createWindow()
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow()
  })
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})
