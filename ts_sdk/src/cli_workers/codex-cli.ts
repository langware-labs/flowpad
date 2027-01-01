import { WorkerCliOptions, type CliField } from './base'

export interface CodexAgentOptionsOptions {
  session_id?: string | null
  resume?: boolean
  model?: string | null
  effort?: string | null
  permission_mode?: string
  skill_names?: string[]
  workdir?: string
  env_vars?: Record<string, string>
  add_dirs?: string[]
  json_stream?: boolean
  ephemeral?: boolean
}

export class CodexAgentOptions extends WorkerCliOptions {
  static readonly WORKER_TYPE = 'codex'
  static readonly FIELDS: readonly CliField[] = [
    ['session_id', undefined],
    ['resume', false],
    ['model', undefined],
    ['effort', undefined],
    ['permission_mode', 'bypassPermissions'],
    ['skill_names', [], 'skillNames'],
    ['add_dirs', [], 'addDirs'],
    ['json_stream', true],
    ['ephemeral', true],
  ]

  declare session_id?: string | null
  declare resume: boolean
  declare model?: string | null
  declare effort?: string | null
  declare permission_mode: string
  declare skillNames: string[]
  declare addDirs: string[]
  declare json_stream: boolean
  declare ephemeral: boolean

  constructor(opts: CodexAgentOptionsOptions = {}) {
    super(opts)
  }
}
