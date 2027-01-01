/**
 * ClaudeAgentOptions — builds Claude Code CLI shell command strings.
 *
 * Mirrors Python flow_sdk/builtin/cli_workers/claude_cli.py exactly.
 * All fields map 1-to-1 to CLI flags. Snake_case field names match
 * the serialized cli_config dict from the backend.
 */

import { WorkerCliOptions, type CliField } from './base'

export interface ClaudeAgentOptionsOptions {
  session_id?: string | null
  resume?: boolean
  fork_session_id?: string | null
  model?: string | null
  effort?: string | null
  debug?: boolean
  permission_mode?: string
  chrome?: boolean
  worktree?: boolean
  agents_json?: Record<string, any> | null
  workdir?: string
  env_vars?: Record<string, string>
  add_dirs?: string[]
  print_mode?: boolean
  /** One of "text" | "json" | "stream-json"; omit for CLI default. */
  output_format?: string | null
  /** Required when output_format === "stream-json"; auto-enabled in that case. */
  verbose?: boolean
}

export class ClaudeAgentOptions extends WorkerCliOptions {
  static readonly WORKER_TYPE = 'claude'
  static readonly FIELDS: readonly CliField[] = [
    ['session_id', undefined],
    ['resume', false],
    ['fork_session_id', undefined],
    ['model', undefined],
    ['effort', undefined],
    ['debug', true],
    ['permission_mode', 'bypassPermissions'],
    ['chrome', false],
    ['worktree', false],
    ['agents_json', undefined],
    ['add_dirs', [], 'addDirs'],
    ['print_mode', false],
    ['output_format', undefined],
    ['verbose', false],
  ]

  declare session_id?: string | null
  declare resume: boolean
  declare fork_session_id?: string | null
  declare model?: string | null
  declare effort?: string | null
  declare debug: boolean
  declare permission_mode: string
  declare chrome: boolean
  declare worktree: boolean
  declare agents_json?: Record<string, any> | null
  declare addDirs: string[]
  declare print_mode: boolean
  declare output_format?: string | null
  declare verbose: boolean

  constructor(opts: ClaudeAgentOptionsOptions = {}) {
    super(opts)
    if (opts.output_format === 'stream-json') this.verbose = true

    // Auto-inject CLAUDE_PROJECT_DIR from workdir (same as Python setdefault)
    if (opts.workdir) {
      this.envVars['CLAUDE_PROJECT_DIR'] ??= opts.workdir
    }
  }
}
