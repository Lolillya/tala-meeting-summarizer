/** Dev-only: the states of Settings and First run the fake API can start in. */
export const SETTINGS_SCENARIOS = ['settings', 'settings-needs-api-key', 'settings-save-failed', 'settings-offline'] as const
export type SettingsScenario = (typeof SETTINGS_SCENARIOS)[number]

export const FIRST_RUN_SCENARIOS = [
  'first-run-welcome',
  'first-run-about-you',
  'first-run-check-setup',
  'first-run-check-setup-downloading',
  'first-run-download',
  'first-run-download-failed',
  'first-run-needs-attention',
  'first-run-offline'
] as const
export type FirstRunScenario = (typeof FIRST_RUN_SCENARIOS)[number]

/** Every scenario the fake SettingsApi understands. */
export type SettingsApiScenario = SettingsScenario | FirstRunScenario

export type FirstRunStep = 'welcome' | 'about' | 'check'

export const FIRST_RUN_STEP: Record<FirstRunScenario, FirstRunStep> = {
  'first-run-welcome': 'welcome',
  'first-run-about-you': 'about',
  'first-run-check-setup': 'check',
  'first-run-check-setup-downloading': 'check',
  'first-run-download': 'check',
  'first-run-download-failed': 'check',
  'first-run-needs-attention': 'check',
  'first-run-offline': 'check'
}

export function isSettingsScenario(value: string | null | undefined): value is SettingsScenario {
  return SETTINGS_SCENARIOS.some((s) => s === value)
}

export function isFirstRunScenario(value: string | null | undefined): value is FirstRunScenario {
  return FIRST_RUN_SCENARIOS.some((s) => s === value)
}
