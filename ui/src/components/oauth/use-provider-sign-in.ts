import { useId, useState } from 'react';
import { OAuthStatus, oauthService } from '@sdk';
import { useOAuthFlowComplete } from '@sdk/react/hooks';

/**
 * Sign in to `provider` in this browser, the one way every setup screen does it: `signIn` starts the connect,
 * `connecting` holds until the flow completes, then `onGranted` (the grant landed) or `onNotFinished` (denied,
 * cancelled, failed). A connect that cannot even start calls `onError`. `cancel` stops waiting, so the person
 * can start the sign-in again; a grant that still lands is taken as usual.
 *
 * Only the sign-in this screen started is its own: the provider's other sign-ins (Drive beside Gmail) finish
 * under the same provider name. `listen`: a screen waiting on a sign-in also takes a grant made elsewhere, when
 * it is for the same scope group.
 */
export function useProviderSignIn(
  provider: string,
  {
    onGranted,
    onNotFinished,
    onError,
    listen,
    source,
    group,
    account,
    scopes,
    reauthorize,
  }: {
    onGranted: () => void;
    onNotFinished?: () => void;
    onError: (e: unknown) => void;
    listen?: boolean;
    /** The data source this sign-in is for: the backend asks for its scope group and what it needs. */
    source?: string;
    /** The provider's scope group to sign in to (`gmail`), when the caller knows it without a source. */
    group?: string;
    /** Which of the person's accounts there, when several are signed in. */
    account?: string;
    /** Ask the provider again even though a grant is held: it refused that one. */
    reauthorize?: boolean;
    /** What the grant must cover, when the caller knows it without a source: a held one that lacks any is asked again. */
    scopes?: string[];
  },
) {
  const requester = useId();
  const [connecting, setConnecting] = useState(false);
  const signIn = async () => {
    if (!provider) return;
    setConnecting(true);
    try {
      await oauthService.connect(provider, undefined, undefined, {
        requester,
        ...(source ? { source } : {}),
        ...(group ? { group } : {}),
        ...(account ? { account } : {}),
        ...(reauthorize ? { reauthorize } : {}),
        ...(scopes?.length ? { scopes } : {}),
      });
    } catch (e: unknown) {
      setConnecting(false);
      onError(e);
    }
  };
  useOAuthFlowComplete(
    provider,
    (msg) => {
      const sameGrant = msg.status === OAuthStatus.SUCCESS && (msg.group ?? '') === (group ?? '');
      if (msg.requester !== requester && !(listen && sameGrant)) return;
      setConnecting(false);
      if (msg.status === OAuthStatus.SUCCESS) onGranted();
      else onNotFinished?.();
    },
    listen ?? connecting,
  );
  return { connecting, signIn, cancel: () => setConnecting(false) };
}
