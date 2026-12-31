/** Settings > Billing: each organization's plan and the way to manage it; the free plan for someone without one. */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ plansOffer: vi.fn(), get: vi.fn(), openDock: vi.fn(), create: vi.fn() }));
vi.mock('@sdk', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  budgetsService: { plansOffer: h.plansOffer },
  subscriptionService: { get: h.get },
}));
vi.mock('@src/hooks/entity-hooks/useEntitiesQuery', () => ({
  useEntitiesQuery: () => ({
    data: ['free', 'paid', 'child', 'member'].map((id) => ({ id, name: `Org ${id}` })),
    isLoading: false,
  }),
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: h.openDock } }),
}));
vi.mock('@src/components/organization/create-organization', () => ({ createOrganization: h.create }));
for (const [path, name] of [
  ['database-section', 'DatabaseSection'],
  ['logs-section', 'LogsSection'],
  ['secrets-section', 'SecretsSection'],
  ['settings-section', 'SettingsSection'],
  ['user-info', 'UserInfo'],
  ['organization-panel', 'OrganizationPanel'],
])
  vi.doMock(`@src/components/account/${path}`, () => ({ [name]: () => null }));

const { AccountInfo } = await import('@src/components/account/account-info');

const scope = (id: string, role: string) => ({ type: 'organization', id, roles: [role], can_read_budgets: true });
const plan = (over = {}) => ({ plan: 'free', status: '', has_subscription: false, payer: null, ...over });
const onNavigate = vi.fn();
const draw = (scopes: ReturnType<typeof scope>[], plans_sold: boolean | undefined = true) => {
  h.plansOffer.mockResolvedValue({ scopes, plans_sold });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AccountInfo user={{ id: 'u1' } as never} onNavigate={onNavigate} />
    </QueryClientProvider>,
  );
};
const openTab = async () => {
  const user = userEvent.setup();
  await user.click(await screen.findByRole('tab', { name: 'Billing' }));
  return user;
};
const wentTo = () => (h.openDock.mock.calls[0][0] as { options: Record<string, string> }).options;

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('Settings > Billing', () => {
  it('is not there while plans are not sold', async () => {
    draw([scope('free', 'owner')], false);
    await waitFor(() => expect(h.plansOffer).toHaveBeenCalled());
    expect(screen.queryByRole('tab', { name: 'Billing' })).toBeNull();
    expect(screen.getByRole('tab', { name: 'General' })).toBeTruthy();
  });

  it('shows the free plan to someone without an organization, and Upgrade creates one', async () => {
    h.create.mockResolvedValue({ id: 'new' });
    draw([]);
    const user = await openTab();
    expect(screen.getByTestId('billing-free').textContent).toContain('Free plan');
    await user.click(screen.getByTestId('token-plan-upgrade'));
    await user.type(screen.getByTestId('choose-organization-name'), 'Dana{Enter}');
    await waitFor(() => expect(wentTo()).toEqual({ org: 'new', tab: 'billing' }));
    expect(onNavigate).toHaveBeenCalled();
  });

  it('shows every plan, and lets only an owner go and manage it', async () => {
    h.get.mockImplementation((id: string) =>
      Promise.resolve(
        {
          free: plan(),
          paid: plan({ plan: 'team', status: 'past_due', has_subscription: true }),
          child: plan({ plan: 'starter', status: 'active', has_subscription: true, payer: { name: 'Org paid' } }),
        }[id],
      ),
    );
    draw([scope('free', 'owner'), scope('paid', 'owner'), scope('child', 'admin'), scope('member', 'member')]);
    const user = await openTab();
    expect((await screen.findByTestId('billing-open-free')).textContent).toBe('Upgrade');
    expect((await screen.findByTestId('billing-open-paid')).textContent).toBe('Manage');
    expect(screen.getByTestId('billing-org-paid').textContent).toContain('The last payment did not go through.');
    expect(screen.getByTestId('billing-org-child').textContent).toContain('Starter · Paid by Org paid');
    expect(screen.queryByTestId('billing-open-child')).toBeNull();
    expect(screen.getByTestId('billing-org-member').textContent).toContain('Its owners manage the plan.');
    expect(screen.queryByTestId('billing-open-member')).toBeNull();
    expect(h.get).not.toHaveBeenCalledWith('member');
    await user.click(screen.getByTestId('billing-open-paid'));
    expect(onNavigate).toHaveBeenCalled();
    expect(wentTo()).toEqual({ org: 'paid', tab: 'billing' });
  });
});
