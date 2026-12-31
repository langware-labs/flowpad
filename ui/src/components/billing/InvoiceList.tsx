/** The organization's latest invoices. Each opens on Stripe's page, to download it or to pay it. */
import { subscriptionService } from '@sdk';
import { Trans } from '@lingui/react/macro';
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { Button } from '@src/components/ui/button';
import { openExternal } from '@src/lib/open-external';

import { usePlanFormat } from './plan-format';

const SHOWN = 5;

export function InvoiceList({ orgId, onLeave }: { orgId: string; onLeave: () => void }) {
  const { day, money } = usePlanFormat();
  const [all, setAll] = useState(false);
  const { data, isError, isFetching, refetch } = useQuery({
    queryKey: ['subscription', orgId, 'invoices'],
    queryFn: () => subscriptionService.invoices(orgId),
    refetchOnWindowFocus: 'always',
    retry: false,
  });
  if (!data && !isError) return null;
  if (data?.length === 0) return null;
  return (
    <div className="flex flex-col gap-1 border-t border-border pt-3" data-testid="plan-invoices">
      <p className="font-medium">
        <Trans>Invoices</Trans>
      </p>
      {!data && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-destructive" role="alert">
            <Trans>Could not read the invoices.</Trans>
          </p>
          <Button size="sm" variant="outline" disabled={isFetching} onClick={() => void refetch()}>
            <Trans>Try again</Trans>
          </Button>
        </div>
      )}
      <ul>
        {(all ? data : data?.slice(0, SHOWN))?.map((invoice) => (
          <li key={invoice.id} className="flex items-center gap-4 py-1" data-testid="plan-invoice">
            <span className="w-28 text-muted-foreground">{day(invoice.date)}</span>
            <span className="w-24 tabular-nums">{money(invoice.amount, invoice.currency)}</span>
            {data?.some((i) => i.organization) && (
              <span className="min-w-0 flex-1 truncate" data-testid="plan-invoice-organization">
                {invoice.organization || <Trans>This organization</Trans>}
              </span>
            )}
            <span className={invoice.status === 'paid' ? 'flex-1 text-muted-foreground' : 'flex-1 text-destructive'}>
              {invoice.status === 'paid' ? <Trans>Paid</Trans> : <Trans>Not paid</Trans>}
            </span>
            {invoice.url && (
              <Button
                size="sm"
                variant="link"
                className="h-auto px-0"
                onClick={() => {
                  onLeave();
                  openExternal(invoice.url!);
                }}
              >
                {invoice.status === 'open' ? <Trans>Pay</Trans> : <Trans>View</Trans>}
              </Button>
            )}
          </li>
        ))}
      </ul>
      {!all && data && data.length > SHOWN && (
        <Button size="sm" variant="link" className="h-auto w-fit px-0" onClick={() => setAll(true)}>
          <Trans>Show all</Trans>
        </Button>
      )}
    </div>
  );
}
