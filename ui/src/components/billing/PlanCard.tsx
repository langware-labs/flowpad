/**
 * The organization's plan on its Billing tab, the plans it pays for on behalf of other organizations, and the invoices.
 *
 * Cards are typed only on Stripe's pages. Each action takes a code emailed to the owner, so that a machine holding
 * the owner's session cannot do it alone.
 */
import { subscriptionService, type OrgSubscription } from '@sdk';
import { Trans } from '@lingui/react/macro';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';

import { Button } from '@src/components/ui/button';
import { errorStatus } from '@src/lib/error-message';

import { InvoiceList } from './InvoiceList';
import { PlanManager } from './PlanManager';

const CONFIRM_EVERY_MS = 3_000;
const CONFIRM_FOR_MS = 60_000;

export function PlanCard({ orgId, justPaid = false }: { orgId: string; justPaid?: boolean }) {
  // Someone who has been to a Stripe page may have changed the plan there: from then on, read Stripe itself.
  const away = useRef(justPaid);
  const [confirming, setConfirming] = useState(justPaid);

  const { data, error, isLoading, isFetching, refetch } = useQuery<OrgSubscription>({
    queryKey: ['subscription', orgId],
    queryFn: () => subscriptionService.get(orgId, away.current),
    refetchOnWindowFocus: 'always',
    refetchInterval: (query) => (confirming && !query.state.data?.has_subscription ? CONFIRM_EVERY_MS : false),
    retry: false,
  });

  useEffect(() => {
    if (!confirming) return;
    const timer = window.setTimeout(() => setConfirming(false), CONFIRM_FOR_MS);
    return () => window.clearTimeout(timer);
  }, [confirming]);

  if (isLoading) return null;
  if (!data) {
    // A refusal (or a hub without plans) is not this person's news; a failure to read is.
    const status = errorStatus(error);
    if (status >= 400 && status < 500) return null;
    return (
      <Section>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-destructive" role="alert" data-testid="plan-error">
            <Trans>Could not read the plan.</Trans>
          </p>
          <Button size="sm" variant="outline" disabled={isFetching} onClick={() => void refetch()}>
            <Trans>Try again</Trans>
          </Button>
        </div>
      </Section>
    );
  }
  if (!data.purchases_enabled && !data.has_billing && !data.has_subscription) return null;

  const onLeave = () => {
    away.current = true;
  };

  return (
    <Section>
      <PlanManager orgId={orgId} data={data} waiting={confirming && !data.has_subscription} onLeave={onLeave} />
      {data.pays_for.length > 0 && (
        <div className="flex flex-col gap-3 border-t border-border pt-3" data-testid="plan-pays-for">
          <p className="text-muted-foreground">
            <Trans>Also pays for</Trans>
          </p>
          {data.pays_for.map((other) => (
            <PlanManager key={other.id} orgId={orgId} data={data} organization={other} onLeave={onLeave} />
          ))}
        </div>
      )}
      {data.can_manage && data.has_billing && <InvoiceList orgId={orgId} onLeave={onLeave} />}
    </Section>
  );
}

function Section({ children }: { children: React.ReactNode }) {
  return (
    <section className="mb-5 rounded-lg border border-border" data-testid="org-plan">
      <div className="border-b border-border px-4 py-3 text-sm font-semibold">
        <Trans>Plan</Trans>
      </div>
      <div className="flex flex-col gap-3 px-4 py-4 text-sm">{children}</div>
    </section>
  );
}
