import { i18n } from '@lingui/core';
import { msg } from '@lingui/core/macro';
import type { MessageDescriptor } from '@lingui/core';
import type { ClaudeSettingsJsonRecordList } from '@sdk';

// ── Types ───────────────────────────────────────────────

export type FieldType = 'string' | 'boolean' | 'number' | 'string[]' | 'dict' | 'object';
export type Scope = 'default' | 'user' | 'project' | 'local';

export interface SettingsField {
  key: string;
  label: string;
  category: string;
  fieldType: FieldType;
  effectiveValue: unknown;
  scope: Scope;
  userValue?: unknown;
  projectValue?: unknown;
  localValue?: unknown;
  jsonPath: string;
  recordType: string;
  description?: string;
  allowedValues?: string[];
}

// ── JSON path mapping ───────────────────────────────────

const RECORD_JSON_PATH: Record<string, string> = {
  root: '',
  permissions: '/permissions',
  sandbox: '/sandbox',
  attribution: '/attribution',
};

// ── Field Definition Registry ───────────────────────────

interface FieldDef {
  key: string;
  /** Lazy descriptors, resolved in `buildSettingsFields`. This table is
   *  module-level, so an eager `t` would bind the language at import. */
  label: MessageDescriptor;
  category: string;
  fieldType: FieldType;
  /** Which sub-record this field lives in: 'root' | 'permissions' | 'sandbox' | 'attribution' */
  record: 'root' | 'permissions' | 'sandbox' | 'attribution';
  /** The snake_case property name on the FsRecord class */
  recordKey: string;
  description?: MessageDescriptor;
  allowedValues?: string[];
}

/**
 * One field of the table below. Its `record` and `recordKey` follow from the key:
 * `sandbox.network.allowedDomains` is `network_allowed_domains` on the sandbox record, a plain key is its
 * snake_case name on the root record, and an `env.X` key reads `X` in the root record's env dict.
 */
function field(
  key: string,
  label: MessageDescriptor,
  description: MessageDescriptor,
  fieldType: FieldType = 'string',
  over: Pick<FieldDef, 'allowedValues'> = {},
): Omit<FieldDef, 'category'> {
  const [head, ...rest] = key.split('.');
  const record = rest.length && head in RECORD_JSON_PATH ? (head as FieldDef['record']) : 'root';
  const local = record === 'root' ? key : rest.join('_');
  const recordKey = head === 'env' ? key : local.replace(/([a-z0-9])([A-Z])/g, '$1_$2').toLowerCase();
  return { key, label, fieldType, record, recordKey, description, ...over };
}

/** Every field, by category, in display order. */
const FIELDS_BY_CATEGORY: Record<string, Omit<FieldDef, 'category'>[]> = {
  'Model & Performance': [
    field('model', msg`Model`, msg`Default model to use for conversations`),
    field('availableModels', msg`Available Models`, msg`List of models available for selection`, 'string[]'),
    field(
      'alwaysThinkingEnabled',
      msg`Always Thinking Enabled`,
      msg`Enable extended thinking for all conversations`,
      'boolean',
    ),
    field('outputStyle', msg`Output Style`, msg`Default output style`, 'string', {
      allowedValues: ['concise', 'verbose', 'normal'],
    }),
  ],
  Permissions: [
    field('permissions.allow', msg`Allow`, msg`Tool patterns allowed without prompting`, 'string[]'),
    field('permissions.ask', msg`Ask`, msg`Tool patterns that require confirmation`, 'string[]'),
    field('permissions.deny', msg`Deny`, msg`Tool patterns that are always denied`, 'string[]'),
    field(
      'permissions.additionalDirectories',
      msg`Additional Directories`,
      msg`Extra directories Claude can access`,
      'string[]',
    ),
    field('permissions.defaultMode', msg`Default Mode`, msg`Default permission mode`, 'string', {
      allowedValues: ['default', 'plan', 'bypassPermissions'],
    }),
    field(
      'permissions.disableBypassPermissionsMode',
      msg`Disable Bypass Permissions Mode`,
      msg`Prevent use of bypass permissions mode`,
    ),
  ],
  Sandbox: [
    field('sandbox.enabled', msg`Sandbox Enabled`, msg`Enable command sandboxing`, 'boolean'),
    field(
      'sandbox.autoAllowBashIfSandboxed',
      msg`Auto-allow Bash if Sandboxed`,
      msg`Auto-approve bash when sandbox is active`,
      'boolean',
    ),
    field('sandbox.excludedCommands', msg`Excluded Commands`, msg`Commands excluded from sandboxing`, 'string[]'),
    field(
      'sandbox.allowUnsandboxedCommands',
      msg`Allow Unsandboxed Commands`,
      msg`Allow commands to run outside sandbox`,
      'boolean',
    ),
    field(
      'sandbox.enableWeakerNestedSandbox',
      msg`Enable Weaker Nested Sandbox`,
      msg`Use weaker sandbox for nested commands`,
      'boolean',
    ),
    field('sandbox.network.allowedDomains', msg`Allowed Domains`, msg`Domains accessible from sandbox`, 'string[]'),
    field(
      'sandbox.network.allowUnixSockets',
      msg`Allow Unix Sockets`,
      msg`Specific unix sockets allowed in sandbox`,
      'string[]',
    ),
    field(
      'sandbox.network.allowAllUnixSockets',
      msg`Allow All Unix Sockets`,
      msg`Allow all unix socket connections`,
      'boolean',
    ),
    field('sandbox.network.allowLocalBinding', msg`Allow Local Binding`, msg`Allow binding to local ports`, 'boolean'),
    field('sandbox.network.httpProxyPort', msg`HTTP Proxy Port`, msg`Port for HTTP proxy in sandbox`, 'number'),
    field('sandbox.network.socksProxyPort', msg`SOCKS Proxy Port`, msg`Port for SOCKS proxy in sandbox`, 'number'),
  ],
  Authentication: [
    field('apiKeyHelper', msg`API Key Helper`, msg`Command to retrieve API key dynamically`),
    field('forceLoginMethod', msg`Force Login Method`, msg`Force a specific authentication method`),
    field('forceLoginOrgUUID', msg`Force Login Org UUID`, msg`Force login to a specific organization`),
    field('awsAuthRefresh', msg`AWS Auth Refresh`, msg`Command to refresh AWS credentials`),
    field('awsCredentialExport', msg`AWS Credential Export`, msg`Command to export AWS credentials`),
  ],
  Environment: [
    field('env', msg`Environment Variables`, msg`Full environment variable dictionary`, 'dict'),
    field('env.ANTHROPIC_API_KEY', msg`API Key`, msg`Anthropic API key for direct API access`),
    field('env.ANTHROPIC_MODEL', msg`Model Override`, msg`Override the default model via environment`),
    field('env.CLAUDE_CODE_MAX_TURNS', msg`Max Turns`, msg`Maximum number of agentic turns`),
    field('env.CLAUDE_CODE_USE_BEDROCK', msg`Use Bedrock`, msg`Use AWS Bedrock as the backend`, 'string', {
      allowedValues: ['0', '1'],
    }),
    field('env.CLAUDE_CODE_USE_VERTEX', msg`Use Vertex`, msg`Use Google Vertex AI as the backend`, 'string', {
      allowedValues: ['0', '1'],
    }),
    field(
      'env.CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC',
      msg`Disable Non-essential Traffic`,
      msg`Disable telemetry and analytics`,
      'string',
      { allowedValues: ['0', '1'] },
    ),
    field('env.ANTHROPIC_BASE_URL', msg`Base URL`, msg`Custom API base URL for Anthropic`),
    field('env.CLAUDE_CODE_MAX_OUTPUT_TOKENS', msg`Max Output Tokens`, msg`Maximum tokens per model response`),
    field('env.HTTP_PROXY', msg`HTTP Proxy`, msg`HTTP proxy URL for network requests`),
    field('env.HTTPS_PROXY', msg`HTTPS Proxy`, msg`HTTPS proxy URL for network requests`),
    field(
      'env.CLAUDE_CODE_SKIP_PERMISSIONS_WARMUP',
      msg`Skip Permissions Warmup`,
      msg`Skip initial permission check on startup`,
      'string',
      { allowedValues: ['0', '1'] },
    ),
    field('env.BASH_DEFAULT_TIMEOUT_MS', msg`Bash Timeout (ms)`, msg`Default bash command timeout in milliseconds`),
    field('env.AWS_REGION', msg`AWS Region`, msg`AWS region for Bedrock`),
    field('env.AWS_PROFILE', msg`AWS Profile`, msg`AWS CLI profile name`),
    field('env.CLOUD_ML_REGION', msg`Vertex Region`, msg`GCP region for Vertex AI`),
    field('env.ANTHROPIC_VERTEX_PROJECT_ID', msg`Vertex Project ID`, msg`GCP project ID for Vertex AI`),
    field('env.CLAUDE_CODE_ANTHROPIC_TIMEOUT', msg`API Timeout`, msg`Timeout for Anthropic API calls in ms`),
    field('env.CLAUDE_CODE_MAX_MEMORY', msg`Max Memory`, msg`Maximum memory usage limit`),
    field('env.DISABLE_PROMPT_CACHING', msg`Disable Prompt Caching`, msg`Disable API prompt caching`, 'string', {
      allowedValues: ['0', '1'],
    }),
    field('env.CLAUDE_CODE_REASONING_EFFORT', msg`Reasoning Effort`, msg`Control reasoning effort level`, 'string', {
      allowedValues: ['low', 'medium', 'high'],
    }),
  ],
  Hooks: [
    field('hooks', msg`Hooks`, msg`Shell commands triggered by tool events`, 'object'),
    field('disableAllHooks', msg`Disable All Hooks`, msg`Disable all hook execution`, 'boolean'),
  ],
  'Files & Directories': [
    field('respectGitignore', msg`Respect Gitignore`, msg`Respect .gitignore when searching files`, 'boolean'),
    field('fileSuggestion', msg`File Suggestion`, msg`File suggestion configuration`, 'object'),
    field('plansDirectory', msg`Plans Directory`, msg`Directory for saving plan files`),
  ],
  'UI & Display': [
    field('language', msg`Language`, msg`Preferred language for responses`),
    field('showTurnDuration', msg`Show Turn Duration`, msg`Show timing info for each turn`, 'boolean'),
    field('spinnerVerbs', msg`Spinner Verbs`, msg`Custom verbs for the progress spinner`, 'object'),
    field('spinnerTipsEnabled', msg`Spinner Tips Enabled`, msg`Show tips while spinner is active`, 'boolean'),
    field('spinnerTipsOverride', msg`Spinner Tips Override`, msg`Custom tip content for the spinner`, 'object'),
    field(
      'terminalProgressBarEnabled',
      msg`Terminal Progress Bar Enabled`,
      msg`Show a progress bar in the terminal`,
      'boolean',
    ),
    field('prefersReducedMotion', msg`Prefers Reduced Motion`, msg`Reduce animations and motion effects`, 'boolean'),
    field('statusLine', msg`Status Line`, msg`Status line display configuration`, 'object'),
  ],
  'MCP Servers': [
    field(
      'enableAllProjectMcpServers',
      msg`Enable All Project MCP Servers`,
      msg`Auto-enable all project-level MCP servers`,
      'boolean',
    ),
    field('enabledMcpjsonServers', msg`Enabled MCP JSON Servers`, msg`MCP servers explicitly enabled`, 'string[]'),
    field('disabledMcpjsonServers', msg`Disabled MCP JSON Servers`, msg`MCP servers explicitly disabled`, 'string[]'),
  ],
  Plugins: [
    field('enabledPlugins', msg`Enabled Plugins`, msg`Plugin enable/disable flags`, 'dict'),
    field('extraKnownMarketplaces', msg`Extra Known Marketplaces`, msg`Additional plugin marketplace URLs`, 'object'),
  ],
  Attribution: [
    field('attribution.commit', msg`Commit Attribution`, msg`Co-author line for git commits`),
    field('attribution.pr', msg`PR Attribution`, msg`Attribution line for pull requests`),
  ],
  'Updates & Maintenance': [
    field('autoUpdatesChannel', msg`Auto Updates Channel`, msg`Update channel for auto-updates`, 'string', {
      allowedValues: ['stable', 'beta', 'disabled'],
    }),
    field('cleanupPeriodDays', msg`Cleanup Period (Days)`, msg`Days before old sessions are cleaned up`, 'number'),
  ],
  'Company & Team': [
    field('companyAnnouncements', msg`Company Announcements`, msg`Announcements shown at startup`, 'string[]'),
    field('teammateMode', msg`Teammate Mode`, msg`Team collaboration mode`),
    field('includeCoAuthoredBy', msg`Include Co-Authored-By`, msg`Add Co-Authored-By to git commits`, 'boolean'),
  ],
};

const FIELD_DEFS: FieldDef[] = Object.entries(FIELDS_BY_CATEGORY).flatMap(([category, fields]) =>
  fields.map((f) => ({ ...f, category })),
);

/** Ordered list of categories for display. */
export const CATEGORY_ORDER = Object.keys(FIELDS_BY_CATEGORY);

// ── Default values ──────────────────────────────────────

function isDefaultValue(value: unknown, fieldType: FieldType): boolean {
  if (value === undefined || value === null) return true;
  if (fieldType === 'string' && value === '') return true;
  if (fieldType === 'number' && value === 0) return true;
  if (fieldType === 'boolean' && value === false) return true;
  if (fieldType === 'string[]' && Array.isArray(value) && value.length === 0) return true;
  if (fieldType === 'dict' && typeof value === 'object' && Object.keys(value as Record<string, unknown>).length === 0)
    return true;
  if (fieldType === 'object' && typeof value === 'object' && Object.keys(value as Record<string, unknown>).length === 0)
    return true;
  return false;
}

// ── Extracting values from record lists ─────────────────

/**
 * Read a dynamic wire key off a record.
 *
 * These records are classes populated field-by-field from JSON, so a key the
 * class does not declare still exists at runtime — but a class type has no
 * index signature, so `record[key]` will not type-check. `Reflect.get` is the
 * cast-free way to say it; the previous `as Record<string, unknown>` did not
 * even compile, since a class with methods does not overlap that type.
 */
function readWireKey(record: object, key: string): unknown {
  return Reflect.get(record, key);
}

function getRecordValue(recordList: ClaudeSettingsJsonRecordList | null, def: FieldDef): unknown {
  if (!recordList) return undefined;

  // Handle expanded env var fields: recordKey starts with 'env.'
  if (def.recordKey.startsWith('env.')) {
    const envVarName = def.recordKey.substring(4);
    const root = recordList.root;
    if (!root) return undefined;
    const envDict = readWireKey(root, 'env') as Record<string, string> | undefined;
    if (!envDict || typeof envDict !== 'object') return undefined;
    return envDict[envVarName] ?? undefined;
  }

  const sub = recordList[def.record as keyof ClaudeSettingsJsonRecordList];
  if (!sub || typeof sub !== 'object') return undefined;
  const val = readWireKey(sub, def.recordKey);
  return val;
}

// ── Flatten & merge ─────────────────────────────────────

export function flattenSettings(
  userRecords: ClaudeSettingsJsonRecordList | null,
  projectRecords: ClaudeSettingsJsonRecordList | null,
  localRecords: ClaudeSettingsJsonRecordList | null,
): SettingsField[] {
  return FIELD_DEFS.map((def) => {
    const userVal = getRecordValue(userRecords, def);
    const projectVal = getRecordValue(projectRecords, def);
    const localVal = getRecordValue(localRecords, def);

    const userSet = !isDefaultValue(userVal, def.fieldType);
    const projectSet = !isDefaultValue(projectVal, def.fieldType);
    const localSet = !isDefaultValue(localVal, def.fieldType);

    // Effective: local > project > user > default
    let effectiveValue: unknown;
    let scope: Scope;

    if (localSet) {
      effectiveValue = localVal;
      scope = 'local';
    } else if (projectSet) {
      effectiveValue = projectVal;
      scope = 'project';
    } else if (userSet) {
      effectiveValue = userVal;
      scope = 'user';
    } else {
      effectiveValue = undefined;
      scope = 'default';
    }

    return {
      key: def.key,
      label: i18n._(def.label),
      category: def.category,
      fieldType: def.fieldType,
      effectiveValue,
      scope,
      userValue: userSet ? userVal : undefined,
      projectValue: projectSet ? projectVal : undefined,
      localValue: localSet ? localVal : undefined,
      jsonPath: RECORD_JSON_PATH[def.record],
      recordType: def.record,
      description: def.description ? i18n._(def.description) : undefined,
      allowedValues: def.allowedValues,
    };
  });
}

// ── Search ──────────────────────────────────────────────

export function matchesSearch(field: SettingsField, query: string): boolean {
  const q = query.toLowerCase();
  if (field.label.toLowerCase().includes(q)) return true;
  if (field.key.toLowerCase().includes(q)) return true;
  if (field.category.toLowerCase().includes(q)) return true;
  if (field.description?.toLowerCase().includes(q)) return true;
  // Search within stringified values
  if (field.effectiveValue !== undefined) {
    const str = typeof field.effectiveValue === 'string' ? field.effectiveValue : JSON.stringify(field.effectiveValue);
    if (str.toLowerCase().includes(q)) return true;
  }
  return false;
}

// ── Group by category ───────────────────────────────────

export function groupByCategory(fields: SettingsField[]): Map<string, SettingsField[]> {
  const groups = new Map<string, SettingsField[]>();
  for (const cat of CATEGORY_ORDER) {
    const catFields = fields.filter((f) => f.category === cat);
    if (catFields.length > 0) {
      groups.set(cat, catFields);
    }
  }
  return groups;
}

/**
 * Display names for the setting categories.
 *
 * The category itself stays the English string everywhere it is USED as data —
 * the grouping Map's key, the accordion's `value`, and `CATEGORY_ORDER` — so
 * ordering and open/closed state key off something stable. Only the heading the
 * user reads goes through here.
 */
const CATEGORY_LABELS: Record<string, MessageDescriptor> = {
  'Model & Performance': msg`Model & Performance`,
  Permissions: msg`Permissions`,
  Sandbox: msg`Sandbox`,
  Authentication: msg`Authentication`,
  Environment: msg`Environment`,
  Hooks: msg`Hooks`,
  'Files & Directories': msg`Files & Directories`,
  'UI & Display': msg`UI & Display`,
  'MCP Servers': msg`MCP Servers`,
  Plugins: msg`Plugins`,
  Attribution: msg`Attribution`,
  'Updates & Maintenance': msg`Updates & Maintenance`,
  'Company & Team': msg`Company & Team`,
};

/** Translated heading for a category key; unknown keys fall back to the key. */
export function categoryLabel(category: string): string {
  const descriptor = CATEGORY_LABELS[category];
  return descriptor ? i18n._(descriptor) : category;
}
