import { Trans } from '@lingui/react/macro';
import { dataContext } from '@sdk';
import { decidePage, useAskedPage } from './asked-pages';
import { PageAllowCard } from './PageAllowCard';

/** The origin of a page on this computer that Flowpad does not serve itself: the only pages that ask. */
export function askingOrigin(url: string | null | undefined): string | null {
  const page = url && URL.canParse(url) ? new URL(url) : null;
  const local = page && /^https?:$/.test(page.protocol) && ['localhost', '127.0.0.1'].includes(page.hostname);
  return local && page.origin !== window.location.origin ? page.origin : null;
}

/**
 * Over the frame that shows `url`: when that page asks to use Flowpad, its question, where the person is looking. The
 * page underneath waits for the answer by itself, and opens again with its key. See `asked-pages`.
 */
export function PageAccessCard({ url }: { url: string | null | undefined }) {
  const origin = askingOrigin(url);
  return origin && dataContext.caps.localFiles ? <RequestOf origin={origin} /> : null;
}

function RequestOf({ origin }: { origin: string }) {
  const request = useAskedPage(origin);
  if (!request) return null;
  const address = origin.replace(/^https?:\/\//, '');
  return (
    <div className="absolute inset-0 z-10 overflow-auto bg-background" data-testid="page-access-card">
      <PageAllowCard
        key={request.id}
        title={<Trans>Allow “{request.app || address}” to use Flowpad?</Trans>}
        onAllow={() => decidePage(request.id, 'approve')}
        onDeny={() => decidePage(request.id, 'reject')}
      >
        <p>
          <Trans>
            It can then do anything you can do here, including running commands on this computer. Allow it only if you
            trust it.
          </Trans>
        </p>
        <p>
          {request.lasts === 'restart' ? (
            <Trans>This lasts until Flowpad restarts.</Trans>
          ) : request.folder ? (
            <Trans>
              Flowpad remembers your answer for every program that runs from{' '}
              <code className="[overflow-wrap:anywhere]" dir="ltr">
                {request.folder}
              </code>
              , until you remove it in App access.
            </Trans>
          ) : (
            <Trans>It runs at {address}. Flowpad remembers your answer until you remove it in App access.</Trans>
          )}
        </p>
      </PageAllowCard>
    </div>
  );
}
