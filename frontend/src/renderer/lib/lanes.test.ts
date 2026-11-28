import { appendLevels, EMPTY_LANES, laneSpan, laneTicks } from './lanes'

describe('appendLevels', () => {
  it('starts a block when a track talks and ignores quiet samples', () => {
    const lanes = appendLevels(EMPTY_LANES, 3, { me: 0.5, others: 0.02 })
    expect(lanes.me).toEqual([{ start_s: 3, end_s: 3.1 }])
    expect(lanes.others).toEqual([])
  })

  it('joins samples that are less than a second apart and splits after a longer gap', () => {
    let lanes = appendLevels(EMPTY_LANES, 3, { me: 0.5, others: null })
    lanes = appendLevels(lanes, 3.1, { me: 0.5, others: null })
    expect(lanes.me).toEqual([{ start_s: 3, end_s: 3.2 }])
    lanes = appendLevels(lanes, 8, { me: 0.5, others: null })
    expect(lanes.me).toHaveLength(2)
  })

  it('leaves a track that is not open empty', () => {
    expect(appendLevels(EMPTY_LANES, 1, { me: null, others: null })).toEqual(EMPTY_LANES)
  })
})

describe('timeline axis', () => {
  it('covers at least 10 minutes and ends on a 5-minute step', () => {
    expect(laneSpan(30)).toBe(600)
    expect(laneSpan(872)).toBe(900)
  })

  it('picks at most six ticks', () => {
    expect(laneTicks(900)).toEqual([0, 300, 600])
    expect(laneTicks(7200).length).toBeLessThanOrEqual(6)
  })
})
