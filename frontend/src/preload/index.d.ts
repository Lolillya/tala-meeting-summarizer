export {}

declare global {
  interface Window {
    /** Present only inside Electron. */
    tala?: {
      openSettingsPage: (page: 'ms-settings:privacy-microphone' | 'ms-settings:sound') => Promise<void>
      setTheme: (theme: 'light' | 'dark' | 'system') => Promise<void>
      devResize: (width: number, height: number) => Promise<void>
    }
  }
}
