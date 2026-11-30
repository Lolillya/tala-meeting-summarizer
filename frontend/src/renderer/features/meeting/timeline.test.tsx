import { fireEvent, render, screen } from '@testing-library/react'
import { Timeline } from './timeline'

const lanes = { me: [{ start_s: 0, end_s: 60 }], others: [{ start_s: 100, end_s: 160 }] }

describe('Timeline', () => {
  it('is a picture without a position, and a slider with one', () => {
    const { rerender } = render(<Timeline lanes={lanes} spanS={600} label="Who talked" />)
    expect(screen.getByRole('img', { name: 'Who talked' })).toBeInTheDocument()
    rerender(<Timeline lanes={lanes} spanS={600} position={842 / 2} onSeek={() => undefined} label="Position" />)
    expect(screen.getByRole('slider', { name: 'Position' })).toHaveAttribute('aria-valuetext', '07:01 of 10:00')
  })

  it('moves with the arrow keys, Page keys, Home and End, and stays inside the meeting', () => {
    const onSeek = vi.fn()
    render(<Timeline lanes={lanes} spanS={600} position={10} onSeek={onSeek} label="Position" />)
    const slider = screen.getByRole('slider')
    fireEvent.keyDown(slider, { key: 'ArrowRight' })
    fireEvent.keyDown(slider, { key: 'ArrowLeft' })
    fireEvent.keyDown(slider, { key: 'PageUp' })
    fireEvent.keyDown(slider, { key: 'Home' })
    fireEvent.keyDown(slider, { key: 'End' })
    expect(onSeek.mock.calls.map((c) => c[0])).toEqual([15, 5, 40, 0, 600])
  })
})
