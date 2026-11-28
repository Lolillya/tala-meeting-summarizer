import { SCENARIOS, type Scenario } from '@api'
import type { ThemePreference } from '@/lib/theme'

interface DevPanelProps {
  scenario: Scenario
  theme: ThemePreference
  onScenario: (scenario: Scenario) => void
  onTheme: (theme: ThemePreference) => void
}

const THEMES: { value: ThemePreference; label: string }[] = [
  { value: 'light', label: 'Light' },
  { value: 'dark', label: 'Dark' },
  { value: 'system', label: 'Match Windows' }
]

/** Dev only (never in a build): picks the fake API's scenario and the theme. Also set by ?scenario= and ?theme=. */
export function DevPanel({ scenario, theme, onScenario, onTheme }: DevPanelProps) {
  return (
    <form aria-label="Dev switches" className="fixed right-2 bottom-2 z-50 flex items-center gap-2 rounded-md border bg-popover p-2 text-caption shadow-md">
      <label className="flex items-center gap-1">
        Scenario
        <select className="h-8 rounded-sm border border-input bg-card px-1 text-foreground" value={scenario} onChange={(e) => onScenario(e.target.value as Scenario)}>
          {SCENARIOS.map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
      </label>
      <label className="flex items-center gap-1">
        Theme
        <select className="h-8 rounded-sm border border-input bg-card px-1 text-foreground" value={theme} onChange={(e) => onTheme(e.target.value as ThemePreference)}>
          {THEMES.map((t) => (
            <option key={t.value} value={t.value}>
              {t.label}
            </option>
          ))}
        </select>
      </label>
    </form>
  )
}
