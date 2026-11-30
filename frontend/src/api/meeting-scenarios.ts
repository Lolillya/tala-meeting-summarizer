/** Dev-only: the states of the Meeting screen the fake API can start in, one per frame in docs/designs. */
export const MEETING_SCENARIOS = [
  'meeting-transcript-ready',
  'meeting-summary',
  'meeting-summary-960x600',
  'meeting-transcript',
  'meeting-audio',
  'meeting-summary-failed',
  'meeting-regenerate-failed',
  'meeting-export-menu',
  'meeting-more-menu',
  'meeting-edit-details',
  'meeting-delete-dialog',
  // Not frames: the states around them.
  'meeting-needs-api-key',
  'meeting-edit-fails',
  'meeting-offline'
] as const

export type MeetingScenario = (typeof MEETING_SCENARIOS)[number]

export function isMeetingScenario(value: string | null | undefined): value is MeetingScenario {
  return MEETING_SCENARIOS.some((s) => s === value)
}

export type MeetingTab = 'summary' | 'transcript' | 'audio'

/** The tab a scenario opens on. */
export const SCENARIO_TAB: Partial<Record<MeetingScenario, MeetingTab>> = {
  'meeting-transcript': 'transcript',
  'meeting-audio': 'audio'
}

/** The menu or dialog a scenario opens with. */
export type MeetingOverlay = 'export' | 'more' | 'edit' | 'delete'
export const SCENARIO_OVERLAY: Partial<Record<MeetingScenario, MeetingOverlay>> = {
  'meeting-export-menu': 'export',
  'meeting-more-menu': 'more',
  'meeting-edit-details': 'edit',
  'meeting-delete-dialog': 'delete'
}
