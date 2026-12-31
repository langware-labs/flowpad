/** The Upgrade button on the Token plan page: only where plans are sold, and it always asks which organization. */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ plansOffer: vi.fn(), openDock: vi.fn(), create: vi.fn() }));
vi.mock('@sdk', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  budgetsService: { plansOffer: h.plansOffer },
}));
vi.mock('@src/hooks/entity-hooks/useEntitiesQuery', () => ({
  useEntitiesQuery: () => ({
    data: [
      { id: 'org-1', name: 'Mine' },
      { id: 'org-2', name: 'Theirs' },
    ],
    isLoading: false,
  }),
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: h.openDock } }),
}));
vi.mock('@src/components/organization/create-organization', () => ({ createOrganization: h.create }));

import { UpgradeButton } from '@src/components/billing/ChooseOrganization';

const scope = (id: string, role: string, type = 'organization') => ({
  type,
  id,
  roles: [role],
  can_read_budgets: true,
});
const offer = (scopes: ReturnType<typeof scope>[]) => h.plansOffer.mockResolvedValue({ scopes, plans_sold: true });
const draw = () =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <UpgradeButton />
    </QueryClientProvider>,
  );
const wentTo = () => h.openDock.mock.calls[0][0] as { viewType: string; options: Record<string, string> };

beforeEach(() => {
  offer([scope('team-1', 'owner', 'team'), scope('org-2', 'admin'), scope('org-1', 'owner')]);
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('UpgradeButton', () => {
  it('is hidden while plans are not sold, or on a hub that does not say', async () => {
    for (const plans_sold of [false, undefined]) {
      h.plansOffer.mockClear();
      h.plansOffer.mockResolvedValue({ scopes: [scope('org-1', 'owner')], plans_sold });
      draw();
      await waitFor(() => expect(h.plansOffer).toHaveBeenCalled());
      expect(screen.queryByTestId('token-plan-upgrade')).toBeNull();
      cleanup();
    }
  });

  it('lets someone without an organization create one and go on to buy', async () => {
    const user = userEvent.setup();
    offer([]);
    h.create.mockResolvedValue({ id: 'org-new' });
    draw();
    await user.click(await screen.findByTestId('token-plan-upgrade'));
    expect(screen.queryByTestId('choose-organization-org-1')).toBeNull();
    await user.type(screen.getByTestId('choose-organization-name'), 'Dana{Enter}');
    await waitFor(() => expect(wentTo().options).toEqual({ org: 'org-new', tab: 'billing' }));
  });

  it('asks even when there is one, lists only what I own, and opens its Billing tab', async () => {
    const user = userEvent.setup();
    draw();
    await user.click(await screen.findByTestId('token-plan-upgrade'));
    expect(h.openDock).not.toHaveBeenCalled();
    expect(screen.queryByTestId('choose-organization-org-2')).toBeNull();
    await user.click(screen.getByTestId('choose-organization-org-1'));
    expect(wentTo().options).toEqual({ org: 'org-1', tab: 'billing' });
  });

  it('creates one and goes to it', async () => {
    const user = userEvent.setup();
    h.create.mockResolvedValue({ id: 'org-new' });
    draw();
    await user.click(await screen.findByTestId('token-plan-upgrade'));
    await user.type(screen.getByTestId('choose-organization-name'), '  Dana ');
    await user.click(screen.getByTestId('choose-organization-create'));
    await waitFor(() => expect(h.openDock).toHaveBeenCalled());
    expect(h.create).toHaveBeenCalledWith('Dana');
    expect(wentTo().options).toEqual({ org: 'org-new', tab: 'billing' });
  });
});
