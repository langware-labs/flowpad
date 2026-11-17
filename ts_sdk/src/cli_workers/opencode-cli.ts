import { WorkerCliOptions, type CliField } from './base'

export interface OpenCodeAgentOptionsOptions {
  session_id?: string | null
  resume?: boolean
  fork_session_id?: string | null
  model?: string | null
  permission_mode?: string
  agent?: string | null
  variant?: string | null
  skill_names?: string[]
  workdir?: string
  env_vars?: Record<string, string>
  add_dirs?: string[]
  json_stream?: boolean
}

/**
 * Mirror of the Python `OpenCodeAgentOptions`.
 *
 * Two shapes that differ from every other vendor here:
 * - there is NO `--add-dir`; extra roots and instruction assets reach the
 *   worker through a generated config file pointed at by `OPENCODE_CONFIG`;
 * - `--session` only CONTINUES an existing session (opencode exits 1 with
 *   "Session not found" otherwise), so a session id is only ever emitted on a
 *   resume — never to create one.
 */
export class OpenCodeAgentOptions extends WorkerCliOptions {
  static readonly WORKER_TYPE = 'opencode'
  static readonly FIELDS: readonly CliField[] = [
    ['session_id', undefined],
    ['resume', false],
    ['fork_session_id', undefined],
    ['model', undefined],
    ['permission_mode', 'bypassPermissions'],
    ['agent', undefined],
    ['variant', undefined],
    ['skill_names', [], 'skillNames'],
    ['add_dirs', [], 'addDirs'],
    ['json_stream', true],
  ]

  declare session_id?: string | null
  declare resume: boolean
  declare fork_session_id?: string | null
  declare model?: string | null
  declare permission_mode: string
  declare agent?: string | null
  declare variant?: string | null
  declare skillNames: string[]
  declare addDirs: string[]
  declare json_stream: boolean

  constructor(opts: OpenCodeAgentOptionsOptions = {}) {
    super(opts)
  }
}
