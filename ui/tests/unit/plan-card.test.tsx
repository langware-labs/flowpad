/**
 * `PlanCard`: what it says for each state of the plan, who sees which button, and the way to Stripe's page through
 * the emailed code.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { OrgSubscription, PlanPrice } from '@sdk';

const h = vi.hoisted(() => ({
  get: vi.fn(),
  sendCode: vi.fn(),
  checkout: vi.fn(),
  portal: vi.fn(),
  preview: vi.fn(),
  change: vi.fn(),
  cancel: vi.fn(),
  resume: vi.fn(),
  invoices: vi.fn(),
  openExternal: vi.fn(),
  openDock: vi.fn(),
}));
vi.mock('@sdk', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  subscriptionService: h,
}));
vi.mock('@src/lib/open-external', () => ({ openExternal: h.openExternal }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: h.openDock } }),
}));

import { dataContext, RuntimeKind } from '@sdk';
import { PlanCard } from '@src/components/billing/PlanCard';

/** Test amounts. */
const price = (
  plan: PlanPrice['plan'],
  interval: PlanPrice['interval'],
  currency: PlanPrice['currency'],
  amount: number,
) => ({ plan, interval, currency, amount }) satisfies PlanPrice;
const USD = [
  price('starter', 'monthly', 'usd', 1000),
  price('starter', 'yearly', 'usd', 10200),
  price('team', 'monthly', 'usd', 4000),
  price('team', 'yearly', 'usd', 40800),
];
const ILS = USD.map((p) => ({ ...p, currency: 'ils' as const, amount: p.amount * 3 + 50 }));

const FREE: OrgSubscription = {
  plan: 'free',
  interval: '',
  currency: '',
  status: '',
  renews_at: null,
  ends_at: null,
  next_plan: '',
  next_interval: '',
  has_subscription: false,
  can_manage: true,
  has_billing: false,
  payer: null,
  pays_for: [],
  payers: [],
  purchases_enabled: true,
  prices: USD,
};
const STARTER: OrgSubscription = {
  ...FREE,
  plan: 'starter',
  interval: 'monthly',
  currency: 'usd',
  status: 'active',
  renews_at: '2027-01-28T12:00:00+00:00',
  has_subscription: true,
  has_billing: true,
};

function draw(answer: Partial<OrgSubscription> | Error, props = {}) {
  if (answer instanceof Error) h.get.mockRejectedValue(answer);
  else h.get.mockResolvedValue({ ...FREE, ...answer });
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <PlanCard orgId="org-1" {...props} />
    </QueryClientProvider>,
  );
}

const failure = (status: number, message = '') =>
  Object.assign(new Error('Request failed'), { response: { status, data: { message } } });

beforeEach(() => {
  h.sendCode.mockResolvedValue(undefined);
  h.checkout.mockResolvedValue('https://checkout.stripe.com/c/1');
  h.portal.mockResolvedValue('https://billing.stripe.com/p/1');
  h.preview.mockResolvedValue({ amount_due: 1550, currency: 'usd', starts_at: null });
  h.change.mockResolvedValue(null);
  h.cancel.mockResolvedValue(undefined);
  h.resume.mockResolvedValue(undefined);
  h.invoices.mockResolvedValue([]);
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('what it says', () => {
  it('offers an owner on the free plan an upgrade, and nothing to manage', async () => {
    draw({});
    expect((await screen.findByTestId('plan-name')).textContent).toBe('Free');
    expect(screen.getByTestId('plan-upgrade')).toBeTruthy();
    for (const id of ['plan-change', 'plan-cancel', 'plan-card']) expect(screen.queryByTestId(id)).toBeNull();
  });

  it('shows a paid plan with its price and date, and the ways to change it instead of Upgrade', async () => {
    draw(STARTER);
    expect((await screen.findByTestId('plan-name')).textContent).toBe('Starter · Monthly · $10 a month');
    expect(screen.getByTestId('plan-detail').textContent).toMatch(/Renews on .*2027/);
    for (const id of ['plan-change', 'plan-cancel', 'plan-card']) expect(screen.getByTestId(id)).toBeTruthy();
    expect(screen.queryByTestId('plan-keep')).toBeNull();
    expect(screen.queryByTestId('plan-upgrade')).toBeNull();
  });

  it('shows an end date, and a change that is waiting', async () => {
    draw({ ...STARTER, renews_at: null, ends_at: '2027-01-28T12:00:00+00:00' });
    expect((await screen.findByTestId('plan-detail')).textContent).toMatch(/^Ends on .*2027/);
    expect(screen.getByTestId('plan-keep').textContent).toBe('Keep Starter');
    expect(screen.queryByTestId('plan-change')).toBeNull();
    expect(screen.queryByTestId('plan-cancel')).toBeNull();
    cleanup();
    draw({ ...STARTER, plan: 'team', next_plan: 'starter', next_interval: 'yearly' });
    expect((await screen.findByTestId('plan-detail')).textContent).toMatch(/Changes to Starter \(Yearly\) on .*2027/);
    expect(screen.getByTestId('plan-keep').textContent).toBe('Keep Team');
  });

  it('says a payment failed', async () => {
    draw({ ...STARTER, status: 'past_due' });
    expect(await screen.findByTestId('plan-unpaid')).toBeTruthy();
    expect(screen.queryByTestId('plan-change'), 'it is paid before it is changed').toBeNull();
    expect(screen.getByTestId('plan-cancel')).toBeTruthy();
  });

  it('shows an admin the plan and no buttons', async () => {
    draw({ ...STARTER, can_manage: false });
    expect((await screen.findByTestId('plan-detail')).textContent).toContain('Only an owner can change the plan.');
    expect(within(screen.getByTestId('org-plan')).queryAllByRole('button')).toHaveLength(0);
    expect(h.invoices).not.toHaveBeenCalled();
  });
});

describe('when there is nothing to sell', () => {
  it('is not there at all for an organization that never bought', async () => {
    draw({ purchases_enabled: false });
    await waitFor(() => expect(h.get).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByTestId('org-plan')).toBeNull());
  });

  it('still lets a paying organization manage its plan', async () => {
    draw({ ...STARTER, purchases_enabled: false });
    expect(await screen.findByTestId('plan-cancel')).toBeTruthy();
    expect(screen.getByTestId('plan-change')).toBeTruthy();
  });

  it('is not there on a hub that refuses the read, and says so when the read broke', async () => {
    draw(failure(403));
    await waitFor(() => expect(h.get).toHaveBeenCalled());
    expect(screen.queryByTestId('org-plan')).toBeNull();
    cleanup();
    draw(failure(503));
    expect(await screen.findByTestId('plan-error')).toBeTruthy();
  });
});

describe('the way to Stripe', () => {
  it('sends a code for the exact choice, and opens the page the code buys', async () => {
    const user = userEvent.setup();
    draw({});
    await user.click(await screen.findByTestId('plan-upgrade'));
    await user.click(screen.getByTestId('plan-interval-yearly'));
    await user.click(screen.getByTestId('plan-choose-team'));
    await waitFor(() =>
      expect(h.sendCode).toHaveBeenCalledWith('org-1', {
        action: 'checkout',
        plan: 'team',
        interval: 'yearly',
        currency: 'usd',
      }),
    );
    expect(h.sendCode).toHaveBeenCalledTimes(1);

    const submit = await screen.findByTestId<HTMLButtonElement>('billing-code-submit');
    expect(submit.disabled).toBe(true);
    await user.type(screen.getByTestId('billing-code-input'), '123 456');
    await user.click(submit);
    await waitFor(() => expect(h.openExternal).toHaveBeenCalledWith('https://checkout.stripe.com/c/1'));
    expect(h.checkout).toHaveBeenCalledWith('org-1', { plan: 'team', interval: 'yearly', currency: 'usd' }, '123456');
    expect(await screen.findByTestId('plan-opened')).toBeTruthy();
  });

  it('opens the card page with its own code', async () => {
    const user = userEvent.setup();
    draw(STARTER);
    await user.click(await screen.findByTestId('plan-card'));
    await user.type(await screen.findByTestId('billing-code-input'), '654321');
    await user.click(screen.getByTestId('billing-code-submit'));
    await waitFor(() => expect(h.openExternal).toHaveBeenCalledWith('https://billing.stripe.com/p/1'));
    expect(h.sendCode).toHaveBeenCalledWith('org-1', { action: 'portal' });
    expect(h.portal).toHaveBeenCalledWith('org-1', '654321');
  });

  it("shows the hub's own words for a wrong code, and stays open", async () => {
    const user = userEvent.setup();
    h.portal.mockRejectedValue(failure(400, 'wrong code'));
    draw(STARTER);
    await user.click(await screen.findByTestId('plan-card'));
    await user.type(await screen.findByTestId('billing-code-input'), '000000');
    await user.click(screen.getByTestId('billing-code-submit'));
    expect((await screen.findByTestId('billing-code-error')).textContent).toBe('wrong code');
    expect(h.openExternal).not.toHaveBeenCalled();
    await user.click(screen.getByTestId('billing-code-resend'));
    await waitFor(() => expect(h.sendCode).toHaveBeenCalledTimes(2));
  });
  it('does not ask for a code that was never sent', async () => {
    const user = userEvent.setup();
    h.sendCode.mockRejectedValueOnce(failure(429, 'too many codes requested, try again later'));
    draw(STARTER);
    await user.click(await screen.findByTestId('plan-card'));
    expect((await screen.findByTestId('billing-code-error')).textContent).toContain('too many codes');
    expect(screen.queryByTestId('billing-code-input')).toBeNull();
    expect(screen.queryByText(/we emailed you/)).toBeNull();
    await user.click(screen.getByTestId('billing-code-resend'));
    expect(await screen.findByTestId('billing-code-input')).toBeTruthy();
  });

  it('asks for a new code when Stripe fails, because the first one is used up', async () => {
    const user = userEvent.setup();
    h.portal.mockRejectedValue(failure(503, 'Stripe did not answer.'));
    draw(STARTER);
    await user.click(await screen.findByTestId('plan-card'));
    const input = await screen.findByTestId<HTMLInputElement>('billing-code-input');
    await user.type(input, '123456');
    await user.click(screen.getByTestId('billing-code-submit'));
    expect((await screen.findByTestId('billing-code-error')).textContent).toBe(
      'Stripe did not answer. To try again, send a new code.',
    );
    expect(input.value).toBe('');
  });
});

describe('coming back', () => {
  it('reads Stripe itself after a visit, and only then', async () => {
    const user = userEvent.setup();
    draw(STARTER);
    await user.click(await screen.findByTestId('plan-card'));
    expect(h.get).toHaveBeenLastCalledWith('org-1', false);
    await user.type(await screen.findByTestId('billing-code-input'), '654321');
    await user.click(screen.getByTestId('billing-code-submit'));
    await waitFor(() => expect(h.openExternal).toHaveBeenCalled());
    window.dispatchEvent(new Event('visibilitychange'));
    await waitFor(() => expect(h.get).toHaveBeenLastCalledWith('org-1', true));
  });

  it('confirms a payment just made until the plan shows', async () => {
    draw({}, { justPaid: true });
    expect((await screen.findByTestId('plan-detail')).textContent).toContain('Confirming your payment');
    expect(screen.queryByTestId('plan-upgrade')).toBeNull();
    expect(h.get).toHaveBeenCalledWith('org-1', true);
    h.get.mockResolvedValue(STARTER);
    await waitFor(() => expect(screen.getByTestId('plan-name').textContent).toContain('Starter · Monthly'), {
      timeout: 4_500,
    });
  });
});

describe('changing the plan in Flowpad', () => {
  const type = async (user: ReturnType<typeof userEvent.setup>, code: string) => {
    await user.type(await screen.findByTestId('billing-code-input'), code);
    await user.click(screen.getByTestId('billing-code-submit'));
  };
  const choose = async (user: ReturnType<typeof userEvent.setup>, plan: string, interval = 'monthly') => {
    await user.click(await screen.findByTestId('plan-change'));
    await user.click(screen.getByTestId(`plan-interval-${interval}`));
    await user.click(screen.getByTestId(`plan-choose-${plan}`));
  };

  it('shows what is due today, then changes the plan with the code for exactly that', async () => {
    const user = userEvent.setup();
    draw(STARTER);
    await user.click(await screen.findByTestId('plan-change'));
    expect(screen.getByTestId<HTMLButtonElement>('plan-choose-starter').disabled).toBe(true);
    await user.click(screen.getByTestId('plan-choose-team'));
    await waitFor(() => expect(screen.getByTestId('billing-summary').textContent).toContain('Due today: $15.50'));
    expect(screen.getByTestId('billing-summary').textContent).toContain('After that: $40 a month');
    expect(h.sendCode).toHaveBeenCalledWith('org-1', { action: 'change', plan: 'team', interval: 'monthly' });
    h.get.mockResolvedValue({ ...STARTER, plan: 'team' });
    await type(user, '123456');
    await waitFor(() => expect(screen.getByTestId('plan-name').textContent).toContain('Team'));
    expect(h.change).toHaveBeenCalledWith('org-1', { plan: 'team', interval: 'monthly' }, '123456', undefined);
    expect(h.get).toHaveBeenLastCalledWith('org-1', true);
    expect(h.openExternal).not.toHaveBeenCalled();
  });

  it('says when a smaller plan starts, and that nothing is due', async () => {
    const user = userEvent.setup();
    h.preview.mockResolvedValue({ amount_due: 0, currency: 'usd', starts_at: '2027-01-28T12:00:00+00:00' });
    draw({ ...STARTER, plan: 'team' });
    await choose(user, 'starter');
    await waitFor(() =>
      expect(screen.getByTestId('billing-summary').textContent).toMatch(/Nothing to pay today.*Team until .*2027/),
    );
    expect(screen.getByTestId('billing-code-submit').textContent).toBe('Change plan');
  });

  it('sends no code for a change that cannot be made', async () => {
    const user = userEvent.setup();
    h.preview.mockRejectedValue(failure(409, 'Pay it first.'));
    draw(STARTER);
    await choose(user, 'team', 'yearly');
    expect((await screen.findByTestId('billing-blocked')).textContent).toBe('Pay it first.');
    expect(screen.queryByTestId('billing-code-input')).toBeNull();
    expect(h.sendCode).not.toHaveBeenCalled();
  });

  it('gives the page to pay on when the bank stops the payment, until the plan has moved', async () => {
    const user = userEvent.setup();
    h.change.mockResolvedValue('https://invoice.stripe.com/i/1');
    draw(STARTER);
    await choose(user, 'team');
    await type(user, '123456');
    const pay = within(await screen.findByTestId('plan-pay')).getByRole('button');
    await user.click(pay);
    expect(h.openExternal).toHaveBeenCalledWith('https://invoice.stripe.com/i/1');
    h.get.mockResolvedValue({ ...STARTER, plan: 'team' });
    window.dispatchEvent(new Event('visibilitychange'));
    await waitFor(() => expect(screen.queryByTestId('plan-pay')).toBeNull());
  });

  it('cancels, saying until when the plan stays, and takes it back', async () => {
    const user = userEvent.setup();
    draw(STARTER);
    await user.click(await screen.findByTestId('plan-cancel'));
    expect(screen.getByTestId('billing-summary').textContent).toMatch(/You keep Starter until .*2027/);
    h.get.mockResolvedValue({ ...STARTER, renews_at: null, ends_at: '2027-01-28T12:00:00+00:00' });
    await type(user, '111111');
    expect(h.cancel).toHaveBeenCalledWith('org-1', '111111', undefined);
    await user.click(await screen.findByTestId('plan-keep'));
    h.get.mockResolvedValue(STARTER);
    await type(user, '222222');
    expect(h.resume).toHaveBeenCalledWith('org-1', '222222', undefined);
    expect(await screen.findByTestId('plan-change')).toBeTruthy();
    expect(h.sendCode.mock.calls.map(([, ask]) => ask.action)).toEqual(['cancel', 'resume']);
  });
});

describe('dollars or shekels', () => {
  it('lets the buyer choose, and shows the price they will pay', async () => {
    const user = userEvent.setup();
    draw({ prices: [...USD, ...ILS] });
    await user.click(await screen.findByTestId('plan-upgrade'));
    expect(screen.getByTestId('plan-price-starter').textContent).toBe('$10 a month');
    await user.click(screen.getByTestId('plan-currency-ils'));
    expect(screen.getByTestId('plan-price-starter').textContent).toBe('₪30.50 a month');
    await user.click(screen.getByTestId('plan-choose-starter'));
    await waitFor(() =>
      expect(h.sendCode).toHaveBeenCalledWith('org-1', {
        action: 'checkout',
        plan: 'starter',
        interval: 'monthly',
        currency: 'ils',
      }),
    );
  });

  it('asks nothing when there is one currency, and never on a standing plan', async () => {
    const user = userEvent.setup();
    draw({});
    await user.click(await screen.findByTestId('plan-upgrade'));
    expect(screen.queryByTestId('plan-currency')).toBeNull();
    cleanup();
    draw({ ...STARTER, currency: 'ils', prices: [...USD, ...ILS] });
    await user.click(await screen.findByTestId('plan-change'));
    expect(screen.queryByTestId('plan-currency')).toBeNull();
    expect(screen.getByTestId('plan-price-team').textContent).toBe('₪120.50 a month');
  });
});

describe('invoices', () => {
  const invoice = (n: number, status = 'paid') => ({
    id: `in_${n}`,
    date: '2026-12-29T10:00:00+00:00',
    amount: 1000 + n,
    currency: 'usd',
    status,
    url: `https://invoice.stripe.com/i/${n}`,
    organization: '',
  });

  it('lists them, opens one, and offers to pay an open one', async () => {
    const user = userEvent.setup();
    h.invoices.mockResolvedValue([invoice(0, 'open'), ...[1, 2, 3, 4, 5, 6].map((n) => invoice(n))]);
    draw({ has_billing: true });
    const rows = await screen.findAllByTestId('plan-invoice');
    expect(rows).toHaveLength(5);
    expect(rows[0].textContent).toContain('Not paid');
    expect(within(rows[0]).getByRole('button').textContent).toBe('Pay');
    expect(rows[1].textContent).toContain('$10.01');
    await user.click(within(rows[1]).getByRole('button'));
    expect(h.openExternal).toHaveBeenCalledWith('https://invoice.stripe.com/i/1');
    await user.click(screen.getByText('Show all'));
    expect(screen.getAllByTestId('plan-invoice')).toHaveLength(7);
  });
});

describe('one organization pays for another', () => {
  const ACME = { id: 'org-2', name: 'Acme' };
  const type = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.type(await screen.findByTestId('billing-code-input'), '123456');
    await user.click(screen.getByTestId('billing-code-submit'));
  };

  it('asks how to pay only when another card can', async () => {
    const user = userEvent.setup();
    draw({});
    await user.click(await screen.findByTestId('plan-upgrade'));
    expect(screen.queryByTestId('plan-payers')).toBeNull();
    cleanup();
    draw({ payers: [ACME] });
    await user.click(await screen.findByTestId('plan-upgrade'));
    expect(screen.getByTestId('plan-payers').textContent).toBe('A new card');
  });

  it('charges the saved card it names, and opens no page', async () => {
    // The menu calls it, and jsdom has none.
    Object.defineProperty(Element.prototype, 'scrollIntoView', { value: vi.fn(), configurable: true, writable: true });
    const user = userEvent.setup();
    h.checkout.mockResolvedValue(null);
    draw({ payers: [ACME] });
    await user.click(await screen.findByTestId('plan-upgrade'));
    screen.getByTestId('plan-payers').focus();
    await user.keyboard('{Enter}');
    await user.click(await screen.findByTestId('plan-payer-org-2'));
    await user.click(screen.getByTestId('plan-choose-starter'));
    const choice = { plan: 'starter', interval: 'monthly', currency: 'usd', payer: 'org-2' };
    await waitFor(() => expect(h.sendCode).toHaveBeenCalledWith('org-1', { action: 'checkout', ...choice }));
    expect(screen.getByTestId('billing-summary').textContent).toBe(
      '$10 a monthCharged today to the saved card of Acme, and again at every renewal.',
    );
    h.get.mockResolvedValue({ ...STARTER, can_manage: false, has_billing: false, payer: { ...ACME, is_mine: true } });
    await type(user);
    expect(h.checkout).toHaveBeenCalledWith('org-1', choice, '123456');
    expect((await screen.findByTestId('plan-payer')).textContent).toBe('Paid by Acme. Its owners manage this plan.');
    expect(h.openExternal).not.toHaveBeenCalled();
    expect(screen.queryByTestId('plan-opened')).toBeNull();
  });

  it('shows a plan paid by another without buttons, but for the way there when it is mine', async () => {
    const user = userEvent.setup();
    const paid = { ...STARTER, can_manage: false, has_billing: false, status: 'past_due' };
    draw({ ...paid, payer: { ...ACME, is_mine: false } });
    expect((await screen.findByTestId('plan-unpaid')).textContent).toBe('The last payment did not go through.');
    expect(screen.queryByText('Only an owner can change the plan.')).toBeNull();
    expect(within(screen.getByTestId('org-plan')).queryAllByRole('button')).toHaveLength(0);
    cleanup();
    draw({ ...paid, payer: { ...ACME, is_mine: true } });
    await user.click(await screen.findByTestId('plan-open-payer'));
    expect(h.openDock.mock.calls[0][0].options).toMatchObject({ org: 'org-2', tab: 'billing' });
  });

  it('manages each plan it pays for by itself, and says whose an invoice is', async () => {
    const user = userEvent.setup();
    h.invoices.mockResolvedValue(
      [
        { id: 'in_1', date: '2026-12-29T10:00:00+00:00', amount: 4000, currency: 'usd', status: 'paid', url: null },
        { id: 'in_2', date: '2026-12-28T10:00:00+00:00', amount: 1000, currency: 'usd', status: 'paid', url: null },
      ].map((row, n) => ({ ...row, organization: n ? '' : 'Acme' })),
    );
    const other = { ...ACME, ...STARTER, plan: 'team' as const };
    draw({ ...STARTER, pays_for: [other] });
    const row = within(await screen.findByTestId('plan-of-org-2'));
    expect(row.getByTestId('plan-name').textContent).toBe('Acme · Team · Monthly · $40 a month');
    expect(row.queryByTestId('plan-card'), 'there is one card').toBeNull();
    expect(within(screen.getByTestId('plan-own')).getByTestId('plan-card')).toBeTruthy();
    expect((await screen.findAllByTestId('plan-invoice-organization')).map((e) => e.textContent)).toEqual([
      'Acme',
      'This organization',
    ]);

    await user.click(row.getByTestId('plan-cancel'));
    expect(screen.getByTestId('billing-summary').textContent).toMatch(/^AcmeYou keep Team until/);
    await waitFor(() => expect(h.sendCode).toHaveBeenCalledWith('org-1', { action: 'cancel', organization: 'org-2' }));
    await type(user);
    expect(h.cancel).toHaveBeenCalledWith('org-1', '123456', 'org-2');

    await user.click(row.getByTestId('plan-change'));
    await user.click(row.getByTestId('plan-choose-starter'));
    await waitFor(() =>
      expect(h.preview).toHaveBeenCalledWith('org-1', { plan: 'starter', interval: 'monthly' }, 'org-2'),
    );
    await type(user);
    expect(h.change).toHaveBeenCalledWith('org-1', { plan: 'starter', interval: 'monthly' }, '123456', 'org-2');
  });

  it('keeps the way to replace the card when only the other plans are left', async () => {
    draw({ has_billing: true, pays_for: [{ ...ACME, ...STARTER }] });
    const own = within(await screen.findByTestId('plan-own'));
    expect(own.getByTestId('plan-card')).toBeTruthy();
    expect(own.getByTestId('plan-upgrade')).toBeTruthy();
    expect(own.queryByTestId('plan-cancel')).toBeNull();
  });
});

describe('on the hub page in a browser', () => {
  const tab = { opener: window, location: { assign: vi.fn() }, close: vi.fn() };
  beforeEach(() => {
    dataContext.bootstrapInfo = { runtime: { kind: RuntimeKind.HUB } } as never;
    vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
  });
  afterEach(() => {
    dataContext.bootstrapInfo = null as never;
    vi.mocked(window.open).mockRestore();
  });
  const card = async () => {
    const user = userEvent.setup();
    draw(STARTER);
    await user.click(await screen.findByTestId('plan-card'));
    await user.type(await screen.findByTestId('billing-code-input'), '123456');
    await user.click(screen.getByTestId('billing-code-submit'));
  };

  it('opens Stripe in a tab of its own and leaves Flowpad where it was', async () => {
    await card();
    await waitFor(() => expect(tab.location.assign).toHaveBeenCalledWith('https://billing.stripe.com/p/1'));
    expect(tab.opener).toBeNull();
    expect(screen.queryByTestId('billing-dialog')).toBeNull();
    expect(screen.getByTestId('plan-name')).toBeTruthy();
  });

  it('closes that tab when there is no page to open', async () => {
    h.portal.mockRejectedValue(failure(400, 'wrong code'));
    await card();
    expect((await screen.findByTestId('billing-code-error')).textContent).toBe('wrong code');
    expect(tab.close).toHaveBeenCalled();
    expect(tab.location.assign).not.toHaveBeenCalled();
  });
});
