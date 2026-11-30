/**
 * Types for Settings and First run, copied from docs/api-contract.md v1.1 (§3 `Settings`, §4 Settings, Whisper
 * models, health/status and audio devices, §5 `job.*` events for `model_download`).
 * The API key is never here: the backend only says whether `ANTHROPIC_API_KEY` is set (`api_key_set`).
 */
import type { Job } from './processing-types'
import type { ErrorBody } from './types'

/** Section 3 `Settings`. `api_key_set` is read-only. */
export interface Settings {
  /** 1 to 60 characters after trimming. */
  your_name: string
  whisper_model: string
  /** `null` detects the language. */
  language: string | null
  claude_model: string
  /** An absolute path to a folder that exists. */
  output_folder: string
  api_key_set: boolean
}

/** Section 4, PATCH /settings: any subset of `Settings` except `api_key_set`. */
export type SettingsPatch = Partial<Omit<Settings, 'api_key_set'>>

/** Section 4, GET /settings/options. */
export interface WhisperModelOption {
  name: string
  size_mb: number
  recommended: boolean
  ready: boolean
}
export interface ClaudeModelOption {
  id: string
  label: string
}
export interface LanguageOption {
  code: string | null
  label: string
}
export interface SettingsOptions {
  whisper_models: WhisperModelOption[]
  claude_models: ClaudeModelOption[]
  languages: LanguageOption[]
}

/** Section 4, POST /models/whisper/{name}/download: `job_id` is `null` when the model is already ready. */
export interface ModelDownload {
  job_id: string | null
}

/** Section 5: the events a model download sends (`job.*` with `kind: "model_download"`). */
export type ModelDownloadEvent =
  | { type: 'job.progress'; data: Job }
  | { type: 'job.done'; data: { job_id: string; kind: 'model_download'; meeting_id: null; status: null } }
  | { type: 'job.failed'; data: { job_id: string; kind: 'model_download'; meeting_id: null; error: ErrorBody } }
