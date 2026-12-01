import { createPlayback } from './audio'

class FakeAudio extends EventTarget {
  src = ''
  preload = ''
  currentTime = 0
  playbackRate = 1
  paused = true
  loads = 0
  play = vi.fn(async () => {
    this.paused = false
    this.dispatchEvent(new Event('play'))
  })
  pause = vi.fn(() => {
    this.paused = true
    this.dispatchEvent(new Event('pause'))
  })
  load = vi.fn(() => void this.loads++)
  removeAttribute(name: string): void {
    if (name === 'src') this.src = ''
  }
}

function setup(duration = 100) {
  const made: FakeAudio[] = []
  const player = createPlayback((t) => `http://x/audio/${t}?token=t`, duration, () => {
    const a = new FakeAudio()
    made.push(a)
    return a as unknown as HTMLAudioElement
  })
  return { player, me: made[0], others: made[1] }
}

describe('Audio playback', () => {
  it('points each track at its own URL and plays both together', () => {
    const { player, me, others } = setup()
    expect([me.src, others.src]).toEqual(['http://x/audio/me?token=t', 'http://x/audio/others?token=t'])
    player.play()
    expect(me.play).toHaveBeenCalled()
    expect(others.play).toHaveBeenCalled()
    expect(player.getState().playing).toBe(true)
  })

  it('seeks and changes speed on both, and clamps to the length', () => {
    const { player, me, others } = setup(100)
    player.seek(250)
    expect([me.currentTime, others.currentTime]).toEqual([100, 100])
    player.setRate(1.5)
    expect([me.playbackRate, others.playbackRate]).toEqual([1.5, 1.5])
  })

  it('pulls the other track back when it drifts', () => {
    const { me, others } = setup()
    setup()
    me.currentTime = 10
    others.currentTime = 11
    me.dispatchEvent(new Event('timeupdate'))
    expect(others.currentTime).toBe(10)
  })

  it('release() empties both src values, and play() takes them up again at the same position', () => {
    const { player, me, others } = setup()
    player.seek(42)
    player.play()
    player.release()
    expect([me.src, others.src]).toEqual(['', ''])
    expect(me.loads).toBe(1)
    expect(player.getState()).toMatchObject({ position_s: 42, playing: false })
    player.play()
    expect(me.src).toBe('http://x/audio/me?token=t')
    expect(me.currentTime).toBe(42)
  })

  it('keeps playing from the other track when one was not recorded', () => {
    const { player, me, others } = setup()
    me.dispatchEvent(new Event('error'))
    others.currentTime = 7
    expect(player.getState().position_s).toBe(7)
  })

  it('dispose() lets go of the files and stops listening', () => {
    const { player, me } = setup()
    const listener = vi.fn()
    player.subscribe(listener)
    player.dispose()
    listener.mockClear()
    me.dispatchEvent(new Event('timeupdate'))
    expect(me.src).toBe('')
    expect(listener).not.toHaveBeenCalled()
  })
})
