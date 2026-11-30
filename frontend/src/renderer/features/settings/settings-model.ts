import { ApiError, type SettingsOptions, type SettingsPatch, type WhisperModelOption } from '@api'

export type SettingsField = keyof SettingsPatch
export type FieldErrors = Partial<Record<SettingsField, string>>

export const NAME_MAX = 60
export const NAME_ERROR = `Enter a name between 1 and ${NAME_MAX} characters.`
export const FOLDER_ERROR = "Tala needs a full folder path, like C:\\Users\\you\\Documents."
const OFFLINE_ERROR = "Tala isn't responding, so your change wasn't saved. Close Tala and open it again."

/**
 * The same checks the backend makes, so an obvious mistake never needs a round trip. The backend still has the last word.
 * The folder check is a convenience, not a security boundary: the backend must refuse UNC paths (\\host\share) and
 * device paths (\\?\ and \\.\). Phase 5's folder picker IPC returns only what `dialog.showOpenDialog` gives in main.
 */
export function validatePatch(patch: SettingsPatch): FieldErrors {
  const errors: FieldErrors = {}
  if (patch.your_name !== undefined) {
    const length = patch.your_name.trim().length
    if (length < 1 || length > NAME_MAX) errors.your_name = NAME_ERROR
  }
  if (patch.output_folder !== undefined && !/^[A-Za-z]:[\\/]/.test(patch.output_folder.trim())) errors.output_folder = FOLDER_ERROR
  return errors
}

/** What a failed save says: reasons per field when the backend gives them, otherwise one message that belongs to no field. */
export function saveFailure(error: unknown): { fields: FieldErrors; message: string | null } {
  if (!(error instanceof ApiError)) return { fields: {}, message: OFFLINE_ERROR }
  const fields = error.details['fields']
  if (error.code === 'VALIDATION_ERROR' && fields && typeof fields === 'object') {
    const reasons = Object.entries(fields).filter((entry): entry is [string, string] => typeof entry[1] === 'string')
    if (reasons.length > 0) return { fields: Object.fromEntries(reasons), message: null }
  }
  return { fields: {}, message: error.message }
}

/** The same, for one field that was saved on its own: a message with no field goes under that field. */
export function saveErrors(error: unknown, field: SettingsField): FieldErrors {
  const { fields, message } = saveFailure(error)
  return message === null ? fields : { [field]: message }
}

export function formatMb(sizeMb: number): string {
  return sizeMb >= 1000 ? `${(sizeMb / 1000).toFixed(1)} GB` : `${sizeMb} MB`
}

export const whisperLabel = (model: WhisperModelOption): string => (model.recommended ? `${model.name} (recommended)` : model.name)

/** Radix selects can't hold an empty value, and "detect automatically" is `null` on the wire. */
export const AUTO_LANGUAGE = 'auto'
export const languageValue = (code: string | null): string => code ?? AUTO_LANGUAGE
export const languageCode = (value: string): string | null => (value === AUTO_LANGUAGE ? null : value)

export const claudeLabel = (options: SettingsOptions, id: string): string => options.claude_models.find((m) => m.id === id)?.label ?? id
