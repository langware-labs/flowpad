import { useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router';
import { secretApprovalGate } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';

/**
 * Bridge page for the deep-link auth flow when keychain access has not yet
 * been approved. The Electron-loaded `/auth/login_callback` redirects here
 * (preserving `flowpad-api-key` + `next`) so we can provision keychain access
 * (via secretApprovalGate.request) before the OS keychain prompt fires from
 * `_finalize_login`. On success, we re-invoke the original callback and let
 * the server finalize the login.
 */
const KeychainApproval = () => {
  const [params] = useSearchParams();
  const { t } = useLingui();
  const apiKey = params.get('flowpad-api-key') ?? '';
  const [state, setState] = useState<'requesting' | 'canceled'>('requesting');
  const requestedRef = useRef(false);

  const requestApproval = useCallback(() => {
    setState('requesting');
    void secretApprovalGate.request().then((approved) => {
      if (approved) {
        // Everything the callback was first called with, its proof of who started the sign-in included.
        window.location.href = `/auth/login_callback?${params.toString()}`;
      } else {
        setState('canceled');
      }
    });
  }, [params]);

  useEffect(() => {
    if (requestedRef.current) return;
    requestedRef.current = true;
    if (!apiKey) {
      setState('canceled');
      return;
    }
    requestApproval();
  }, [apiKey, requestApproval]);

  return (
    <div className="flex min-h-screen items-center justify-center bg-gray-100 p-6">
      <div className="max-w-md text-center">
        {state === 'requesting' ? (
          <>
            <div className="mx-auto mb-4 h-12 w-12 animate-spin rounded-full border-b-2 border-ring" />
            <p className="text-gray-700"><Trans>Waiting for keychain approval…</Trans></p>
          </>
        ) : (
          <>
            <h1 className="mb-3 text-2xl font-semibold"><Trans>Login canceled</Trans></h1>
            <p className="mb-6 text-gray-600">
              {apiKey
                ? t`Keychain access is required to finish signing in to Flowpad.`
                : t`Missing API key — please retry the deep link from the source page.`}
            </p>
            {apiKey && (
              <button
                onClick={requestApproval}
                className="rounded-md bg-primary px-4 py-2 text-primary-foreground hover:opacity-90"
              >
                <Trans>Try again</Trans>
              </button>
            )}
          </>
        )}
      </div>
    </div>
  );
};

export default KeychainApproval;
