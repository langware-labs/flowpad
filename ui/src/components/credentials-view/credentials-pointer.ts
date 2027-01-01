import { CredentialsSubview } from '@sdk';

/**
 * The credentials view's pointer: `<subview>[/<projectId>[/<entry>]]` — `entry` is the typeid of the credential
 * shown selected (what a setup dialog's row links to).
 *
 * Both the active tab and the selected project live in the URL rather than in
 * component state — so a reload lands where you were, and picking a project is
 * a navigation rather than a hidden write. `foldsPointer` on the registry entry
 * keeps every combination collapsed into one tab chip.
 */

/**
 * The tabs in display order. Connections is every sign-in and credential as rows of one table;
 * Environment is the env files a project reads and their variables. The hub reads no env file,
 * so it has the first only.
 */
export function credentialsTabs(hubOnly: boolean): CredentialsSubview[] {
  return hubOnly ? [CredentialsSubview.CONNECTIONS] : [CredentialsSubview.CONNECTIONS, CredentialsSubview.ENVIRONMENT];
}

export function credentialsPointer(tab: CredentialsSubview, projectId?: string, entry?: string): string {
  if (!projectId) return tab;
  return entry ? `${tab}/${projectId}/${encodeURIComponent(entry)}` : `${tab}/${projectId}`;
}

export function parseCredentialsPointer(
  pointer?: string,
  /** Where an absent or unknown tab lands — the caller's leading tab. */
  fallback: CredentialsSubview = CredentialsSubview.CONNECTIONS,
): {
  tab: CredentialsSubview;
  projectId?: string;
  /** The selected credential's typeid; absent with no project segment. */
  entry?: string;
} {
  const [rawTab, projectId, rawEntry] = (pointer ?? '').split('/').filter(Boolean);
  // A retired subview (`api-keys`) resolves to the fallback like any unknown segment — the project
  // segment survives either way. `RETIRED_DOCK_VIEWS` owns the forwarding of persisted tabs.
  const live = rawTab === CredentialsSubview.CONNECTIONS || rawTab === CredentialsSubview.ENVIRONMENT;
  const tab = live ? (rawTab as CredentialsSubview) : fallback;
  let entry: string | undefined;
  try {
    entry = rawEntry ? decodeURIComponent(rawEntry) : undefined;
  } catch {
    entry = undefined; // a mangled segment selects nothing, never an error page
  }
  return { tab, projectId: projectId || undefined, entry: projectId ? entry : undefined };
}
