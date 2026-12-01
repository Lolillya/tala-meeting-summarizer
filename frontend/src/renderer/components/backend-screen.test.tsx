import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { BackendScreen } from './backend-screen'

afterEach(() => {
  delete window.tala
})

describe('BackendScreen', () => {
  it('says Tala is starting, as a status', () => {
    render(<BackendScreen />)
    expect(screen.getByRole('status')).toHaveTextContent('Tala is starting…')
    expect(screen.getByRole('status')).not.toHaveClass('text-live')
    expect(screen.getByRole('progressbar', { name: 'Starting Tala' })).toBeInTheDocument()
    expect(screen.getByText('This can take up to a minute the first time.')).toBeInTheDocument()
  })

  it('shows the failure with Try again and Quit', async () => {
    const retryBackend = vi.fn().mockResolvedValue(undefined)
    const quit = vi.fn().mockResolvedValue(undefined)
    window.tala = { retryBackend, quit } as unknown as NonNullable<Window['tala']>
    render(<BackendScreen failure="Tala can't start: it can't write to its data folder." />)
    expect(screen.getByRole('alert')).toHaveTextContent("it can't write to its data folder")
    expect(screen.getByRole('alert')).not.toContainElement(screen.getByRole('button', { name: 'Quit' }))
    expect(screen.getByText('Your meetings on this PC are safe.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await userEvent.click(screen.getByRole('button', { name: 'Quit' }))
    expect(retryBackend).toHaveBeenCalledOnce()
    expect(quit).toHaveBeenCalledOnce()
  })
})
