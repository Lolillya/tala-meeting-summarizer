import { useCallback, useEffect, useRef, useState } from 'react'
import type { Apis } from '@api'
import { createHttpApis, type Connection } from '@api/http'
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
import { isFirstRunDone, markFirstRunDone } from '@/lib/first-run'
import { routeForRow, type Route } from '@/lib/routes'
import { applyTheme, isThemePreference, readStoredTheme, type ThemePreference } from '@/lib/theme'
import type { ScenarioKit } from './scenario-kit'

/** The clients for one backend, or the preset fakes. Both are made in an effect and closed with it. */
function useApis(kit: ScenarioKit | null, conn: Connection | null, preset: string): Apis | null {
  const [apis, setApis] = useState<Apis | null>(null)
  const baseUrl = conn?.baseUrl
  const token = conn?.token
  useEffect(() => {
    const next = kit ? kit.createApis(preset) : baseUrl !== undefined && token !== undefined ? createHttpApis({ baseUrl, token }) : null
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the clients own timers and a stream, so they are created and closed with the effect
    setApis(next)
    return () => {
      next?.dispose()
      setApis(null)
    }
  }, [kit, preset, baseUrl, token])
  return apis
}

/** The app once the backend answers (`conn`), or on the placeholder fakes (`kit`, only in a build with VITE_TALA_SCENARIOS=1). */
function Workspace({ kit, conn, theme, setTheme }: { kit: ScenarioKit | null; conn: Connection | null; theme: ThemePreference; setTheme: (theme: ThemePreference) => void }) {
  const fromUrl = kit?.fromUrl() ?? null
  const [preset, setPreset] = useState(() => (kit ? kit.initial(fromUrl) : ''))
  const [route, setRoute] = useState<Route>(() => (kit ? kit.routeFor(preset) : { name: 'record' }))
  // First run replaces the app on a first launch, and never shows again once it is finished.
  const [firstRun, setFirstRun] = useState(() => (kit ? kit.showFirstRun(fromUrl, isFirstRunDone()) : !isFirstRunDone()))
  const apis = useApis(kit, conn, preset)

  useEffect(() => {
    if (kit?.isSmallWindow(preset)) void window.tala?.devResize(960, 600)
  }, [kit, preset])

  const changePreset = (next: string): void => {
    if (!kit) return
    setPreset(next)
    setRoute(kit.routeFor(next))
    setFirstRun(kit.showFirstRun(next, false))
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
  // A finished transcript or summary: main shows a notification, but only when Tala's window isn't focused.
  useEffect(() => {
    const tala = window.tala
    if (kit || !apis || !tala) return
    return apis.meeting.subscribe((event) => {
      if (event.type !== 'job.done' || !event.data.meeting_id) return
      if (event.data.kind === 'summary' || event.data.kind === 'transcribe') void tala.notify(event.data.kind === 'summary' ? 'summary' : 'transcript', event.data.meeting_id).catch(() => undefined)
    })
  }, [kit, apis])
  // Clicking that notification opens the meeting.
  useEffect(() => window.tala?.onOpenMeeting(openMeeting), [openMeeting])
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
  const devPanel = import.meta.env.DEV && kit ? <DevPanel scenario={preset} scenarios={kit.scenarios} theme={theme} onScenario={changePreset} onTheme={setTheme} /> : null

  if (firstRun) {
    return (
      <>
        {apis ? <FirstRun key={preset} api={apis.settings} initialStep={kit?.firstRunStep(preset) ?? 'welcome'} onFinish={finishFirstRun} /> : null}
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
            <RecordScreen key={preset} api={apis.record} active={route.name === 'record'} onOpenSettings={toSettings} onStopped={openProcessing} />
          </div>
          {route.name === 'meetings' ? (
            <MeetingsScreen
              key={preset}
              api={apis.meetings}
              onNewRecording={toRecord}
              onOpenMeeting={(item) => {
                const next = routeForRow(item, diskFullIds.current)
                if (next) setRoute(next)
              }}
              initialQuery={kit?.initialQuery(preset)}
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
          {route.name === 'settings' ? <SettingsScreen key={preset} api={apis.settings} theme={theme} onThemeChange={setTheme} /> : null}
        </>
      ) : null}
      {devPanel}
    </AppShell>
  )
}

/** Set at build time. A normal build has no fakes and no `?scenario=`, and the packaged app ignores both. */
const FAKES_ON = import.meta.env.VITE_TALA_SCENARIOS === '1'

/** `off` (TALA_NO_BACKEND, or a plain browser) runs on the scenario fakes, but only in the e2e build. */
function useKit(wanted: boolean): ScenarioKit | null {
  const [kit, setKit] = useState<ScenarioKit | null>(null)
  useEffect(() => {
    if (!wanted) return
    if (import.meta.env.VITE_TALA_SCENARIOS === '1') void import('./scenario-kit').then((m) => setKit(m.kit))
  }, [wanted])
  return kit
}

export function App() {
  const params = new URLSearchParams(window.location.search)
  const [theme, setTheme] = useState<ThemePreference>(() => {
    const fromUrl = params.get('theme')
    return isThemePreference(fromUrl) ? fromUrl : readStoredTheme()
  })
  const backend = useBackend()
  const kit = useKit(FAKES_ON && backend.state === 'off')
  useEffect(() => applyTheme(theme), [theme])

  // The window shows at once. The real screens wait for the backend.
  if (backend.state === 'starting') return <BackendScreen />
  if (backend.state === 'failed') return <BackendScreen failure={backend.message} />
  if (backend.state === 'off') return kit ? <Workspace kit={kit} conn={null} theme={theme} setTheme={setTheme} /> : FAKES_ON ? null : <BackendScreen failure="Tala's backend is switched off in this run." />
  return <Workspace kit={null} conn={{ baseUrl: backend.baseUrl, token: backend.token }} theme={theme} setTheme={setTheme} />
}
