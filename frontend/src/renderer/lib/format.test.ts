import { formatGb, formatPosition, formatTimer } from './format'

describe('format', () => {
  it('shows the live timer as h:mm:ss with two digits per part', () => {
    expect(formatTimer(872)).toBe('00:14:32')
    expect(formatTimer(3725)).toBe('01:02:05')
    expect(formatTimer(-4)).toBe('00:00:00')
  })

  it('shows positions as mm:ss, and h:mm:ss from one hour', () => {
    expect(formatPosition(300)).toBe('05:00')
    expect(formatPosition(3725)).toBe('1:02:05')
  })

  it('shows free space in GB with one decimal', () => {
    expect(formatGb(1.2 * 1024 ** 3)).toBe('1.2')
  })
})
