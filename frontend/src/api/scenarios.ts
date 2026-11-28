/** Dev-only: the states of the Record screen the fake API can start in. */
export const SCENARIOS = [
  'ready',
  'recording',
  'stopping',
  'mic-silent',
  'no-computer-audio',
  'no-microphone',
  'disk-full',
  'mic-blocked',
  'recording-960x600',
  'offline'
] as const

export type Scenario = (typeof SCENARIOS)[number]

export function parseScenario(value: string | null | undefined): Scenario {
  return SCENARIOS.find((s) => s === value) ?? 'ready'
}
