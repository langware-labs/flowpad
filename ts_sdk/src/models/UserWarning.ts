import { CredentialsSubview, ViewType } from '../utils/ui/view-types';

/**
 * Icon names available for warnings
 */
export type WarningIconName =
  | 'AlertTriangle'
  | 'ArrowUpCircle'
  | 'AlertCircle'
  | 'AlertOctagon'
  | 'Info'
  | 'X'
  | 'CloudOff'
  | 'Wifi'
  | 'WifiOff'
  | 'Settings'
  | 'Key'
  | 'KeyRound'
  | 'FolderX';

/**
 * Color variants for warnings
 */
export type WarningColor = 'yellow' | 'red' | 'orange' | 'blue' | 'gray';

/**
 * Represents a user-facing warning with navigation capability
 */
export interface UserWarning {
  /** Unique identifier for the warning */
  id: string;
  /** Icon to display for the warning */
  icon: WarningIconName;
  /** Color theme for the warning */
  color: WarningColor;
  /** Short message describing the warning */
  message: string;
  /** Optional longer description */
  description?: string;
  /** How a list's one line says it, when the message carries more than a glance needs. */
  line?: { name: string; text: string };
  /** ViewType to navigate to when clicking the warning */
  targetView: ViewType;
  /** Optional pointer for the target view (e.g., file path, section) */
  targetPointer?: string;
  /** Optional wiki page title to open on click — used when no `onClick` is set */
  wikiPage?: string;
  /** Optional callback to execute when the warning is clicked (in addition to navigation) */
  onClick?: () => void;
  /** Optional button drawn inside the warning, for the one thing a person can do about it. */
  action?: {
    label: string;
    onClick: () => void | Promise<void>;
    /** The action starts a background run found by this target: the warning stays to show the run. */
    runTarget?: string;
  };
  /**
   * False for an informational warning where nothing is broken (its click is the fix): the entry
   * offers Review, which does the same as clicking it, instead of Diagnose & fix, and is not counted.
   */
  diagnosable?: false;
  /** The warning's fix is an install: its Install button starts a background run with this prompt. */
  installPrompt?: string;
}

/**
 * Warning IDs for built-in warnings
 */
export const WARNING_IDS = {
  CLOUD_DISCONNECTED: 'cloud-disconnected',
  CLOUD_LOGIN_FAILED: 'cloud-login-failed',
  CLOUD_CONNECTION_LOST: 'cloud-connection-lost',
  CLOUD_CONNECTION_AUTH_REJECTED: 'cloud-connection-auth-rejected',
  HUB_REQUEST_FAILED: 'hub-request-failed',
  NO_COMPUTE_NODE: 'no-compute-node',
  NO_HARNESS: 'no-harness',
  HARNESS_LOGIN: 'harness-login-required',
  SNIFFER_NOT_FOUND: 'sniffer-not-found',
  SYNCMD_NOT_FOUND: 'syncmd-not-found',
  SNIFFER_ACTIVE: 'sniffer-active',
  SECRETS_NOT_ENABLED: 'secrets-not-enabled',
  EMPTY_PROJECTS: 'empty-projects',
  ORPHANED_PROJECTS: 'orphaned-projects',
  SETUP_INCOMPLETE: 'setup-incomplete',
  HARNESS_UPDATE: 'harness-update',
} as const;

/**
 * Create a warning for cloud not connected
 */
export function createCloudDisconnectedWarning(): UserWarning {
  return {
    id: WARNING_IDS.CLOUD_DISCONNECTED,
    icon: 'CloudOff',
    color: 'gray',
    message: 'Cloud Disconnected',
    description: 'Sharing, backup and download are blocked',
    targetView: ViewType.CREDENTIALS,
    targetPointer: CredentialsSubview.CONNECTIONS,
    onClick: async () => {
      try {
        const { cloudManager } = await import('../services/cloud_login');
        await cloudManager.login();
      } catch (e) {
        console.error('[Cloud Login] Failed:', e);
      }
    },
  };
}

/**
 * Create a warning for a failed cloud login attempt (rejected creds, timeout, network).
 * The description carries the cloud-side error message.
 */
export function createCloudLoginFailedWarning(description: string): UserWarning {
  return {
    id: WARNING_IDS.CLOUD_LOGIN_FAILED,
    icon: 'CloudOff',
    color: 'red',
    message: 'Cloud Login Failed',
    description,
    targetView: ViewType.CREDENTIALS,
    targetPointer: CredentialsSubview.CONNECTIONS,
  };
}

/**
 * Fires when login is OK but the hub WS connection has dropped — distinct
 * from cloud-disconnected (which means logged-out). Action: reconnect.
 */
export function createCloudConnectionLostWarning(description?: string): UserWarning {
  return {
    id: WARNING_IDS.CLOUD_CONNECTION_LOST,
    icon: 'CloudOff',
    color: 'yellow',
    message: 'Cloud Connection Lost',
    description: description ?? 'Sharing and realtime updates are paused.',
    targetView: ViewType.CREDENTIALS,
    targetPointer: CredentialsSubview.CONNECTIONS,
    onClick: async () => {
      try {
        const { cloudManager } = await import('../services/cloud_login');
        await cloudManager.connectHubWs();
      } catch (e) {
        console.error('[Cloud Reconnect] Failed:', e);
      }
    },
  };
}

/**
 * Specialised variant of "connection lost" for the auth-rejected case — the
 * hub explicitly turned us away at the WS layer. Action: try reconnect (the
 * underlying bug may still be there, but at least the user can retry).
 */
export function createCloudConnectionAuthRejectedWarning(description?: string): UserWarning {
  return {
    id: WARNING_IDS.CLOUD_CONNECTION_AUTH_REJECTED,
    icon: 'CloudOff',
    color: 'red',
    message: 'Hub Rejected Connection',
    description: description ?? 'The hub refused this client. Try reconnect.',
    targetView: ViewType.CREDENTIALS,
    targetPointer: CredentialsSubview.CONNECTIONS,
    onClick: async () => {
      try {
        const { cloudManager } = await import('../services/cloud_login');
        await cloudManager.connectHubWs();
      } catch (e) {
        console.error('[Cloud Reconnect] Failed:', e);
      }
    },
  };
}

/**
 * Soft warning for a failed hub HTTP call (e.g. fs/download 404, a 5xx from
 * a hub action). Distinct from CLOUD_CONNECTION_LOST — the WS may be fine;
 * a single request just failed. The description carries the full
 * `METHOD path STATUS: message` so the copy button on the warning item
 * yields a useful, copyable detail line.
 */
export function createHubRequestFailedWarning(detail: {
  method: string;
  path: string;
  statusCode: number;
  message: string;
  /** What the user can do about it. */
  action?: string;
  /** ms since epoch of the failure, so an old warning does not read as current. */
  ts?: number;
  onDismiss?: () => void;
}): UserWarning {
  const { method, path, statusCode, message, action, ts, onDismiss } = detail;
  const when = ts
    ? `Last failed ${new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}.`
    : '';
  return {
    id: WARNING_IDS.HUB_REQUEST_FAILED,
    icon: 'CloudOff',
    color: 'orange',
    message: 'Cloud Request Failed',
    description: [`${method} ${path} ${statusCode}: ${message}`.trim(), when, action && `${action}.`]
      .filter(Boolean)
      .join(' '),
    targetView: ViewType.CREDENTIALS,
    targetPointer: CredentialsSubview.CONNECTIONS,
    onClick: onDismiss,
  };
}

/**
 * Create a warning for no compute node in context
 */
export function createNoComputeNodeWarning(): UserWarning {
  return {
    id: WARNING_IDS.NO_COMPUTE_NODE,
    icon: 'AlertCircle',
    color: 'orange',
    message: 'No Compute Node',
    description: 'No compute environment is available. Shell and code execution are disabled.',
    targetView: ViewType.MACHINE,
  };
}

/**
 * Create a warning for no installed harness (coding agent CLI). Clicking it
 * opens the shipped "Install a harness" wiki page with per-harness install
 * instructions.
 */
export function createNoHarnessWarning(): UserWarning {
  return {
    id: WARNING_IDS.NO_HARNESS,
    icon: 'AlertCircle',
    color: 'orange',
    message: 'No harness found',
    description: 'Install a coding agent CLI (Claude, Codex or Copilot) to run agents. Click for setup instructions.',
    targetView: ViewType.CAPABILITIES,
    wikiPage: 'Install a harness',
  };
}

/**
 * Empty projects are piling up — old workspace folders with no sessions and no
 * files, left behind by harness runs.
 *
 * Informational, and deliberately gray rather than orange: nothing is broken,
 * and clicking it opens the cleanup screen rather than cleaning anything up.
 * The count comes from the project scan, so the warning appears only after a
 * scan has actually run.
 */
export function createEmptyProjectsWarning(count: number): UserWarning {
  return {
    id: WARNING_IDS.EMPTY_PROJECTS,
    icon: 'FolderX',
    color: 'gray',
    message: `${count.toLocaleString()} empty projects`,
    description: 'Old workspace folders with no sessions or files. Click to review and clean up.',
    targetView: ViewType.LENS,
    targetPointer: 'projects/cleanup',
    diagnosable: false,
  };
}

/**
 * Projects whose folder is gone — deleted or moved outside Flowpad. Only the row
 * is left, and it still holds its name and its path, so it can refuse opening
 * another folder. Clicking opens the cleanup screen on its "Missing folder" tab.
 */
export function createOrphanedProjectsWarning(count: number): UserWarning {
  return {
    id: WARNING_IDS.ORPHANED_PROJECTS,
    icon: 'FolderX',
    color: 'gray',
    message: count === 1 ? '1 project without a folder' : `${count.toLocaleString()} projects without a folder`,
    description: 'Their folders were deleted or moved. Click to review and remove them.',
    targetView: ViewType.LENS,
    targetPointer: 'projects/cleanup/orphaned',
  };
}

/**
 * Create a warning shown when the default assistant is installed and nothing
 * funds it — no login, no key, no hub endpoint. The warnings popover routes
 * clicks on this id to the Assistants & keys modal.
 */
export function createHarnessLoginWarning(reason: string): UserWarning {
  return {
    id: WARNING_IDS.HARNESS_LOGIN,
    icon: 'KeyRound',
    color: 'orange',
    message: 'Default assistant not funded',
    // The funding layer's own sentence for why — it is the only author of that fact.
    description: `${reason} Click to sign in or add a key.`,
    targetView: ViewType.CAPABILITIES,
  };
}

/**
 * A harness CLI is behind its newest release (`available`), or a session proved it too old
 * for the model it asked for (`required`). The description is the command that updates it.
 */
export function createHarnessUpdateWarning(h: {
  worker_type: string;
  label: string;
  version: string;
  latest_version?: string;
  update?: string;
  update_command?: string;
}): UserWarning {
  const required = h.update === 'required';
  const versions = `${h.version}${h.latest_version ? ` → ${h.latest_version}` : ''}`;
  return {
    id: `${WARNING_IDS.HARNESS_UPDATE}-${h.worker_type}`,
    icon: 'ArrowUpCircle',
    color: required ? 'red' : 'yellow',
    message: required ? `${h.label} ${versions} — too old for this model` : `${h.label} ${versions} available`,
    description: h.update_command ? `Update it: ${h.update_command}` : `Update ${h.label} to the newest version.`,
    ...(!required && h.latest_version ? { line: { name: h.label, text: `${h.latest_version} is available` } } : {}),
    targetView: ViewType.CAPABILITIES,
    diagnosable: false,
  };
}

/**
 * Create a warning shown when the OS keychain access for app-secrets has
 * not been approved yet. Clicking it opens the SecretApprovalDialog via
 * `secretApprovalGate.request()`.
 */
export function createSecretsNotEnabledWarning(): UserWarning {
  return {
    id: WARNING_IDS.SECRETS_NOT_ENABLED,
    icon: 'Key',
    color: 'yellow',
    message: 'Keychain access not enabled',
    description: 'Approve OS keychain access so Flowpad can store login tokens and app secrets.',
    targetView: ViewType.AI_CONFIG,
  };
}

/**
 * Create a warning shown while the hook sniffer is actually installed in the
 * harness settings file — every coding-agent session on this machine reports
 * its hook events to Flowpad. Clicking it turns the sniffer off (routed to the
 * `sniffer.disable` command by the warnings popover, so the toast and the
 * popover share one disable path and one wording).
 */
export const SNIFFER_ACTIVE_WARNING: UserWarning = {
  id: WARNING_IDS.SNIFFER_ACTIVE,
  icon: 'AlertTriangle',
  color: 'yellow',
  message: 'Hook sniffer is on',
  description: 'Claude Code hooks report every session on this machine to Flowpad.',
  targetView: ViewType.HOOKS,
};

/**
 * Create a warning for sniffer hook not found
 */
export function createSnifferNotFoundWarning(): UserWarning {
  return {
    id: WARNING_IDS.SNIFFER_NOT_FOUND,
    icon: 'AlertTriangle',
    color: 'yellow',
    message: 'Sniffer Not Ready',
    description: 'Hook sniffer is enabled but the hook entity was not found. Try reloading.',
    targetView: ViewType.HOOKS,
  };
}

/**
 * The project is a git repository and `syncmd` — the tool that keeps its harness markdown files
 * equal — is not installed here, or is too old. Informational: nothing is broken, the footer's
 * MD chip is just not shown.
 */
export function createSyncmdNotFoundWarning(status: { version: string; install_hint: string }): UserWarning {
  return {
    id: WARNING_IDS.SYNCMD_NOT_FOUND,
    icon: 'Info',
    color: 'yellow',
    message: status.version ? `syncmd ${status.version} is too old` : 'syncmd is not installed',
    description: `CLAUDE.md, AGENTS.md and skills of this project are not checked for drift. ${
      status.version ? 'Update' : 'Install'
    } it: ${status.install_hint}`,
    targetView: ViewType.CAPABILITIES,
    diagnosable: false,
    installPrompt: `Install or update syncmd on this machine with \`${status.install_hint}\`, then run \`syncmd --version\` and tell me the installed version.
If the install fails, or syncmd is still not found or too old afterwards, find out why before answering: check that node and npm exist and their versions, the npm global prefix (npm prefix -g) and whether its bin folder is on PATH, write permission on that prefix (EACCES), the npm registry and network, and whether another syncmd earlier on PATH shadows the new one. Fix what you safely can without sudo; otherwise tell me the cause and the exact command I need to run.`,
  };
}
