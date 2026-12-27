import { type ReactNode, type RefObject, useCallback, useEffect, useRef, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { AppWindow } from 'lucide-react';
import { isValidEntityId } from '@sdk';
import apiClient from '@sdk/client';
import { Button } from '@src/components/ui/button';
import { ErrorLine } from '@src/components/assets/editor/diagnosis-request/ErrorLine';
import { errorMessage, errorStatus } from '@src/lib/error-message';

/** The kind of the value the message carries (`flow_sdk/schema/data_spec/page_state_spec.py`). */
export const PAGE_ACCESS_REQUEST = 'page.access_request';
/** How long the card must be in plain view before Approve answers a click. */
const IN_VIEW_MS = 1000;
const FULL_VIEW = 0.95;

interface PageAccessRequest {
  id: string;
  origin: string;
  path: string;
  status: 'open' | 'approved' | 'rejected' | 'expired' | 'removed';
}
/** `closed`: the server knows no such request (it restarted, or the message made it up). `elsewhere`: this window
 *  is itself a page that was let in, and only Flowpad's own answers. */
type Live = PageAccessRequest | 'closed' | 'elsewhere' | null;

/**
 * A page Flowpad did not open asks to use it: Approve / Reject, then Remove access. The message only names the
 * request (its id); who asks and where it stands is read from the server, so an old or made-up message offers nothing.
 */
export function PageAccessCard({ value, fallback }: { value: unknown; fallback: ReactNode }) {
  const { t } = useLingui();
  const named = (value as { id?: unknown } | null)?.id;
  const id = typeof named === 'string' ? named : '';
  const [live, setLive] = useState<Live>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const card = useRef<HTMLDivElement>(null);

  const run = useCallback(
    async (decision?: 'approve' | 'reject' | 'remove') => {
      if (!isValidEntityId(id)) return setLive('closed'); // it becomes part of an address
      const path = `/api/v1/page-access/${id}`;
      setBusy(!!decision);
      try {
        setLive(await (decision ? apiClient.post(path, { decision }) : apiClient.get(path)));
        setError(null);
      } catch (err) {
        if (errorStatus(err) === 404) setLive('closed');
        else if (errorStatus(err) === 403) setLive('elsewhere');
        else if (decision) setError(errorMessage(err, t`Could not answer the request.`));
      } finally {
        setBusy(false);
      }
    },
    [id, t],
  );
  useEffect(() => void run(), [run]);
  const request = typeof live === 'object' ? live : null;
  const status = request?.status;
  // While it can still change, read it again when the person comes back: it may have been answered, or closed.
  const settled = live !== null && status !== 'open' && status !== 'approved';
  useEffect(() => {
    if (settled) return;
    const read = () => void run();
    window.addEventListener('focus', read);
    return () => window.removeEventListener('focus', read);
  }, [run, settled]);

  const who = request && <strong>{request.origin.replace(/^http:\/\//, '')}</strong>;
  const says = () => {
    if (live === null) return fallback;
    if (live === 'closed')
      return (
        <>
          {fallback}. <Trans>This request is no longer open.</Trans>
        </>
      );
    if (live === 'elsewhere')
      return (
        <>
          {fallback}. <Trans>Answer it in Flowpad itself.</Trans>
        </>
      );
    switch (live.status) {
      case 'open':
        return (
          <Trans>
            {who} asks to use Flowpad. If you approve, it can do anything you can do here, including running commands on
            this computer.
          </Trans>
        );
      case 'approved':
        return <Trans>{who} can use Flowpad until Flowpad restarts.</Trans>;
      case 'rejected':
        return <Trans>You rejected the request of {who} to use Flowpad.</Trans>;
      case 'removed':
        return <Trans>{who} can no longer use Flowpad.</Trans>;
      case 'expired':
        return <Trans>{who} asked to use Flowpad and nobody answered in time.</Trans>;
    }
  };

  return (
    <div
      ref={card}
      className="mt-1 flex max-w-xl flex-col gap-2 rounded-md border px-3 py-2 text-sm"
      data-testid="page-access-card"
    >
      <div className="flex items-start gap-2">
        <AppWindow className="mt-0.5 h-4 w-4 shrink-0" />
        <p>{says()}</p>
      </div>
      {request?.path && (
        <p
          className="truncate font-mono text-xs text-muted-foreground"
          dir="ltr"
          title={request.path}
          data-testid="page-access-path"
        >
          {request.path}
        </p>
      )}
      {error && (
        <div role="alert">
          <ErrorLine error={error} />
        </div>
      )}
      {status === 'open' && (
        <div className="flex gap-2">
          <ApproveButton card={card} busy={busy} onApprove={() => void run('approve')} />
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => void run('reject')}
            data-testid="page-access-reject"
          >
            <Trans>Reject</Trans>
          </Button>
        </div>
      )}
      {status === 'approved' && (
        <div>
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => void run('remove')}
            data-testid="page-access-remove"
          >
            <Trans>Remove access</Trans>
          </Button>
        </div>
      )}
    </div>
  );
}

/** Approve, which takes a click once the card, with who asks, was in plain view. Before that a click only brings the
 *  card there. */
function ApproveButton(props: { card: RefObject<HTMLElement | null>; busy: boolean; onApprove: () => void }) {
  const { t } = useLingui();
  const inView = useInPlainView(props.card);
  return (
    <span
      title={inView ? undefined : t`Show the whole request to approve it`}
      onClick={() => !inView && props.card.current?.scrollIntoView({ block: 'center' })}
    >
      <Button size="sm" disabled={props.busy || !inView} onClick={props.onApprove} data-testid="page-access-approve">
        <Trans>Approve</Trans>
      </Button>
    </span>
  );
}

/** Whether the element has been in full view, in the window the person is working in, for `IN_VIEW_MS`. A page can
 *  place this window under a click meant for something else; that click lands before the time is up. */
function useInPlainView(element: RefObject<HTMLElement | null>): boolean {
  const [settled, setSettled] = useState(false);
  useEffect(() => {
    if (!element.current) return;
    let shown = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const look = () => {
      clearTimeout(timer);
      setSettled(false);
      if (shown && document.hasFocus()) timer = setTimeout(() => setSettled(true), IN_VIEW_MS);
    };
    const seen = new IntersectionObserver(
      (reports) => {
        shown = reports[reports.length - 1].intersectionRatio >= FULL_VIEW; // the newest is last
        look();
      },
      { threshold: FULL_VIEW },
    );
    seen.observe(element.current);
    window.addEventListener('focus', look);
    window.addEventListener('blur', look);
    return () => {
      clearTimeout(timer);
      seen.disconnect();
      window.removeEventListener('focus', look);
      window.removeEventListener('blur', look);
    };
  }, [element]);
  return settled;
}
