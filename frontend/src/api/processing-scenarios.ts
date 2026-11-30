/** Dev-only: the states of the Processing screens the fake API can start in. The "-live" ones run to the end. */
export const PROCESSING_SCENARIOS = [
  'processing-transcribing',
  'processing-transcribing-live',
  'processing-transcribing-disk-full',
  'processing-writing-summary',
  'processing-writing-summary-live',
  'processing-failed',
  'processing-failed-silent',
  'processing-failed-no-speech',
  'processing-failed-recording-interrupted',
  'processing-failed-recording-lost',
  'processing-failed-transcription-interrupted',
  'processing-failed-disk-full',
  'processing-offline'
] as const

export type ProcessingScenario = (typeof PROCESSING_SCENARIOS)[number]

export function isProcessingScenario(value: string | null | undefined): value is ProcessingScenario {
  return PROCESSING_SCENARIOS.some((s) => s === value)
}
