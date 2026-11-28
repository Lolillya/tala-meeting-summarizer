import { useEffect, useState } from 'react'
import { createFakeApi, parseScenario, type FakeTalaApi, type Scenario } from '@api'
import { AppShell } from '@/components/app-shell'
import { DevPanel } from '@/components/dev-panel'
import { RecordScreen } from '@/features/record/record-screen'
import { applyTheme, isThemePreference, readStoredTheme, type ThemePreference } from '@/lib/theme'

// Phase 5 swaps the fake for the HTTP client behind the same TalaApi interface.
function useFakeApi(scenario: Scenario): FakeTalaApi | null {
  const [api, setApi] = useState<FakeTalaApi | null>(null)
  useEffect(() => {
    const next = createFakeApi(scenario)
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the fake owns timers, so it is created and disposed with the effect
    setApi(next)
    return () => {
      next.dispose()
      setApi(null)
    }
  }, [scenario])
  return api
}

export function App() {
  const params = new URLSearchParams(window.location.search)
  const [scenario, setScenario] = useState<Scenario>(() => parseScenario(params.get('scenario')))
  const [theme, setTheme] = useState<ThemePreference>(() => {
    const fromUrl = params.get('theme')
    return isThemePreference(fromUrl) ? fromUrl : readStoredTheme()
  })
  const api = useFakeApi(scenario)

  useEffect(() => applyTheme(theme), [theme])
  useEffect(() => {
    if (scenario === 'recording-960x600') void window.tala?.devResize(960, 600)
  }, [scenario])

  return (
    <AppShell>
      {api ? <RecordScreen key={scenario} api={api} /> : null}
      {import.meta.env.DEV ? <DevPanel scenario={scenario} theme={theme} onScenario={setScenario} onTheme={setTheme} /> : null}
    </AppShell>
  )
}
