import type { MeetingApi } from './meeting-api'
import type { MeetingsApi } from './meetings-api'
import type { ProcessingApi } from './processing-api'
import type { SettingsApi } from './settings-api'
import type { TalaApi } from './tala-api'

/** The five interfaces the screens use. The HTTP client and the scenario fakes both provide them. */
export interface Apis {
  record: TalaApi
  meetings: MeetingsApi
  processing: ProcessingApi
  meeting: MeetingApi
  settings: SettingsApi
}
