export type ThemePreference = 'light' | 'dark' | 'system'

const KEY = 'tala-theme'

export function isThemePreference(value: unknown): value is ThemePreference {
  return value === 'light' || value === 'dark' || value === 'system'
}

export function readStoredTheme(): ThemePreference {
  try {
    const stored = localStorage.getItem(KEY)
    return isThemePreference(stored) ? stored : 'system'
  } catch {
    return 'system'
  }
}

/** Sets data-theme on <html>. "system" follows Windows and keeps following it until the next call. */
export function applyTheme(preference: ThemePreference): () => void {
  try {
    localStorage.setItem(KEY, preference)
  } catch {
    // Storage can be blocked; the theme still applies for this session.
  }
  void window.tala?.setTheme(preference)

  const media = window.matchMedia('(prefers-color-scheme: dark)')
  const set = (): void => {
    document.documentElement.dataset.theme = preference === 'system' ? (media.matches ? 'dark' : 'light') : preference
  }
  set()
  if (preference !== 'system') return () => undefined
  media.addEventListener('change', set)
  return () => media.removeEventListener('change', set)
}
