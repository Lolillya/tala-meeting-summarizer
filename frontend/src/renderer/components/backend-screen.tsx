import { Button } from '@/components/ui/button'
import { TalaMark } from '@/components/tala-mark'

// Not in the designs yet: a minimal start-up and start-up failure screen, built from existing components and tokens.
export function BackendScreen({ failure }: { failure?: string }) {
  return (
    <main className="flex h-screen flex-col items-center justify-center gap-4 bg-background px-4 text-center">
      <TalaMark className="w-10" />
      {failure === undefined ? (
        <p role="status" className="text-h1 text-live">
          Tala is starting...
        </p>
      ) : (
        <div className="flex max-w-md flex-col items-center gap-4">
          <h1 className="text-h1">Tala isn't ready</h1>
          <p role="alert" className="text-body text-fg-secondary">
            {failure}
          </p>
          <p className="text-body text-fg-secondary">Your meetings on this PC are safe.</p>
          <div className="flex gap-2">
            <Button onClick={() => void window.tala?.retryBackend()}>Try again</Button>
            <Button variant="outline" onClick={() => void window.tala?.quit()}>
              Quit
            </Button>
          </div>
        </div>
      )}
    </main>
  )
}
