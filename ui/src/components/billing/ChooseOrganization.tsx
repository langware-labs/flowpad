/**
 * "Upgrade" on the Token plan page and in Settings. A plan belongs to an organization, so this asks which one -- always, even when
 * there is one -- and goes to its Billing tab. Shown only where plans are sold.
 */
import { Organization, QueryRequest } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { useQueryClient } from '@tanstack/react-query';
import { Loader2 } from 'lucide-react';
import { useMemo, useState } from 'react';

import { createOrganization } from '@src/components/organization/create-organization';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { Input } from '@src/components/ui/input';
import { useEntitiesQuery } from '@src/hooks/entity-hooks/useEntitiesQuery';
import { errorMessage } from '@src/lib/error-message';

import { PLANS_OFFER, useOpenBilling, usePlansOffer } from './plan-format';

export function UpgradeButton({ onNavigate }: { onNavigate?: () => void }) {
  const [open, setOpen] = useState(false);
  const { data } = usePlansOffer();
  if (!data?.sold) return null;
  const owned = data.organizations.filter((o) => o.roles.includes('owner')).map((o) => o.id);
  return (
    <>
      <Button size="sm" variant="outline" onClick={() => setOpen(true)} data-testid="token-plan-upgrade">
        <Trans>Upgrade</Trans>
      </Button>
      {open && <ChooseOrganization ownedIds={owned} onClose={() => setOpen(false)} onNavigate={onNavigate} />}
    </>
  );
}

export function ChooseOrganization({
  ownedIds,
  onClose,
  onNavigate,
}: {
  ownedIds: string[];
  onClose: () => void;
  /** Leaving for the Billing tab: whatever this was opened from closes too. */
  onNavigate?: () => void;
}) {
  const { t } = useLingui();
  const openBilling = useOpenBilling();
  const queryClient = useQueryClient();
  const query = useMemo(() => new QueryRequest({ type: Organization.type, query: {} }), []);
  const { data: organizations, isLoading } = useEntitiesQuery<Organization>(query);
  const owned = (Array.isArray(organizations) ? organizations : []).filter((o) => ownedIds.includes(o.id));
  const [name, setName] = useState('');
  const [creating, setCreating] = useState(false);
  const [failure, setFailure] = useState('');

  const go = (org: string) => {
    onClose();
    onNavigate?.();
    openBilling(org);
  };

  const create = async () => {
    setCreating(true);
    setFailure('');
    try {
      const { id } = await createOrganization(name.trim());
      void queryClient.invalidateQueries({ queryKey: PLANS_OFFER });
      go(id);
    } catch (e) {
      setFailure(errorMessage(e, t`Could not create organization`));
      setCreating(false);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !open && !creating && onClose()}>
      <DialogContent className="max-w-md" data-testid="choose-organization">
        <DialogHeader>
          <DialogTitle>
            <Trans>Which organization is the plan for?</Trans>
          </DialogTitle>
          <DialogDescription>
            <Trans>Plans belong to an organization. Working alone? Use your own name.</Trans>
          </DialogDescription>
        </DialogHeader>
        {isLoading && owned.length === 0 && <Loader2 className="h-4 w-4 animate-spin" />}
        <ul className="flex max-h-64 flex-col gap-1 overflow-y-auto">
          {owned.map((org) => (
            <li key={org.id}>
              <Button
                variant="outline"
                className="w-full justify-start truncate"
                disabled={creating}
                onClick={() => go(org.id)}
                data-testid={`choose-organization-${org.id}`}
              >
                {org.name || org.id}
              </Button>
            </li>
          ))}
        </ul>
        <form
          className="flex items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim() && !creating) void create();
          }}
        >
          <Input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder={t`New organization name…`}
            aria-label={t`New organization name…`}
            disabled={creating}
            data-testid="choose-organization-name"
          />
          <Button type="submit" disabled={creating || !name.trim()} data-testid="choose-organization-create">
            {creating && <Loader2 className="h-4 w-4 animate-spin" />}
            <Trans>Create</Trans>
          </Button>
        </form>
        {failure && (
          <p className="text-xs text-destructive" role="alert">
            {failure}
          </p>
        )}
      </DialogContent>
    </Dialog>
  );
}
