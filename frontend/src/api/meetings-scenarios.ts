/** Dev-only: the states of the Meetings screen the fake API can start in. */
export const MEETINGS_SCENARIOS = [
  'meetings',
  'meetings-many',
  'meetings-empty',
  'meetings-search',
  'meetings-no-results',
  'meetings-960x600',
  'meetings-offline'
] as const

export type MeetingsScenario = (typeof MEETINGS_SCENARIOS)[number]

export function isMeetingsScenario(value: string | null | undefined): value is MeetingsScenario {
  return MEETINGS_SCENARIOS.some((s) => s === value)
}

/** Scenarios that open with something typed in the search box. */
export const INITIAL_QUERY: Partial<Record<MeetingsScenario, string>> = {
  'meetings-search': 'sync',
  'meetings-no-results': 'zebra'
}
