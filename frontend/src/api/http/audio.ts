import type { AudioPlayback, PlaybackState } from '../meeting-types'
import type { Track } from '../types'

const TRACKS: readonly Track[] = ['me', 'others']
/** The two tracks may drift apart a little; past this the follower is moved to the leader. */
const DRIFT_S = 0.3

/**
 * The Audio tab's player over two `<audio>` elements, one per track, kept in step. The first track that loads
 * is the clock. `release()` lets go of the files so Windows can delete them; the next `play()` takes them up again.
 */
export function createPlayback(urlFor: (track: Track) => string, durationS: number, makeAudio: () => HTMLAudioElement = () => new Audio()): AudioPlayback {
  const els = TRACKS.map((track) => {
    const el = makeAudio()
    el.preload = 'metadata'
    el.src = urlFor(track)
    return { track, el, failed: false }
  })
  const listeners = new Set<(state: PlaybackState) => void>()
  let released = false
  let resumeAt = 0
  let rate = 1
  let ended = false

  const leader = (): HTMLAudioElement | null => els.find((e) => !e.failed)?.el ?? null
  const state = (): PlaybackState => {
    const lead = leader()
    const position = released || !lead ? resumeAt : ended ? durationS : lead.currentTime
    return { position_s: Math.min(Math.max(position, 0), durationS), playing: !released && !ended && !!lead && !lead.paused, rate }
  }
  const emit = (): void => {
    const s = state()
    for (const l of [...listeners]) l(s)
  }
  const forEach = (fn: (el: HTMLAudioElement) => void): void => els.filter((e) => !e.failed).forEach((e) => fn(e.el))

  const cleanups: (() => void)[] = []
  for (const item of els) {
    const on = (type: string, fn: () => void): void => {
      item.el.addEventListener(type, fn)
      cleanups.push(() => item.el.removeEventListener(type, fn))
    }
    // A track that wasn't recorded answers NOT_FOUND: the other one still plays.
    on('error', () => {
      if (released) return
      item.failed = true
      emit()
    })
    for (const type of ['play', 'pause', 'ratechange', 'seeked', 'timeupdate']) {
      on(type, () => {
        if (item.el !== leader()) return
        if (type === 'timeupdate') {
          forEach((other) => {
            if (other !== item.el && Math.abs(other.currentTime - item.el.currentTime) > DRIFT_S) other.currentTime = item.el.currentTime
          })
        }
        emit()
      })
    }
    on('ended', () => {
      if (item.el !== leader()) return
      ended = true
      forEach((el) => el.pause())
      emit()
    })
  }

  const take = (): void => {
    if (!released) return
    released = false
    for (const item of els) {
      item.failed = false
      item.el.src = urlFor(item.track)
      item.el.currentTime = resumeAt
      item.el.playbackRate = rate
    }
  }

  return {
    duration_s: durationS,
    getState: state,
    play() {
      take()
      if (ended) {
        ended = false
        forEach((el) => {
          el.currentTime = 0
        })
      }
      forEach((el) => void el.play().catch(() => undefined))
    },
    pause() {
      forEach((el) => el.pause())
    },
    seek(seconds) {
      const to = Math.min(Math.max(seconds, 0), durationS)
      ended = false
      if (released) resumeAt = to
      else
        forEach((el) => {
          el.currentTime = to
        })
      emit()
    },
    setRate(next) {
      rate = next
      forEach((el) => {
        el.playbackRate = next
      })
      emit()
    },
    subscribe(listener) {
      listeners.add(listener)
      return () => void listeners.delete(listener)
    },
    release() {
      if (released) return
      resumeAt = state().position_s
      released = true
      for (const { el } of els) {
        el.pause()
        el.removeAttribute('src')
        el.load()
      }
      emit()
    },
    dispose() {
      if (!released) this.release()
      cleanups.forEach((c) => c())
      listeners.clear()
    }
  }
}
