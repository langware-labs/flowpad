/**
 * One organization's plan: what it is and costs, when it renews or ends, and the buttons to buy, change, cancel and
 * take that back. `organization` is set for a plan that `orgId` pays for on behalf of another organization.
 */
import {
  type BillingAction,
  type BillingCurrency,
  type OrgRef,
  type OrgSubscription,
  type PaidPlan,
  type PlanInterval,
  type PlanState,
} from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { useQueryClient } from '@tanstack/react-query';
import { Loader2 } from 'lucide-react';
import { useState } from 'react';

import { Button } from '@src/components/ui/button';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@src/components/ui/select';
import { openExternal } from '@src/lib/open-external';

import { BillingDialog, type BillingOutcome } from './BillingDialog';
import { useOpenBilling, usePlanFormat } from './plan-format';

const NEW_CARD = 'new';

export function PlanManager({
  orgId,
  data,
  organization,
  waiting = false,
  onLeave,
}: {
  orgId: string;
  /** The organization whose tab this is: its rights, the prices and who can pay. */
  data: OrgSubscription;
  organization?: OrgRef & PlanState;
  /** A payment was just made and the plan is not there yet. */
  waiting?: boolean;
  /** Something changes outside this page: from now on Stripe itself is read. */
  onLeave: () => void;
}) {
  const { t } = useLingui();
  const { plans, intervals, day, priceOf } = usePlanFormat();
  const queryClient = useQueryClient();
  const openBilling = useOpenBilling();
  const [choosing, setChoosing] = useState(false);
  const [chosenInterval, chooseInterval] = useState<PlanInterval | null>(null);
  const [chosenCurrency, chooseCurrency] = useState<BillingCurrency>('usd');
  const [chosenPayer, choosePayer] = useState(NEW_CARD);
  const [asking, setAsking] = useState<BillingAction | null>(null);
  const [openedUrl, setOpenedUrl] = useState<string | null>(null);
  // A change the bank stopped: the page to approve or pay it on.
  const [stopped, setStopped] = useState<{ url: string; plan: PaidPlan; interval: PlanInterval } | null>(null);

  const state: PlanState = organization ?? data;
  const { payer } = data;
  const target = organization ? { organization: organization.id } : {};
  const unpaid = state.has_subscription && !['active', 'trialing'].includes(state.status);
  const canBuy = data.can_manage && data.purchases_enabled && !state.has_subscription && !waiting;
  const planned = !!state.ends_at || !!state.next_plan;
  const canChange = data.can_manage && state.has_subscription && !planned && !unpaid;
  const canCancel = data.can_manage && state.has_subscription && !planned;
  const paysHere = !organization && (state.has_subscription || data.pays_for.length > 0);
  const interval = chosenInterval ?? (state.interval || 'monthly');
  // A plan keeps the currency it was bought in.
  const currency = state.has_subscription ? state.currency || 'usd' : chosenCurrency;
  const currencies = (['usd', 'ils'] as const).filter((c) => data.prices.some((p) => p.currency === c));
  const currentPrice = priceOf(data.prices, state.plan, state.interval, state.currency);
  const planName = plans[state.plan];
  const nextName = state.next_plan ? plans[state.next_plan] : '';
  const nextInterval = state.next_interval ? intervals[state.next_interval] : '';
  const payerId = data.payers.some((p) => p.id === chosenPayer) ? chosenPayer : undefined;

  const finished = (outcome: BillingOutcome) => {
    onLeave();
    setOpenedUrl(
      asking?.action === 'checkout' && typeof outcome === 'object' && 'open' in outcome ? outcome.open : null,
    );
    setStopped(
      asking?.action === 'change' && typeof outcome === 'object' && 'pay' in outcome
        ? { url: outcome.pay, plan: asking.plan, interval: asking.interval }
        : null,
    );
    setAsking(null);
    setChoosing(false);
    chooseInterval(null);
    void queryClient.invalidateQueries({ queryKey: ['subscription'] });
  };

  return (
    <div className="flex flex-col gap-3" data-testid={organization ? `plan-of-${organization.id}` : 'plan-own'}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <p className="font-medium" data-testid="plan-name">
            {organization ? organization.name || organization.id : planName}
            {organization && <span className="font-normal text-muted-foreground"> · {planName}</span>}
            {state.interval && (
              <span className="font-normal text-muted-foreground"> · {intervals[state.interval]}</span>
            )}
            {currentPrice && <span className="font-normal text-muted-foreground"> · {currentPrice}</span>}
          </p>
          <div className="text-muted-foreground" data-testid="plan-detail">
            {waiting && (
              <span className="inline-flex items-center gap-2" role="status">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                <Trans>Confirming your payment…</Trans>
              </span>
            )}
            {unpaid && (
              <p className="text-destructive" role="alert" data-testid="plan-unpaid">
                {payer ? (
                  <Trans>The last payment did not go through.</Trans>
                ) : (
                  <Trans>The last payment did not go through. Pay the open invoice, or replace the card.</Trans>
                )}
              </p>
            )}
            {state.has_subscription && state.ends_at && <Trans>Ends on {day(state.ends_at)}</Trans>}
            {state.next_plan && state.renews_at && (
              <Trans>
                Changes to {nextName} ({nextInterval}) on {day(state.renews_at)}
              </Trans>
            )}
            {!state.next_plan && !unpaid && state.renews_at && <Trans>Renews on {day(state.renews_at)}</Trans>}
            {payer ? (
              <p data-testid="plan-payer">
                <Trans>Paid by {payer.name}. Its owners manage this plan.</Trans>
              </p>
            ) : (
              !data.can_manage && (
                <p>
                  <Trans>Only an owner can change the plan.</Trans>
                </p>
              )
            )}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {payer?.is_mine && (
            <Button size="sm" variant="outline" onClick={() => openBilling(payer.id)} data-testid="plan-open-payer">
              <Trans>Manage in {payer.name}</Trans>
            </Button>
          )}
          {data.can_manage && state.has_subscription && planned && (
            <Button size="sm" onClick={() => setAsking({ action: 'resume', ...target })} data-testid="plan-keep">
              <Trans>Keep {planName}</Trans>
            </Button>
          )}
          {canCancel && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setAsking({ action: 'cancel', ...target })}
              data-testid="plan-cancel"
            >
              <Trans>Cancel plan</Trans>
            </Button>
          )}
          {data.can_manage && paysHere && (
            <Button size="sm" variant="ghost" onClick={() => setAsking({ action: 'portal' })} data-testid="plan-card">
              <Trans>Replace card</Trans>
            </Button>
          )}
          {canChange && (
            <Button
              size="sm"
              variant="outline"
              aria-expanded={choosing}
              onClick={() => setChoosing(!choosing)}
              data-testid="plan-change"
            >
              <Trans>Change plan</Trans>
            </Button>
          )}
          {canBuy && (
            <Button
              size="sm"
              aria-expanded={choosing}
              onClick={() => setChoosing(!choosing)}
              data-testid="plan-upgrade"
            >
              <Trans>Upgrade</Trans>
            </Button>
          )}
        </div>
      </div>

      {stopped && (stopped.plan !== state.plan || stopped.interval !== state.interval) && (
        <div className="flex flex-wrap items-center justify-between gap-3" role="alert" data-testid="plan-pay">
          <p className="text-destructive">
            <Trans>Your bank did not approve the payment. The plan changes once you pay on Stripe's page.</Trans>
          </p>
          <Button
            size="sm"
            onClick={() => {
              onLeave();
              openExternal(stopped.url);
            }}
          >
            <Trans>Continue to payment</Trans>
          </Button>
        </div>
      )}

      {(canBuy || canChange) && choosing && (
        <div className="flex flex-col gap-3 border-t border-border pt-3" data-testid="plan-choices">
          <div className="flex flex-wrap gap-3">
            <SegmentedControl<PlanInterval>
              options={[
                ['monthly', intervals.monthly],
                ['yearly', intervals.yearly],
              ]}
              value={interval}
              onChange={chooseInterval}
              testId="plan-interval"
              ariaLabel={t`How often to pay`}
              className="w-fit"
            />
            {canBuy && currencies.length > 1 && (
              <SegmentedControl<BillingCurrency>
                options={[
                  ['usd', '$ USD'],
                  ['ils', '₪ ILS'],
                ]}
                value={currency}
                onChange={chooseCurrency}
                testId="plan-currency"
                ariaLabel={t`Currency`}
                className="w-fit"
              />
            )}
          </div>
          {canBuy && data.payers.length > 0 && (
            <label className="flex flex-wrap items-center gap-2">
              <Trans>Pay with</Trans>
              <Select value={payerId ?? NEW_CARD} onValueChange={choosePayer}>
                <SelectTrigger className="h-8 w-fit min-w-48" aria-label={t`Pay with`} data-testid="plan-payers">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NEW_CARD}>{t`A new card`}</SelectItem>
                  {data.payers.map((p) => (
                    <SelectItem key={p.id} value={p.id} data-testid={`plan-payer-${p.id}`}>
                      {t`The card of ${p.name || p.id}`}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </label>
          )}
          <div className="grid gap-3 sm:grid-cols-2">
            {(['starter', 'team'] as PaidPlan[]).map((plan) => {
              const isCurrent = state.has_subscription && plan === state.plan && interval === state.interval;
              return (
                <div key={plan} className="flex flex-col gap-2 rounded-md border border-border p-3">
                  <p className="font-medium">{plans[plan]}</p>
                  <p className="text-muted-foreground" data-testid={`plan-price-${plan}`}>
                    {priceOf(data.prices, plan, interval, currency)}
                  </p>
                  <Button
                    size="sm"
                    variant="outline"
                    className="w-fit"
                    disabled={isCurrent}
                    onClick={() =>
                      setAsking(
                        canChange
                          ? { action: 'change', plan, interval, ...target }
                          : { action: 'checkout', plan, interval, currency, payer: payerId },
                      )
                    }
                    data-testid={`plan-choose-${plan}`}
                  >
                    {isCurrent ? <Trans>Current plan</Trans> : <Trans>Choose {plans[plan]}</Trans>}
                  </Button>
                </div>
              );
            })}
          </div>
          <p className="text-xs text-muted-foreground">
            {canChange ? (
              <Trans>You see what is due today before you confirm.</Trans>
            ) : data.prices.length === 0 && !payerId ? (
              <Trans>You see the price on the next page, before you pay.</Trans>
            ) : null}
          </p>
        </div>
      )}

      {openedUrl && !state.has_subscription && (
        <p className="text-xs text-muted-foreground" data-testid="plan-opened">
          <Trans>Continue on the payment page.</Trans>{' '}
          <button type="button" className="underline" onClick={() => openExternal(openedUrl)}>
            <Trans>Open it again</Trans>
          </button>
        </p>
      )}

      {asking && (
        <BillingDialog
          orgId={orgId}
          ask={asking}
          current={state}
          prices={data.prices}
          organizationName={organization?.name}
          payerName={data.payers.find((p) => p.id === payerId)?.name}
          onClose={() => setAsking(null)}
          onDone={finished}
        />
      )}
    </div>
  );
}
