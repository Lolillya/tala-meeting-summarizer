import { useEffect, useState } from 'react'
import {
  createFakeApi,
  createFakeMeetingsApi,
  INITIAL_QUERY,
  isMeetingsScenario,
  MEETINGS_SCENARIOS,
  parseScenario,
  SCENARIOS,
  type FakeMeetingsApi,
  type FakeTalaApi,
  type MeetingsScenario
} from '@api'
import { AppShell, type View } from '@/components/app-shell'
import { DevPanel } from '@/components/dev-panel'
import { MeetingsScreen } from '@/features/meetings/meetings-screen'
import { RecordScreen } from '@/features/record/record-screen'
import { applyTheme, isThemePreference, readStoredTheme, type ThemePreference } from '@/lib/theme'

const ALL_SCENARIOS = [...SCENARIOS, ...MEETINGS_SCENARIOS]

// Phase 5 swaps the fakes for the HTTP client behind the same interfaces.
function useFakeApis(scenario: string): { record: FakeTalaApi; meetings: FakeMeetingsApi } | null {
  const [apis, setApis] = useState<{ record: FakeTalaApi; meetings: FakeMeetingsApi } | null>(null)
  useEffect(() => {
    // A Meetings scenario leaves Record on "ready", and a Record scenario leaves Meetings on the design list.
    const next = {
      record: createFakeApi(isMeetingsScenario(scenario) ? 'ready' : parseScenario(scenario)),
      meetings: createFakeMeetingsApi(isMeetingsScenario(scenario) ? scenario : 'meetings')
    }
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the fakes own timers, so they are created and disposed with the effect
    setApis(next)
    return () => {
      next.record.dispose()
      next.meetings.dispose()
      setApis(null)
    }
  }, [scenario])
  return apis
}

function initialScenario(raw: string | null): string {
  return isMeetingsScenario(raw) ? raw : parseScenario(raw)
}

export function App() {
  const params = new URLSearchParams(window.location.search)
  const [scenario, setScenario] = useState(() => initialScenario(params.get('scenario')))
  const [view, setView] = useState<View>(() => (isMeetingsScenario(scenario) ? 'meetings' : 'record'))
  const [theme, setTheme] = useState<ThemePreference>(() => {
    const fromUrl = params.get('theme')
    return isThemePreference(fromUrl) ? fromUrl : readStoredTheme()
  })
  const apis = useFakeApis(scenario)

  useEffect(() => applyTheme(theme), [theme])
  useEffect(() => {
    if (scenario === 'recording-960x600' || scenario === 'meetings-960x600') void window.tala?.devResize(960, 600)
  }, [scenario])

  const changeScenario = (next: string): void => {
    setScenario(next)
    setView(isMeetingsScenario(next) ? 'meetings' : 'record')
  }

  return (
    <AppShell view={view} onNavigate={setView}>
      {apis ? (
        <>
          {/* Record stays mounted, hidden, so a running recording keeps its state while Meetings is open. */}
          <div className="h-full" hidden={view !== 'record'}>
            <RecordScreen key={scenario} api={apis.record} active={view === 'record'} />
          </div>
          {view === 'meetings' ? (
            <MeetingsScreen
              key={scenario}
              api={apis.meetings}
              onNewRecording={() => setView('record')}
              initialQuery={isMeetingsScenario(scenario) ? INITIAL_QUERY[scenario as MeetingsScenario] : undefined}
            />
          ) : null}
        </>
      ) : null}
      {import.meta.env.DEV ? <DevPanel scenario={scenario} scenarios={ALL_SCENARIOS} theme={theme} onScenario={changeScenario} onTheme={setTheme} /> : null}
    </AppShell>
  )
}
