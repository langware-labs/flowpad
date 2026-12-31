/**
 * Settings > Billing: the plan of each of the user's organizations, and the way to where it is bought and managed (the
 * organization's own Billing tab). Someone without an organization is on the free plan.
 */
import { Organization, QueryRequest, subscriptionService, type MyScope } from '@sdk';
import { Trans } from '@lingui/react/macro';
import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';

import { UpgradeButton } from '@src/components/billing/ChooseOrganization';
import { useOpenBilling, usePlanFormat } from '@src/components/billing/plan-format';
import { Button } from '@src/components/ui/button';
import { useEntitiesQuery } from '@src/hooks/entity-hooks/useEntitiesQuery';

interface BillingSectionProps {
  organizations: MyScope[];
  onNavigate?: () => void;
}

export function BillingSection({ organizations, onNavigate }: BillingSectionProps) {
  const query = useMemo(() => new QueryRequest({ type: Organization.type, query: {} }), []);
  const { data } = useEntitiesQuery<Organization>(query);
  const names = new Map((Array.isArray(data) ? data : []).map((o) => [o.id, o.name]));

  if (organizations.length === 0) {
    return (
      <div className="flex items-center justify-between gap-3 p-4 text-sm" data-testid="billing-free">
        <div>
          <p className="font-medium">
            <Trans>Free plan</Trans>
          </p>
          <p className="text-muted-foreground">
            <Trans>Plans belong to an organization. Upgrading creates one for you.</Trans>
          </p>
        </div>
        <UpgradeButton onNavigate={onNavigate} />
      </div>
    );
  }
  return (
    <ul className="flex flex-col divide-y divide-border px-4 text-sm">
      {organizations.map((org) => (
        <OrganizationPlan key={org.id} org={org} name={names.get(org.id) || org.id} onNavigate={onNavigate} />
      ))}
    </ul>
  );
}

function OrganizationPlan({ org, name, onNavigate }: { org: MyScope; name: string; onNavigate?: () => void }) {
  const { plans } = usePlanFormat();
  const openBilling = useOpenBilling();
  // The hub shows a plan to owners and admins only.
  const mayRead = org.roles.includes('owner') || org.roles.includes('admin');
  const { data, error } = useQuery({
    queryKey: ['subscription', org.id],
    queryFn: () => subscriptionService.get(org.id),
    enabled: mayRead,
    retry: false,
  });
  const unpaid = !!data?.has_subscription && !['active', 'trialing'].includes(data.status);

  return (
    <li className="flex items-center justify-between gap-3 py-3" data-testid={`billing-org-${org.id}`}>
      <div className="min-w-0">
        <p className="truncate font-medium">{name}</p>
        <p className="text-muted-foreground">
          {data && plans[data.plan]}
          {data?.payer && (
            <>
              {' · '}
              <Trans>Paid by {data.payer.name}</Trans>
            </>
          )}
          {!!error && <Trans>Could not read the plan.</Trans>}
          {!mayRead && <Trans>Its owners manage the plan.</Trans>}
        </p>
        {unpaid && (
          <p className="text-destructive">
            <Trans>The last payment did not go through.</Trans>
          </p>
        )}
      </div>
      {org.roles.includes('owner') && (data || error) && (
        <Button
          size="sm"
          variant="outline"
          onClick={() => {
            onNavigate?.();
            openBilling(org.id);
          }}
          data-testid={`billing-open-${org.id}`}
        >
          {data?.plan === 'free' ? <Trans>Upgrade</Trans> : <Trans>Manage</Trans>}
        </Button>
      )}
    </li>
  );
}
