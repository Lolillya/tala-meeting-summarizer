import type { MeetingListItem, MeetingOverlay, MeetingTab } from '@api'
import type { View } from '@/components/app-shell'

/** Where the app is. Processing and the Meeting screen belong to Meetings in the sidebar. */
export type Route = { name: View } | { name: 'processing'; id: string; diskFull: boolean } | { name: 'meeting'; id: string; tab?: MeetingTab; overlay?: MeetingOverlay }

/** A list row opens Processing while Tala works or after a failure, and the meeting otherwise. `diskFullIds` are meetings whose recording stopped because the disk was full, so Processing can say so. A row still recording or saving audio has no screen: `null`. */
export function routeForRow(item: MeetingListItem, diskFullIds: ReadonlySet<string> = new Set()): Route | null {
  switch (item.status) {
    case 'transcribing':
    case 'writing_summary':
    case 'transcription_failed':
      return { name: 'processing', id: item.id, diskFull: diskFullIds.has(item.id) }
    case 'recording':
    case 'stopping':
      return null
    default:
      return { name: 'meeting', id: item.id }
  }
}
