/**
 * An organization's paid plan. Hub-owned actions on the organization; Stripe holds the plan, the hub answers with
 * what it last read there, changes it on the owner's word, and hands out the Stripe pages a card is typed on.
 *
 * Reading needs nothing more than the role (owner or admin). Whatever buys, changes or cancels also needs a code the
 * hub emails to the owner, for that one action: `sendCode(...)`, then the call with the code.
 *
 * An organization can pay for others with its saved card. Their plans are then managed on the payer: its id is the
 * `orgId` of the call, and the other one's is `organization`.
 */
import { dataManager } from '../APIEntity';
import { hubAction } from './hub-action';

export type PaidPlan = 'starter' | 'team';
export type PlanInterval = 'monthly' | 'yearly';

export interface PlanChoice {
  plan: PaidPlan;
  interval: PlanInterval;
}

export type BillingCurrency = 'usd' | 'ils';

/** `amount` is in cents or agorot, as Stripe has it. */
export interface PlanPrice extends PlanChoice {
  currency: BillingCurrency;
  amount: number;
}

/** What a change would do. `starts_at` is null when it starts now; `amount_due` is what is charged now. */
export interface PlanChangePreview {
  amount_due: number;
  currency: string;
  starts_at: string | null;
}

export interface OrgInvoice {
  id: string;
  date: string;
  amount: number;
  currency: string;
  /** `paid`, `open` (still to be paid) or `uncollectible`. */
  status: string;
  /** Stripe's page for it: to download it, or to pay it. */
  url: string | null;
  /** The name of the other organization it was paid for; empty for this one's own. */
  organization: string;
}

/** An organization's plan and its dates. */
export interface PlanState {
  plan: 'free' | PaidPlan;
  interval: '' | PlanInterval;
  /** What the plan is paid in; empty on the free plan. */
  currency: '' | BillingCurrency;
  /** Stripe's own word (`active`, `past_due`, ...); empty before the first purchase. */
  status: string;
  renews_at: string | null;
  ends_at: string | null;
  /** A change waiting for the end of the paid period; empty when there is none. */
  next_plan: '' | PaidPlan;
  next_interval: '' | PlanInterval;
  /** A subscription stands, paid or not: no second one can be bought. */
  has_subscription: boolean;
}

export interface OrgRef {
  id: string;
  name: string;
}

export interface OrgSubscription extends PlanState {
  /** The other organization that pays for the plan, and manages it. `is_mine`: the caller owns that one. */
  payer: (OrgRef & { is_mine: boolean }) | null;
  /** The plans of other organizations paid with this one's card. */
  pays_for: (OrgRef & PlanState)[];
  /** The caller's organizations whose saved card could buy a plan for this one. */
  payers: OrgRef[];
  /** The caller may buy and manage (an owner, unless another organization pays). */
  can_manage: boolean;
  /** The organization has been a customer: its invoices stay after a plan ends. */
  has_billing: boolean;
  purchases_enabled: boolean;
  /** Everything on sale, in every currency it is sold in. Only for who can buy; empty when Stripe did not answer. */
  prices: PlanPrice[];
}

/** `payer` is the organization whose saved card is charged; without it the card is typed on Stripe's page. */
export interface Purchase extends PlanChoice {
  currency: BillingCurrency;
  payer?: string;
}

/** What an emailed code is asked for: one exact action. `portal` is Stripe's page for replacing the card. */
export type BillingAction =
  | ({ action: 'checkout' } & Purchase)
  | ({ action: 'change'; organization?: string } & PlanChoice)
  | { action: 'cancel' | 'resume'; organization?: string }
  | { action: 'portal' };

export class SubscriptionService {
  /** `refresh` reads Stripe first: for coming back from one of its pages. */
  get(orgId: string, refresh = false): Promise<OrgSubscription> {
    const info = hubAction('subscription', 'organization', orgId, 'GET');
    if (refresh) info.queryParameters = { refresh: '1' };
    info.quiet = true;
    return dataManager.callAction<undefined, OrgSubscription>(info);
  }

  /** Email the caller the code for `action`. */
  async sendCode(orgId: string, action: BillingAction): Promise<void> {
    await this.post('subscription-code', orgId, { ...action });
  }

  /** The Stripe page to buy on; null when a `payer`'s card was charged and the plan stands. */
  async checkout(orgId: string, choice: Purchase, code: string): Promise<string | null> {
    return (await this.post<{ url: string | null }>('subscription-checkout', orgId, { ...choice, code })).url;
  }

  /** The Stripe page to replace the card on. */
  async portal(orgId: string, code: string): Promise<string> {
    return (await this.post<{ url: string }>('subscription-portal', orgId, { code })).url;
  }

  /** What `change` would charge now, and when it would start. Changes nothing. */
  preview(orgId: string, choice: PlanChoice, organization?: string): Promise<PlanChangePreview> {
    return this.post<PlanChangePreview>('subscription-preview', orgId, { ...choice, organization });
  }

  /** Move to `choice`. A returned page means the bank stopped the payment: the plan moves once it is paid there. */
  async change(orgId: string, choice: PlanChoice, code: string, organization?: string): Promise<string | null> {
    const body = { ...choice, organization, code };
    return (await this.post<{ pay_url: string | null }>('subscription-change', orgId, body)).pay_url;
  }

  /** End the plan with the paid period. */
  async cancel(orgId: string, code: string, organization?: string): Promise<void> {
    await this.post('subscription-cancel', orgId, { organization, code });
  }

  /** Take back a cancellation or a planned change. */
  async resume(orgId: string, code: string, organization?: string): Promise<void> {
    await this.post('subscription-resume', orgId, { organization, code });
  }

  /** The latest invoices, newest first. */
  async invoices(orgId: string): Promise<OrgInvoice[]> {
    const info = hubAction('subscription-invoices', 'organization', orgId, 'GET');
    info.quiet = true;
    return (await dataManager.callAction<undefined, { invoices: OrgInvoice[] }>(info)).invoices;
  }

  private post<T>(name: string, orgId: string, body: Record<string, string | undefined>): Promise<T> {
    const info = hubAction(name, 'organization', orgId, 'POST');
    info.bodyParameters = body;
    info.quiet = true;
    return dataManager.callAction<undefined, T>(info);
  }
}

export const subscriptionService = new SubscriptionService();
