import type { BackendState } from '../shared/backend-state'

declare global {
  interface Window {
    /** Present only inside Electron. */
    tala?: {
      openSettingsPage: (page: 'ms-settings:privacy-microphone' | 'ms-settings:sound') => Promise<void>
      setTheme: (theme: 'light' | 'dark' | 'system') => Promise<void>
      devResize: (width: number, height: number) => Promise<void>
      /** The local backend: starting, ready (base URL and session token), failed, or off (dev/test switch). */
      backend: () => Promise<BackendState>
      /** Calls `cb` on every change. Returns the unsubscribe function. */
      onBackendState: (cb: (state: BackendState) => void) => () => void
      retryBackend: () => Promise<void>
      quit: () => Promise<void>
    }
  }
}
