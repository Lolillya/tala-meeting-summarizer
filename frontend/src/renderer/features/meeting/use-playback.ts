import { useEffect, useRef, useState } from 'react'
import type { AudioPlayback, MeetingApi, PlaybackState } from '@api'

const STOPPED: PlaybackState = { position_s: 0, playing: false, rate: 1 }

/** The Audio tab's player for one meeting. It lives with the screen, so the position carries over between tabs. */
export function usePlayback(api: MeetingApi, meetingId: string, durationS: number) {
  const [state, setState] = useState<PlaybackState>(STOPPED)
  const playback = useRef<AudioPlayback | null>(null)

  useEffect(() => {
    const opened = api.openPlayback(meetingId, durationS)
    playback.current = opened
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the player is outside React, so its first state is read when it opens
    setState(opened.getState())
    const stop = opened.subscribe(setState)
    return () => {
      stop()
      opened.dispose()
      playback.current = null
    }
  }, [api, meetingId, durationS])

  return {
    state,
    duration_s: durationS,
    toggle: () => {
      const p = playback.current
      if (!p) return
      if (p.getState().playing) p.pause()
      else p.play()
    },
    seek: (seconds: number) => playback.current?.seek(seconds),
    setRate: (rate: number) => playback.current?.setRate(rate),
    /** Delete lets go of the audio first: Windows can't remove a file that is open, even a paused one. */
    release: () => playback.current?.release()
  }
}
