import { plural } from '@lingui/core/macro';
import { useLingui } from '@lingui/react/macro';
import { OpenFailure, VaultAccess, type CloudAccessState, type DiscoveryCheck, type VaultAccessState } from '@sdk';

/** Where a vault or a cloud account stands on this computer. One list for both. */
export enum AccessState {
  CHECKING = 'checking',
  INSTALLING = 'installing',
  NOT_INSTALLED = 'not_installed',
  /** Locked, or signed out, and nobody needs it. */
  SHUT = 'shut',
  /** Shut, and something waits for it. */
  NEEDED = 'needed',
  /** The person is being asked, in the manager's app or in a browser. */
  WAITING = 'waiting',
  OPEN = 'open',
  /** Open, and this account may not read this vault. */
  DENIED = 'denied',
  FAILED = 'failed',
  /** The manager does not say: only a read tells. */
  UNKNOWN = 'unknown',
}

/** What a row's one button does. */
export enum AccessAct {
  OPEN = 'open',
  CANCEL = 'cancel',
  INSTALL = 'install',
  REQUEST = 'request',
}

/** What a row can be doing: its button, locking or signing out, or an entry of its ⋯ menu. */
export type RowAct = AccessAct | 'close' | 'menu';

/** The state a row shows: what this window just asked for, else what is known. */
export function shownState(known: AccessState, acting: RowAct | null, failed: RowAct | null): AccessState {
  switch (acting) {
    case AccessAct.OPEN:
      return AccessState.WAITING;
    case AccessAct.INSTALL:
      return AccessState.INSTALLING;
    case AccessAct.CANCEL:
    case 'close':
      return AccessState.CHECKING;
    default:
      return failed === AccessAct.OPEN && known !== AccessState.OPEN ? AccessState.FAILED : known;
  }
}

export type AccessTone = 'ok' | 'rest' | 'ask' | 'bad' | 'none' | 'busy';

/** One state as it is drawn. */
export interface AccessLook {
  state: AccessState;
  tone: AccessTone;
  word: string;
  /** What the word means, on hover. */
  tip?: string;
  /** Said under the row. */
  why?: string;
  button?: { act: AccessAct; label: string; main: boolean };
  /** What waits for it, by itself. */
  waits?: string;
  /** It needs the person now: the footer's icon carries a dot. */
  asks: boolean;
}

/** What is known of the vault or the account beside its state. */
export interface AccessAbout {
  kind: 'vault' | 'account';
  /** The manager or the cloud: "1Password". */
  title: string;
  /** The person is asked in a browser, not in the manager's own app. */
  inBrowser: boolean;
  /** Why the last change did not work, in the tool's words. */
  detail?: string;
  failure?: OpenFailure;
  account?: string;
  sessions?: number;
  /** The command line that is missing: "op". */
  tool?: string;
  /** Minutes without use after which it locks by itself; 0: it does not. */
  idleMinutes?: number;
  /** There is a sign-in to run. */
  canOpen?: boolean;
  /** What on this screen waits for it, and what its button then says. */
  need?: { word?: string; label?: string };
}

/** The codes a read of a vault is refused with that its row already says: locked, not installed, no access. */
const SAID_BY_THE_ROW = new Set(['denied', 'sealed', 'needs_connection', 'manager_missing']);
export const saidByTheRow = (code: string | null | undefined) => SAID_BY_THE_ROW.has(code ?? '');

export function vaultState(access: VaultAccessState | null | undefined, needed = false): AccessState {
  if (!access) return AccessState.CHECKING;
  if (access.waiting) return AccessState.WAITING;
  switch (access.state) {
    case VaultAccess.NOT_INSTALLED:
      return AccessState.NOT_INSTALLED;
    case VaultAccess.OPEN:
      return access.denied ? AccessState.DENIED : AccessState.OPEN;
    case VaultAccess.UNKNOWN:
      return access.denied ? AccessState.DENIED : AccessState.UNKNOWN;
    case VaultAccess.SEALED:
      if (access.failure) return AccessState.FAILED;
      return needed || access.sessions ? AccessState.NEEDED : AccessState.SHUT;
  }
}

export function accountState(access: CloudAccessState | null | undefined): AccessState {
  if (!access) return AccessState.CHECKING;
  if (access.waiting) return AccessState.WAITING;
  if (access.state === 'not_installed') return AccessState.NOT_INSTALLED;
  if (access.state === 'signed_in') return AccessState.OPEN;
  return access.failed ? AccessState.FAILED : AccessState.SHUT;
}

/** The one place a state becomes a dot, a word and a button, for every vault and account on every screen. */
export function useAccessLook() {
  const { t } = useLingui();
  return (state: AccessState, about: AccessAbout): AccessLook => {
    const { title, detail, account, need, sessions = 0, idleMinutes = 0, tool, canOpen = true } = about;
    const says =
      about.kind === 'vault'
        ? { shut: t`Locked`, open: t`Unlocked`, verb: t`Unlock`, failed: t`Did not unlock` }
        : { shut: t`Signed out`, open: t`Signed in`, verb: t`Sign in`, failed: t`Did not sign in` };
    const locks = idleMinutes
      ? t`${title} locks itself after ${plural(idleMinutes, { one: '# minute', other: '# minutes' })} without use`
      : undefined;
    const open = (main: boolean, label = says.verb) =>
      canOpen ? { act: AccessAct.OPEN, label, main } : undefined;
    const look = (tone: AccessTone, word: string, rest: Partial<AccessLook> = {}): AccessLook => ({
      state,
      tone,
      word,
      why: detail || undefined,
      asks: false,
      ...rest,
    });
    switch (state) {
      case AccessState.CHECKING:
        return look('busy', t`Checking…`);
      case AccessState.INSTALLING:
        return look('busy', t`Installing…`);
      case AccessState.NOT_INSTALLED:
        return look('none', t`Not installed`, {
          tip: tool ? t`The ${title} command line (${tool}) is not on this computer` : undefined,
          button: { act: AccessAct.INSTALL, label: t`Install`, main: true },
          asks: true,
        });
      case AccessState.SHUT:
        return look('rest', says.shut, { tip: locks, button: open(false) });
      case AccessState.NEEDED: {
        const waits =
          need?.word || (sessions ? plural(sessions, { one: '# session waits', other: '# sessions wait' }) : '');
        return look('ask', [says.shut, waits].filter(Boolean).join(' · '), {
          waits,
          button: open(true, need?.label),
          asks: true,
        });
      }
      case AccessState.WAITING:
        return look('busy', about.inBrowser ? t`Finish in your browser` : t`Approve in ${title}`, {
          why: undefined,
          button: { act: AccessAct.CANCEL, label: t`Cancel`, main: false },
          asks: true,
        });
      case AccessState.OPEN:
        return look('ok', says.open, { tip: locks });
      case AccessState.DENIED:
        return look('bad', t`No access`, {
          why: account
            ? t`${account} may not read this vault. Its owner can add you.`
            : t`Your account may not read this vault. Its owner can add you.`,
          button: { act: AccessAct.REQUEST, label: t`Request access`, main: true },
          asks: true,
        });
      case AccessState.FAILED: {
        const why = {
          [OpenFailure.DISMISSED]: t`The request was dismissed in ${title}.`,
          [OpenFailure.TIMED_OUT]: t`${title} got no answer in time.`,
          [OpenFailure.OTHER]: detail,
          [OpenFailure.NONE]: detail,
        }[about.failure ?? OpenFailure.NONE];
        return look('bad', says.failed, { why, button: open(true, t`Try again`), asks: true });
      }
      case AccessState.UNKNOWN:
        return look('rest', t`Not known`, {
          tip: t`${title} does not say whether it is unlocked`,
          button: open(false),
        });
    }
  };
}

/** One thing the add dialog checked on this computer, in the same dots and words. */
export function useCheckLook() {
  const { t } = useLingui();
  return (check: DiscoveryCheck, about: { vendor: string; signsIn: boolean }): { name: string; tone: AccessTone; word: string } => {
    const cli = check.id === 'cli';
    const account = check.id === 'signin';
    const name = cli
      ? t`Command line`
      : account
        ? t`${about.vendor} account`
        : ({ project: t`Cloud project`, vault: t`Vault` }[check.id] ?? check.label);
    switch (check.state) {
      case 'ok':
        if (cli) return { name, tone: 'ok', word: t`Installed` };
        if (account) return { name, tone: 'ok', word: about.signsIn ? t`Signed in` : t`Unlocked` };
        return { name, tone: 'ok', word: t`Ready` };
      case 'missing':
        return { name, tone: 'none', word: t`Not installed` };
      case 'signed_out':
        return { name, tone: 'rest', word: about.signsIn ? t`Signed out` : t`Locked` };
      case 'failed':
        return { name, tone: 'bad', word: t`Did not work` };
      case 'pending':
        return { name, tone: 'rest', word: t`Next` };
    }
  };
}
