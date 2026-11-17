import { WorkerCliOptions, type CliField } from './base'

export interface CopilotAgentOptionsOptions {
  session_id?: string | null
  resume?: boolean
  model?: string | null
  permission_mode?: string
  effort?: string | null
  skill_names?: string[]
  workdir?: string
  env_vars?: Record<string, string>
  add_dirs?: string[]
  json_stream?: boolean
  no_ask_user?: boolean
  no_auto_update?: boolean
  no_custom_instructions?: boolean
  allow_all?: boolean
}

export class CopilotAgentOptions extends WorkerCliOptions {
  static readonly WORKER_TYPE = 'copilot'
  static readonly FIELDS: readonly CliField[] = [
    ['session_id', undefined],
    ['resume', false],
    ['model', undefined],
    ['permission_mode', 'bypassPermissions'],
    ['effort', undefined],
    ['skill_names', [], 'skillNames'],
    ['add_dirs', [], 'addDirs'],
    ['json_stream', true],
    ['no_ask_user', true],
    ['no_auto_update', true],
    ['no_custom_instructions', true],
    ['allow_all', true],
  ]

  declare session_id?: string | null
  declare resume: boolean
  declare model?: string | null
  declare permission_mode: string
  declare effort?: string | null
  declare skillNames: string[]
  declare addDirs: string[]
  declare json_stream: boolean
  declare no_ask_user: boolean
  declare no_auto_update: boolean
  declare no_custom_instructions: boolean
  declare allow_all: boolean

  constructor(opts: CopilotAgentOptionsOptions = {}) {
    super(opts)
  }
}
