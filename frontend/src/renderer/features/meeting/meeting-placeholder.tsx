import { ArrowLeft } from 'lucide-react'
import { Button } from '@/components/ui/button'

/**
 * Stands in for the Meeting screen (transcript, summary, audio), which is built next. Processing hands over
 * to it when the transcript or the summary is ready. It never starts a summary: Generate summary will live
 * on the real screen, as the user's own press.
 */
export function MeetingPlaceholder({ onBack }: { onBack: () => void }) {
  return (
    <div className="h-full overflow-y-auto px-10 py-10">
      <h1 className="text-h1">Meeting</h1>
      <p className="mt-2 max-w-prose text-body text-fg-secondary">The meeting screen is coming next. Everything from this meeting is saved on this PC.</p>
      <Button variant="outline" className="mt-5" onClick={onBack}>
        <ArrowLeft aria-hidden="true" />
        Back to meetings
      </Button>
    </div>
  )
}
