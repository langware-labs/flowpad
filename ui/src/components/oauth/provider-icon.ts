import type { OAuthProvider } from '@sdk';
import { getIconPacks, resolveIcon } from '@sdk/icons';
import { flowIconComponent } from '@sdk/react/FlowIcon';
import { KeyRound } from 'lucide-react';

/** The ref a brand answers to: its own name if the packs know it, else whatever
 *  the backend published.
 *
 *  The provider's NAME first — going straight to the published icon is what put
 *  a generic key on the Google tile and a theme-blind octocat on GitHub's. The
 *  packs carry those brands under their own names, so asking by name is both
 *  the override and the fix.
 */
export function brandRef(name: string, published?: string): string | undefined {
  return resolveIcon(name, getIconPacks()).kind !== 'none' ? name : published;
}

/** A provider's mark, wherever a person is asked to sign in to it. */
export function providerIcon(provider: Pick<OAuthProvider, 'name' | 'icon'>) {
  const ref = brandRef(provider.name, provider.icon);
  return ref ? flowIconComponent(ref) : KeyRound;
}
