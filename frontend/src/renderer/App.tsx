import { useCallback, useEffect, useRef, useState } from 'react'
import {
  createFakeApi,
  countPeople,
  createFakeMeetingApi,
  createFakeMeetingsApi,
  createFakeProcessingApi,
  createFakeSettingsApi,
  FIRST_RUN_SCENARIOS,
  FIRST_RUN_STEP,
  INITIAL_QUERY,
  isFirstRunScenario,
  isMeetingScenario,
  isMeetingsScenario,
  isProcessingScenario,
  isSettingsScenario,
  MEETING_SCENARIOS,
  MEETINGS_SCENARIOS,
  parseScenario,
  PROCESSING_SCENARIOS,
  SCENARIO_MEETING_ID,
  SCENARIO_OVERLAY,
  SCENARIO_TAB,
  SCENARIOS,
  SETTINGS_SCENARIOS,
  type FakeMeetingApi,
  type FakeMeetingsApi,
  type FakeProcessingApi,
  type FakeSettingsApi,
  type FakeTalaApi,
  type MeetingDirectory,
  type MeetingSource,
  type MeetingsScenario
} from '@api'
import { AppShell, type View } from '@/components/app-shell'
import { BackendScreen } from '@/components/backend-screen'
import { DevPanel } from '@/components/dev-panel'
import { MeetingScreen } from '@/features/meeting/meeting-screen'
import { FirstRun } from '@/features/first-run/first-run-screen'
import { MeetingsScreen } from '@/features/meetings/meetings-screen'
import { ProcessingScreen } from '@/features/processing/processing-screen'
import type { StoppedHandler } from '@/features/record/use-recorder'
import { RecordScreen } from '@/features/record/record-screen'
import { SettingsScreen } from '@/features/settings/settings-screen'
import { useBackend } from '@/lib/use-backend'
import { isFirstRunDone, markFirstRunDone, shouldShowFirstRun } from '@/lib/first-run'
import { routeForRow, type Route } from '@/lib/routes'
import { applyTheme, isThemePreference, readStoredTheme, type ThemePreference } from '@/lib/theme'

const ALL_SCENARIOS = [...SCENARIOS, ...MEETINGS_SCENARIOS, ...PROCESSING_SCENARIOS, ...MEETING_SCENARIOS, ...SETTINGS_SCENARIOS, ...FIRST_RUN_SCENARIOS]

interface Fakes {
  record: FakeTalaApi
  meetings: FakeMeetingsApi
  processing: FakeProcessingApi
  meeting: FakeMeetingApi
  settings: FakeSettingsApi
}

const isScenarioOfOtherScreen = (scenario: string): boolean =>
  isMeetingsScenario(scenario) || isProcessingScenario(scenario) || isMeetingScenario(scenario) || isSettingsScenario(scenario) || isFirstRunScenario(scenario)

// Phase 5 swaps the fakes for the HTTP client behind the same interfaces.
function createFakes(scenario: string): Fakes {
  // A Meetings, Processing or Meeting scenario leaves Record on "ready", and a Record scenario leaves Meetings on the design list.
  const record = createFakeApi(isScenarioOfOtherScreen(scenario) ? 'ready' : parseScenario(scenario))
  const meetings = createFakeMeetingsApi(isMeetingsScenario(scenario) ? scenario : 'meetings')
  // Processing follows the list (and Record, for a meeting that was just recorded), unless a scenario fixes its state.
  const source: MeetingSource = {
    async find(id) {
      try {
        // A Meeting scenario's meeting is known to the Meeting fake.
        const scenarioMeeting = meeting.known(id)
        if (scenarioMeeting) return scenarioMeeting
        // Record first: a meeting that was just recorded is newer than any list row (the fakes' ids can collide).
        const recorded = await record.getMeeting(id).catch(() => undefined)
        if (!recorded) {
          const row = (await meetings.listMeetings()).find((m) => m.id === id)
          return row && { title: row.title, started_at: row.started_at, duration_s: row.duration_s, status: row.status }
        }
        return {
          title: recorded.title,
          started_at: recorded.started_at,
          duration_s: Math.max(0, Math.round((Date.now() - Date.parse(recorded.started_at)) / 1000)),
          attendees: recorded.attendees,
          status: 'stopping'
        }
      } catch {
        return undefined
      }
    },
    async remove(id) {
      meetings.remove(id)
    }
  }
  const processing = createFakeProcessingApi(isProcessingScenario(scenario) ? scenario : 'auto', source)
  // The Meeting screen shows a meeting in the status the list or Processing give it, and Generate summary reaches whoever owns that status.
  const directory: MeetingDirectory = {
    async find(id) {
      const recorded = await record.getMeeting(id).catch(() => undefined)
      // A meeting just recorded, or the one a Processing scenario opens, lives in the Processing fake.
      if (recorded || id === SCENARIO_MEETING_ID) {
        const p = await processing.getMeeting(id).catch(() => undefined)
        return p && { title: p.title, started_at: p.started_at, duration_s: p.duration_s, attendees: p.attendees, attendee_count: countPeople(p.attendees), status: p.status }
      }
      const row = (await meetings.listMeetings()).find((m) => m.id === id)
      return row && { title: row.title, started_at: row.started_at, duration_s: row.duration_s, attendee_count: row.attendee_count, status: row.status }
    },
    async requestSummary(id) {
      const recorded = await record.getMeeting(id).catch(() => undefined)
      if (recorded || id === SCENARIO_MEETING_ID) processing.startSummary(id)
      else await meetings.requestSummary(id)
    },
    async update(id, patch) {
      meetings.update(id, patch)
    },
    async remove(id) {
      meetings.remove(id)
    }
  }
  const meeting = createFakeMeetingApi(isMeetingScenario(scenario) ? scenario : 'auto', directory)
  const settings = createFakeSettingsApi(isSettingsScenario(scenario) || isFirstRunScenario(scenario) ? scenario : 'settings')
  return { record, meetings, processing, meeting, settings }
}

function useFakeApis(scenario: string): Fakes | null {
  const [apis, setApis] = useState<Fakes | null>(null)
  useEffect(() => {
    const next = createFakes(scenario)
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the fakes own timers, so they are created and disposed with the effect
    setApis(next)
    return () => {
      next.record.dispose()
      next.meetings.dispose()
      next.processing.dispose()
      next.meeting.dispose()
      next.settings.dispose()
      setApis(null)
    }
  }, [scenario])
  return apis
}

function initialScenario(raw: string | null): string {
  return isMeetingsScenario(raw) || isProcessingScenario(raw) || isMeetingScenario(raw) || isSettingsScenario(raw) || isFirstRunScenario(raw) ? raw : parseScenario(raw)
}

function routeFor(scenario: string): Route {
  if (isProcessingScenario(scenario)) return { name: 'processing', id: SCENARIO_MEETING_ID, diskFull: scenario === 'processing-transcribing-disk-full' }
  if (isMeetingScenario(scenario)) return { name: 'meeting', id: SCENARIO_MEETING_ID, tab: SCENARIO_TAB[scenario], overlay: SCENARIO_OVERLAY[scenario] }
  if (isSettingsScenario(scenario)) return { name: 'settings' }
  return { name: isMeetingsScenario(scenario) ? 'meetings' : 'record' }
}

export function App() {
  const params = new URLSearchParams(window.location.search)
  const [scenario, setScenario] = useState(() => initialScenario(params.get('scenario')))
  const [route, setRoute] = useState<Route>(() => routeFor(scenario))
  const [theme, setTheme] = useState<ThemePreference>(() => {
    const fromUrl = params.get('theme')
    return isThemePreference(fromUrl) ? fromUrl : readStoredTheme()
  })
  // First run replaces the app on a first launch, and never shows again once it is finished.
  const [firstRun, setFirstRun] = useState(() => shouldShowFirstRun(params.get('scenario'), isFirstRunDone()))
  const apis = useFakeApis(scenario)
  const backend = useBackend()

  useEffect(() => applyTheme(theme), [theme])
  useEffect(() => {
    if (scenario === 'recording-960x600' || scenario === 'meetings-960x600' || scenario === 'meeting-summary-960x600') void window.tala?.devResize(960, 600)
  }, [scenario])

  const changeScenario = (next: string): void => {
    setScenario(next)
    setRoute(routeFor(next))
    setFirstRun(isFirstRunScenario(next))
  }

  const toMeetings = useCallback(() => setRoute({ name: 'meetings' }), [])
  const toRecord = useCallback(() => setRoute({ name: 'record' }), [])
  const toSettings = useCallback(() => setRoute({ name: 'settings' }), [])
  const finishFirstRun = useCallback(() => {
    markFirstRunDone()
    setFirstRun(false)
    setRoute({ name: 'record' })
  }, [])
  const openMeeting = useCallback((id: string) => setRoute({ name: 'meeting', id }), [])
  const diskFullIds = useRef(new Set<string>())
  // Tala is working on the meeting (a summary after Generate summary, say): that's the Processing screen.
  const openProcessingFor = useCallback((id: string) => setRoute({ name: 'processing', id, diskFull: diskFullIds.current.has(id) }), [])
  // After Stop, once the audio is saved, Tala moves on to transcribing it.
  // Meetings whose recording stopped because the disk was full (diskFullIds), so the alert shows whenever Processing opens for them.
  const openProcessing = useCallback<StoppedHandler>((id, reason, { navigate }) => {
    if (reason === 'disk_full') diskFullIds.current.add(id)
    if (navigate) setRoute({ name: 'processing', id, diskFull: diskFullIds.current.has(id) })
  }, [])

  const shellView: View = route.name === 'record' ? 'record' : route.name === 'settings' ? 'settings' : 'meetings'
  const devPanel = import.meta.env.DEV ? <DevPanel scenario={scenario} scenarios={ALL_SCENARIOS} theme={theme} onScenario={changeScenario} onTheme={setTheme} /> : null

  // The window shows at once. The real screens wait for the backend (Phase 5 swaps the fakes for its HTTP client).
  if (backend.state === 'starting') return <BackendScreen />
  if (backend.state === 'failed') return <BackendScreen failure={backend.message} />

  if (firstRun) {
    return (
      <>
        {apis ? <FirstRun key={scenario} api={apis.settings} initialStep={isFirstRunScenario(scenario) ? FIRST_RUN_STEP[scenario] : 'welcome'} onFinish={finishFirstRun} /> : null}
        {devPanel}
      </>
    )
  }

  return (
    <AppShell view={shellView} onNavigate={(view) => setRoute({ name: view })}>
      {apis ? (
        <>
          {/* Record stays mounted, hidden, so a running recording keeps its state while another screen is open. */}
          <div className="h-full" hidden={route.name !== 'record'}>
            <RecordScreen key={scenario} api={apis.record} active={route.name === 'record'} onOpenSettings={toSettings} onStopped={openProcessing} />
          </div>
          {route.name === 'meetings' ? (
            <MeetingsScreen
              key={scenario}
              api={apis.meetings}
              onNewRecording={toRecord}
              onOpenMeeting={(item) => {
                const next = routeForRow(item, diskFullIds.current)
                if (next) setRoute(next)
              }}
              initialQuery={isMeetingsScenario(scenario) ? INITIAL_QUERY[scenario as MeetingsScenario] : undefined}
            />
          ) : null}
          {route.name === 'processing' ? (
            <ProcessingScreen
              key={route.id}
              api={apis.processing}
              meetingId={route.id}
              diskFull={route.diskFull}
              onBack={toMeetings}
              onNewRecording={toRecord}
              onOpenSettings={toSettings}
              onOpenMeeting={openMeeting}
              onDeleted={toMeetings}
            />
          ) : null}
          {route.name === 'meeting' ? (
            <MeetingScreen
              key={route.id}
              api={apis.meeting}
              meetingId={route.id}
              initialTab={route.tab}
              initialOverlay={route.overlay}
              onBack={toMeetings}
              onDeleted={toMeetings}
              onOpenProcessing={openProcessingFor}
              onOpenSettings={toSettings}
            />
          ) : null}
          {route.name === 'settings' ? <SettingsScreen key={scenario} api={apis.settings} theme={theme} onThemeChange={setTheme} /> : null}
        </>
      ) : null}
      {devPanel}
    </AppShell>
  )
}
