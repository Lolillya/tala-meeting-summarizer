// Everything that exists only for the placeholder suite: the fakes, `?scenario=` and the dev panel's list.
// App loads this file with a dynamic import behind `VITE_TALA_SCENARIOS=1`, so a normal build never contains it.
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
  type Apis,
  type FirstRunStep,
  type MeetingDirectory,
  type MeetingSource,
  type MeetingsScenario
} from '@api'
import type { Route } from '@/lib/routes'

export interface ScenarioKit {
  scenarios: readonly string[]
  /** The `?scenario=` of the page URL. */
  fromUrl(): string | null
  initial(raw: string | null): string
  routeFor(scenario: string): Route
  createApis(scenario: string): Apis & { dispose: () => void }
  /** First run replaces the app on a first launch. A scenario opens it only for a first-run scenario. */
  showFirstRun(scenario: string | null, done: boolean): boolean
  firstRunStep(scenario: string): FirstRunStep
  initialQuery(scenario: string): string | undefined
  /** The scenarios that show the 960 x 600 minimum window. */
  isSmallWindow(scenario: string): boolean
}

const isScenarioOfOtherScreen = (scenario: string): boolean =>
  isMeetingsScenario(scenario) || isProcessingScenario(scenario) || isMeetingScenario(scenario) || isSettingsScenario(scenario) || isFirstRunScenario(scenario)

function createApis(scenario: string): Apis & { dispose: () => void } {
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
  return {
    record,
    meetings,
    processing,
    meeting,
    settings,
    dispose() {
      record.dispose()
      meetings.dispose()
      processing.dispose()
      meeting.dispose()
      settings.dispose()
    }
  }
}

export const kit: ScenarioKit = {
  scenarios: [...SCENARIOS, ...MEETINGS_SCENARIOS, ...PROCESSING_SCENARIOS, ...MEETING_SCENARIOS, ...SETTINGS_SCENARIOS, ...FIRST_RUN_SCENARIOS],
  fromUrl: () => new URLSearchParams(window.location.search).get('scenario'),
  initial: (raw) =>
    isMeetingsScenario(raw) || isProcessingScenario(raw) || isMeetingScenario(raw) || isSettingsScenario(raw) || isFirstRunScenario(raw) ? raw : parseScenario(raw),
  routeFor(scenario) {
    if (isProcessingScenario(scenario)) return { name: 'processing', id: SCENARIO_MEETING_ID, diskFull: scenario === 'processing-transcribing-disk-full' }
    if (isMeetingScenario(scenario)) return { name: 'meeting', id: SCENARIO_MEETING_ID, tab: SCENARIO_TAB[scenario], overlay: SCENARIO_OVERLAY[scenario] }
    if (isSettingsScenario(scenario)) return { name: 'settings' }
    return { name: isMeetingsScenario(scenario) ? 'meetings' : 'record' }
  },
  createApis,
  showFirstRun: (scenario, done) => (scenario === null ? !done : isFirstRunScenario(scenario)),
  firstRunStep: (scenario) => (isFirstRunScenario(scenario) ? FIRST_RUN_STEP[scenario] : 'welcome'),
  initialQuery: (scenario) => (isMeetingsScenario(scenario) ? INITIAL_QUERY[scenario as MeetingsScenario] : undefined),
  isSmallWindow: (scenario) => scenario === 'recording-960x600' || scenario === 'meetings-960x600' || scenario === 'meeting-summary-960x600'
}
