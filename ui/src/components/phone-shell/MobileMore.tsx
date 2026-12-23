import { useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import {
  ArrowLeft,
  Building2,
  ChevronRight,
  LogOut,
  Monitor,
  PanelsTopLeft,
  Settings2,
  Sparkles,
  Workflow,
} from 'lucide-react';
import { dataContext, PageId, ViewType } from '@sdk';
import { useAuth, useContext } from '@sdk/react/hooks';
import { useRailEntries, type RailEntry } from '@src/components/collapsed-sidebar/collapsed-sidebar';
import { useFloatingChat } from '@src/components/floating-chat';
import { useNavBarPlaces } from '@src/components/top-nav-bar/TopNavBar';
import { useMembershipAvailability } from '@src/hooks/use-membership-availability';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { UserDropdown } from '@src/pages/flow-page/content-panel/user-dropdown/user-dropdown';
import { useStripTabs } from '@src/tabs/tab-row-item';
import { PhoneTabs } from './PhoneMenu';

type Destination = Pick<RailEntry, 'title' | 'icon' | 'open' | 'badge'>;

export function MobileMore() {
  const { t } = useLingui();
  const { currentDock, navigation } = useDockNavigation();
  const { currentPrincipal, currentUser } = useAuth();
  const { project, cloudLoginAvailable } = useContext();
  const { available } = useMembershipAvailability();
  const { openChat } = useFloatingChat();
  const [signingOut, setSigningOut] = useState(false);
  const [error, setError] = useState('');
  const tabs = useStripTabs();
  const rail = useRailEntries();
  const [home, files] = useNavBarPlaces();
  const hub = currentDock?.page === PageId.HUB;
  const panel = (name: 'tabs' | 'more') =>
    navigation.openDock((currentDock ?? DockPointer.root()).withOption('mobilePanel', name));

  if (currentDock?.options?.mobilePanel === 'tabs') {
    return (
      <section className="mobile-page">
        <header className="mobile-header">
          <button className="mobile-action" aria-label={t`Back`} onClick={() => panel('more')}>
            <ArrowLeft className="rtl:-scale-x-100" />
          </button>
          <h1 className="mobile-title">{t`Open tabs`}</h1>
        </header>
        <div className="mobile-list">
          {tabs.items.length ? <PhoneTabs tabs={tabs} /> : <p className="mobile-subtitle">{t`No open tabs`}</p>}
        </div>
      </section>
    );
  }

  const destinations: Destination[] = [!hub && project ? { ...home, title: t`Project home` } : home];
  if (!hub) {
    if (dataContext.caps.localFiles) destinations.push(files);
    destinations.push({
      title: t`Open tabs`,
      icon: PanelsTopLeft,
      badge: tabs.items.length,
      open: () => panel('tabs'),
    });
    if (dataContext.caps.localFiles)
      destinations.push({ title: t`Flowpad Assistant`, icon: Sparkles, open: () => openChat() });
  }
  if (hub || available)
    destinations.push({
      title: t`Machines`,
      icon: Monitor,
      open: () => navigation.openPage(PageId.HUB, ViewType.MACHINES),
    });
  if (!hub && available)
    destinations.push({
      title: t`Organization`,
      icon: Building2,
      open: () => navigation.openPage(PageId.HUB, ViewType.ORGANIZATION),
    });
  destinations.push(
    ...rail.filter((entry) => !['stream_inbox', 'chats', 'calendar', 'credentials'].includes(entry.id)),
  );
  if (!hub)
    destinations.push({
      title: t`Graph workflows`,
      icon: Workflow,
      open: () => navigation.openDock(DockPointer.forGraphWorkflow()),
    });
  destinations.push(...rail.filter((entry) => entry.id === 'credentials'));
  if (!hub) destinations.push({ title: t`Preferences`, icon: Settings2, open: () => navigation.openPreferences() });

  async function signOut() {
    setSigningOut(true);
    try {
      await dataContext.cloudLogout();
    } catch {
      setError(t`Could not sign out. Try again.`);
    } finally {
      setSigningOut(false);
    }
  }

  return (
    <section className="mobile-page" data-testid="mobile-more">
      <header className="mobile-header">
        <h1 className="mobile-title">{t`More`}</h1>
      </header>
      <div className="mobile-list">
        <div className="mb-3 flex min-h-12 items-center gap-3">
          <UserDropdown />
          <div className="min-w-0">
            <p className="truncate font-semibold">{currentPrincipal?.name || currentUser?.email}</p>
            <p className="mobile-subtitle truncate">{project?.getDisplayName()}</p>
          </div>
        </div>
        {destinations.map(({ title, icon: Icon, open, badge }) => (
          <button key={title} className="mobile-row w-full text-start" onClick={open}>
            <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-[var(--mobile-wash)] text-brand-text">
              <Icon className="size-5" />
            </span>
            <span className="min-w-0 flex-1 font-medium">{title}</span>
            {!!badge && (
              <span className="rounded-lg bg-[var(--mobile-tint)] px-2 py-0.5 text-xs font-semibold text-brand-text">
                {badge}
              </span>
            )}
            <ChevronRight className="text-muted-foreground rtl:-scale-x-100" size={17} />
          </button>
        ))}
        {cloudLoginAvailable && !dataContext.caps.hubOwnsAccount && (
          <button className="mobile-row w-full text-destructive" onClick={() => void signOut()} disabled={signingOut}>
            <LogOut size={19} /> {t`Sign out`}
          </button>
        )}
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
      </div>
    </section>
  );
}
