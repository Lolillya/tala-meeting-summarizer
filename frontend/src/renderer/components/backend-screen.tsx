import { HardDrive, RotateCw } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Progress } from '@/components/ui/progress'
import { TalaMark } from '@/components/tala-mark'

// Both states start at the same offset (216 px, the design's spacer), so the mark doesn't jump between them.
export function BackendScreen({ failure }: { failure?: string }) {
  return (
    <main className="flex h-screen flex-col items-center gap-4 overflow-y-auto bg-background px-4 pt-54 text-center">
      <TalaMark className="mb-3.5 w-10" />
      {failure === undefined ? (
        <>
          <p role="status" className="text-h1 text-fg-primary">
            Tala is starting…
          </p>
          <p className="text-body text-fg-secondary">This can take up to a minute the first time.</p>
          <Progress value={null} aria-label="Starting Tala" className="w-60" />
        </>
      ) : (
        <div className="flex max-w-105 flex-col items-center gap-4">
          <h1 className="text-h1">Tala isn't ready</h1>
          <p role="alert" className="text-body-lg text-fg-secondary">
            {failure}
          </p>
          <p className="flex items-center gap-2 rounded-md bg-secondary px-3 py-2 text-body-sm text-fg-secondary">
            <HardDrive className="size-4 flex-none" aria-hidden="true" />
            Your meetings on this PC are safe.
          </p>
          <div className="mt-2 flex gap-2">
            <Button size="lg" onClick={() => void window.tala?.retryBackend()}>
              <RotateCw aria-hidden="true" />
              Try again
            </Button>
            <Button size="lg" variant="outline" onClick={() => void window.tala?.quit()}>
              Quit
            </Button>
          </div>
        </div>
      )}
    </main>
  )
}
