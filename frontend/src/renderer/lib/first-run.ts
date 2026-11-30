import { isFirstRunScenario } from '@api'

// First run is frontend-only: the contract keeps its "done" flag out of Settings (§3), so it lives here.
const KEY = 'tala-first-run-done'

export function isFirstRunDone(): boolean {
  try {
    return localStorage.getItem(KEY) === '1'
  } catch {
    return false
  }
}

export function markFirstRunDone(): void {
  try {
    localStorage.setItem(KEY, '1')
  } catch {
    // Storage can be blocked; First run then shows again next time, which is harmless.
  }
}

/**
 * First run replaces the app on a first launch. A dev `?scenario=` is a hand-picked state, so it opens First run
 * only for a first-run scenario and never because the flag is missing.
 * Phase 5: the whole app runs on scenario fakes until the real client lands, and the e2e tests drive the built (production)
 * app through `?scenario=`, so this is not limited to `import.meta.env.DEV` yet. When the fakes go, the scenario code goes
 * with them, or is built only when `VITE_TALA_SCENARIOS=1` is set for the e2e build.
 */
export function shouldShowFirstRun(scenario: string | null, done: boolean): boolean {
  return scenario === null ? !done : isFirstRunScenario(scenario)
}
