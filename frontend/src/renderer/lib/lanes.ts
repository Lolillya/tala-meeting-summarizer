import type { Track } from '@api'

export interface LaneSegment {
  start_s: number
  end_s: number
}
export type Lanes = Record<Track, LaneSegment[]>
export interface Levels {
  me: number | null
  others: number | null
}

export const EMPTY_LANES: Lanes = { me: [], others: [] }
/** A track counts as talking above this peak level (0 to 1). */
export const TALKING_LEVEL = 0.1
/** Two bursts closer than this are drawn as one block. */
const JOIN_GAP_S = 1
const LEVEL_STEP_S = 0.1

/** Adds one `audio.levels` sample, taken `seconds` after the recording started, to the lanes. */
export function appendLevels(lanes: Lanes, seconds: number, levels: Levels): Lanes {
  const next: Lanes = { me: lanes.me, others: lanes.others }
  for (const track of ['me', 'others'] as const) {
    const level = levels[track]
    if (level === null || level < TALKING_LEVEL) continue
    const segments = lanes[track]
    const last = segments.at(-1)
    next[track] =
      last && seconds - last.end_s <= JOIN_GAP_S
        ? [...segments.slice(0, -1), { start_s: last.start_s, end_s: seconds + LEVEL_STEP_S }]
        : [...segments, { start_s: seconds, end_s: seconds + LEVEL_STEP_S }]
  }
  return next
}

const TICK_STEPS_S = [300, 600, 900, 1800, 3600]

/** The timeline covers at least 10 minutes and grows in 5-minute steps, so its axis ends on an even step. */
export function laneSpan(elapsedS: number): number {
  return Math.max(600, Math.ceil(elapsedS / 300) * 300)
}

/** Tick positions (seconds), at most six per axis. */
export function laneTicks(spanS: number): number[] {
  const step = TICK_STEPS_S.find((s) => spanS / s <= 6) ?? 7200
  return Array.from({ length: Math.ceil(spanS / step) }, (_, i) => i * step)
}

/** Two lines of the same speaker closer than this are drawn as one block on the finished meeting's timeline. */
const TRANSCRIPT_JOIN_GAP_S = 20

/** The lanes of a finished meeting, drawn from its transcript (the contract has no other timing data). */
export function lanesFromTranscript(segments: readonly { speaker: Track; start_s: number; end_s: number }[]): Lanes {
  const lanes: Lanes = { me: [], others: [] }
  for (const s of [...segments].sort((a, b) => a.start_s - b.start_s)) {
    const track = lanes[s.speaker]
    const last = track.at(-1)
    if (last && s.start_s - last.end_s <= TRANSCRIPT_JOIN_GAP_S) last.end_s = Math.max(last.end_s, s.end_s)
    else track.push({ start_s: s.start_s, end_s: s.end_s })
  }
  return lanes
}
