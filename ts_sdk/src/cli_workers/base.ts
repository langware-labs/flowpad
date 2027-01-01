/**
 * WorkerCliOptions — the client-side carrier for a worker's persisted CLI
 * configuration.
 *
 * Mirrors the field set of Python `flow_sdk/builtin/cli_workers/base.py`. This
 * class only holds and serializes those fields (`toJson`/`fromJson`); the
 * backend is the sole authority for turning them into an actual command line,
 * so no argv or shell-string building happens here.
 */

/**
 * One persisted field: its key in the serialized `cli_config` (and in the
 * constructor options), the value it takes when unset, and the property that
 * holds it when that is not the key itself.
 */
export type CliField = readonly [key: string, fallback: unknown, prop?: string]

type CliOptionsClass<T> = { new (opts?: any): T; FIELDS: readonly CliField[] }

export abstract class WorkerCliOptions {
  /** `worker_type` in the serialized form. */
  static readonly WORKER_TYPE: string
  /** The subclass's own fields, in the order they are serialized. */
  static readonly FIELDS: readonly CliField[]

  workdir?: string
  envVars: Record<string, string>

  constructor(opts: Record<string, any> = {}) {
    this.workdir = opts.workdir ?? undefined
    this.envVars = { ...(opts.env_vars ?? {}) }
    const self = this as Record<string, any>
    for (const [key, fallback, prop] of (this.constructor as typeof WorkerCliOptions).FIELDS) {
      self[prop ?? key] = opts[key] ?? (Array.isArray(fallback) ? [] : fallback)
    }
  }

  addEnv(key: string, value: string): void {
    this.envVars[key] = value
  }

  toJson(): Record<string, any> {
    const cls = this.constructor as typeof WorkerCliOptions
    const self = this as Record<string, any>
    const json: Record<string, any> = { workdir: this.workdir, env_vars: this.envVars, worker_type: cls.WORKER_TYPE }
    for (const [key, , prop] of cls.FIELDS) json[key] = self[prop ?? key]
    // An unset effort is left out, so the worker's own default applies.
    if (!json.effort) delete json.effort
    return json
  }

  static fromJson<T extends WorkerCliOptions>(this: CliOptionsClass<T>, data: Record<string, any>): T {
    // The constructor fills what is missing; a stored flag only has to become a boolean.
    const opts: Record<string, any> = { ...data }
    for (const [key, fallback] of this.FIELDS) {
      if (typeof fallback === 'boolean' && data[key] !== undefined) opts[key] = Boolean(data[key])
    }
    return new this(opts)
  }
}
