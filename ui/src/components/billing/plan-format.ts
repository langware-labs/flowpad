import {
  budgetsService,
  dataContext,
  PageId,
  RuntimeKind,
  ViewType,
  type OrgSubscription,
  type PlanInterval,
} from '@sdk';
import { useLingui } from '@lingui/react/macro';
import { useQuery } from '@tanstack/react-query';

import { openExternal } from '@src/lib/open-external';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

export const PLANS_OFFER = ['subscription', 'offer'];

/** Whether plans are sold here, and the caller's organizations with the roles they hold on each. */
export function usePlansOffer() {
  return useQuery({
    queryKey: PLANS_OFFER,
    queryFn: async () => {
      const { scopes, plans_sold } = await budgetsService.plansOffer();
      return { organizations: scopes.filter((s) => s.type === 'organization'), sold: !!plans_sold };
    },
    staleTime: 60_000,
    retry: false,
  });
}

/** Goes to an organization's Billing tab. */
export function useOpenBilling(): (org: string) => void {
  const { navigation } = useDockNavigation();
  return (org) =>
    navigation.openDock(
      new DockPointer(ViewType.ORGANIZATION, undefined, { org, tab: 'billing' }, undefined, PageId.HUB),
    );
}

/**
 * A tab for a Stripe page whose address is not known yet. Call it in the click itself: a browser blocks a tab that
 * is opened after waiting for the hub. Flowpad stays where it was, in its own tab.
 */
export function stripeTab(): { go: (url: string) => void; drop: () => void } {
  // The desktop app hands the address to the browser, which needs no tab kept for it.
  if (dataContext.runtimeKind !== RuntimeKind.HUB) return { go: openExternal, drop: () => {} };
  const tab = window.open('', '_blank');
  if (tab) tab.opener = null;
  return {
    go: (url) => (tab ?? window).location.assign(url),
    drop: () => tab?.close(),
  };
}

export function usePlanFormat() {
  const { t, i18n } = useLingui();
  // Starter and Team are names, the same in every language and on Stripe's pages.
  const plans: Record<OrgSubscription['plan'], string> = { free: t`Free`, starter: 'Starter', team: 'Team' };
  const intervals: Record<PlanInterval, string> = { monthly: t`Monthly`, yearly: t`Yearly` };
  const day = (iso: string) => new Date(iso).toLocaleDateString(i18n.locale, { dateStyle: 'medium' });
  /** `amount` is in cents or agorot. Whole sums are shown without them. */
  const money = (amount: number, currency: string) =>
    new Intl.NumberFormat(i18n.locale, {
      style: 'currency',
      currency,
      minimumFractionDigits: amount % 100 ? 2 : 0,
      maximumFractionDigits: 2,
    }).format(amount / 100);
  const priceOf = (
    prices: OrgSubscription['prices'],
    plan: OrgSubscription['plan'],
    interval: OrgSubscription['interval'],
    currency: string,
  ) => {
    const found = prices.find((p) => p.plan === plan && p.interval === interval && p.currency === currency);
    if (!found) return '';
    const price = money(found.amount, found.currency);
    return interval === 'yearly' ? t`${price} a year` : t`${price} a month`;
  };
  return { plans, intervals, day, money, priceOf };
}
