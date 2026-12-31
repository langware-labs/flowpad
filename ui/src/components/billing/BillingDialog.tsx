/**
 * Confirms one billing action: says what it will do and cost, emails a code for exactly that, and does it with the
 * typed code. A change is priced by Stripe first; no code is sent for one that cannot be made.
 */
import { subscriptionService, type BillingAction, type PlanChangePreview, type PlanPrice, type PlanState } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2 } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';

import { Button } from '@src/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@src/components/ui/dialog';
import { Input } from '@src/components/ui/input';
import { Label } from '@src/components/ui/label';
import { errorMessage, errorStatus } from '@src/lib/error-message';

import { stripeTab, usePlanFormat } from './plan-format';

const CODE_LENGTH = 6;

/** What came of it: a Stripe page, opened in its own tab, a payment the bank stopped, or simply done. */
export type BillingOutcome = { open: string } | { pay: string } | 'done';

async function perform(orgId: string, ask: BillingAction, code: string): Promise<BillingOutcome> {
  switch (ask.action) {
    case 'checkout': {
      const { plan, interval, currency, payer } = ask;
      const url = await subscriptionService.checkout(orgId, { plan, interval, currency, payer }, code);
      return url ? { open: url } : 'done';
    }
    case 'portal':
      return { open: await subscriptionService.portal(orgId, code) };
    case 'change': {
      const choice = { plan: ask.plan, interval: ask.interval };
      const pay = await subscriptionService.change(orgId, choice, code, ask.organization);
      return pay ? { pay } : 'done';
    }
    case 'cancel':
      await subscriptionService.cancel(orgId, code, ask.organization);
      return 'done';
    case 'resume':
      await subscriptionService.resume(orgId, code, ask.organization);
      return 'done';
  }
}

export function BillingDialog({
  orgId,
  ask,
  current,
  prices,
  organizationName,
  payerName,
  onClose,
  onDone,
}: {
  orgId: string;
  ask: BillingAction;
  current: PlanState;
  prices: PlanPrice[];
  /** The organization the plan is for, when it is not the one whose tab this is. */
  organizationName?: string;
  /** The organization whose saved card is charged for a purchase. */
  payerName?: string;
  onClose: () => void;
  onDone: (outcome: BillingOutcome) => void;
}) {
  const { t } = useLingui();
  const { plans, intervals } = usePlanFormat();
  const [preview, setPreview] = useState<PlanChangePreview | null>(null);
  const [blocked, setBlocked] = useState('');
  const [code, setCode] = useState('');
  const [sending, setSending] = useState(false);
  // Whether any code went out: a later one that fails leaves the earlier one good.
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const [codeSpent, setCodeSpent] = useState(false);
  const started = useRef(false);
  const ready = ask.action !== 'change' || !!preview;

  const send = async () => {
    setSending(true);
    setFailure('');
    setCodeSpent(false);
    setCode('');
    try {
      await subscriptionService.sendCode(orgId, ask);
      setSent(true);
    } catch (e) {
      setFailure(errorMessage(e, t`The code could not be sent.`));
    } finally {
      setSending(false);
    }
  };

  const start = async () => {
    if (ask.action === 'change') {
      try {
        const choice = { plan: ask.plan, interval: ask.interval };
        setPreview(await subscriptionService.preview(orgId, choice, ask.organization));
      } catch (e) {
        setBlocked(errorMessage(e, t`Could not work out the price of this change.`));
        return;
      }
    }
    await send();
  };

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    void start();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per opening
  }, []);

  const submit = async () => {
    setBusy(true);
    setFailure('');
    const tab = (ask.action === 'checkout' && !ask.payer) || ask.action === 'portal' ? stripeTab() : null;
    try {
      const outcome = await perform(orgId, ask, code);
      if (typeof outcome === 'object' && 'open' in outcome) tab?.go(outcome.open);
      onDone(outcome);
    } catch (e) {
      tab?.drop();
      setFailure(errorMessage(e, t`That did not work.`));
      // A code works once, and is used up before Stripe is asked: after these answers it is gone.
      if (errorStatus(e) >= 500 || errorStatus(e) === 409) {
        setCodeSpent(true);
        setCode('');
      }
      setBusy(false);
    }
  };

  const planName = 'plan' in ask ? plans[ask.plan] : plans[current.plan];
  const intervalName = 'plan' in ask ? intervals[ask.interval] : '';
  const titles: Record<BillingAction['action'], React.ReactNode> = {
    checkout: (
      <Trans>
        Buy {planName} ({intervalName})
      </Trans>
    ),
    change: (
      <Trans>
        Change to {planName} ({intervalName})
      </Trans>
    ),
    cancel: <Trans>Cancel plan</Trans>,
    resume: <Trans>Keep {planName}</Trans>,
    portal: <Trans>Replace card</Trans>,
  };
  const verbs: Record<BillingAction['action'], React.ReactNode> = {
    checkout:
      'payer' in ask && ask.payer ? <Trans>Pay and start {planName}</Trans> : <Trans>Continue to payment</Trans>,
    change: preview?.starts_at ? <Trans>Change plan</Trans> : <Trans>Pay and change plan</Trans>,
    cancel: <Trans>Cancel plan</Trans>,
    resume: <Trans>Keep {planName}</Trans>,
    portal: <Trans>Continue to the card page</Trans>,
  };

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="max-w-sm" data-testid="billing-dialog">
        <DialogHeader>
          <DialogTitle>{titles[ask.action]}</DialogTitle>
          <DialogDescription asChild>
            <div data-testid="billing-summary">
              {organizationName && <p className="font-medium text-foreground">{organizationName}</p>}
              <Summary {...{ ask, current, prices, payerName, preview, blocked }} />
            </div>
          </DialogDescription>
        </DialogHeader>
        {ready && (
          <form
            className="flex flex-col gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (code.length === CODE_LENGTH && !busy) void submit();
            }}
          >
            {sent && (
              <>
                <p className="text-sm text-muted-foreground">
                  <Trans>To check it is you, we emailed you a 6-digit code.</Trans>
                </p>
                <Label htmlFor="billing-code">
                  <Trans>Code from the email</Trans>
                </Label>
                <Input
                  id="billing-code"
                  value={code}
                  onChange={(e) => setCode(e.target.value.replace(/\D/g, '').slice(0, CODE_LENGTH))}
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  autoFocus
                  disabled={busy}
                  aria-invalid={!!failure || undefined}
                  data-testid="billing-code-input"
                />
              </>
            )}
            {failure && (
              <p className="text-xs text-destructive" role="alert" data-testid="billing-code-error">
                {failure}
                {codeSpent && (
                  <>
                    {' '}
                    <Trans>To try again, send a new code.</Trans>
                  </>
                )}
              </p>
            )}
            <Button
              type="button"
              variant="link"
              className="h-auto w-fit px-0 text-xs"
              onClick={() => void send()}
              disabled={sending || busy}
              data-testid="billing-code-resend"
            >
              {sending ? <Trans>Sending the code…</Trans> : <Trans>Send a new code</Trans>}
            </Button>
            <DialogFooter>
              <Button
                type="submit"
                variant={ask.action === 'cancel' ? 'destructive' : 'default'}
                disabled={busy || !sent || code.length !== CODE_LENGTH}
                data-testid="billing-code-submit"
              >
                {busy && <Loader2 className="h-4 w-4 animate-spin" />}
                {verbs[ask.action]}
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** What pressing the button will do, and what it costs. */
function Summary({
  ask,
  current,
  prices,
  payerName,
  preview,
  blocked,
}: {
  ask: BillingAction;
  current: PlanState;
  prices: PlanPrice[];
  payerName?: string;
  preview: PlanChangePreview | null;
  blocked: string;
}) {
  const { plans, day, money, priceOf } = usePlanFormat();
  const planName = plans[current.plan];
  if (blocked) {
    return (
      <p className="text-destructive" role="alert" data-testid="billing-blocked">
        {blocked}
      </p>
    );
  }
  switch (ask.action) {
    case 'checkout': {
      const price = priceOf(prices, ask.plan, ask.interval, ask.currency);
      return (
        <>
          {price && <p>{price}</p>}
          {ask.payer && (
            <p>
              <Trans>Charged today to the saved card of {payerName}, and again at every renewal.</Trans>
            </p>
          )}
        </>
      );
    }
    case 'change': {
      if (!preview) {
        return (
          <span className="inline-flex items-center gap-2" role="status">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            <Trans>Working out the price…</Trans>
          </span>
        );
      }
      const price = priceOf(prices, ask.plan, ask.interval, preview.currency);
      return (
        <>
          {preview.starts_at ? (
            <p>
              <Trans>
                Nothing to pay today. You stay on {planName} until {day(preview.starts_at)}, then the plan changes.
              </Trans>
            </p>
          ) : (
            <p className="font-medium text-foreground">
              <Trans>Due today: {money(preview.amount_due, preview.currency)}</Trans>
            </p>
          )}
          {price && (
            <p>
              <Trans>After that: {price}</Trans>
            </p>
          )}
        </>
      );
    }
    case 'cancel':
      return (
        <p>
          {current.renews_at ? (
            <Trans>
              You keep {planName} until {day(current.renews_at)}. After that the organization is on the free plan.
            </Trans>
          ) : (
            <Trans>The plan ends with the paid period. After that the organization is on the free plan.</Trans>
          )}
        </p>
      );
    case 'resume':
      return (
        <p>
          <Trans>The plan goes on as it is, and renews as usual.</Trans>
        </p>
      );
    case 'portal':
      return (
        <p>
          <Trans>The new card is entered on Stripe's page.</Trans>
        </p>
      );
  }
}
