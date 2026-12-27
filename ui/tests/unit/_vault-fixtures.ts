import { OpenFailure, SecretScope, VaultAccess, type ActiveVault, type VaultAccessState } from '@sdk';

/** A vault's access as the backend answers it. */
export const says = (state: VaultAccess, over: Partial<VaultAccessState> = {}): VaultAccessState => ({
  state,
  can_open: state === VaultAccess.SEALED,
  can_close: state === VaultAccess.OPEN,
  detail: '',
  waiting: false,
  failure: OpenFailure.NONE,
  denied: false,
  account: '',
  sessions: 0,
  ...over,
});

const vault = (over: Partial<ActiveVault>): ActiveVault => ({
  scope: SecretScope.PROJECT,
  name: 'team',
  vault: { manager: 'gcp', config: {} },
  manager_title: 'Google Secret Manager',
  icon: 'brands.google-secret-manager',
  missing_tool: '',
  place: over.name ?? 'team',
  in_browser: true,
  idle_seconds: 0,
  access: null,
  is_default: true,
  ...over,
});

/** A vault of the project in Google Secret Manager. */
export const google = (name: string, access: VaultAccessState | null, over: Partial<ActiveVault> = {}) =>
  vault({ name, access, ...over });

/** A 1Password vault: the person's own, unless `over` says otherwise. */
export const onePassword = (access: VaultAccessState | null, over: Partial<ActiveVault> = {}) =>
  vault({
    scope: SecretScope.GLOBAL,
    name: 'global',
    vault: { manager: 'onepassword', config: { vault: 'Private' } },
    manager_title: '1Password',
    icon: 'brands.1password',
    place: 'Private',
    in_browser: false,
    idle_seconds: 600,
    is_default: false,
    access,
    ...over,
  });
