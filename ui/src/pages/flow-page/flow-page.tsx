import { ScreenLoading } from '@src/components/ui/screen-loading';
import { lazy, Suspense } from 'react';
import { PrimaryContentRegion } from '@sdk/react/primary-content';
import { CollapsedSidebar } from '@src/components/collapsed-sidebar';
import { RailEntriesProvider } from '@src/components/collapsed-sidebar/collapsed-sidebar';
import { TopNavBar } from '@src/components/top-nav-bar/TopNavBar';
import { Footer } from '@src/components/footer';
import { useIsMobile } from '@src/hooks/use-mobile';
import { hasMobileHeader, mobilePanel, MobileNavigation } from '@src/components/phone-shell/MobileNavigation';
import '@src/components/phone-shell/mobile.css';
import { PhoneMenu } from '@src/components/phone-shell/PhoneMenu';
import { PhoneTopBar } from '@src/components/phone-shell/PhoneTopBar';
import { FULL_SCREEN } from '@src/components/ui/full-screen';
import { SidebarProvider } from '@src/components/ui/sidebar';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { DockLayout } from '@src/navigation/dock-layout';
import { ContentPanel, TabStripOwnedAbove } from './content-panel/content-panel';
import { useDockLayout } from './use-dock-layout';
import { UnifiedTabStrip } from './content-panel/unified-tab-strip';
import { useVibeOnlyAgent } from '@src/hooks/use-launching-agent';
import { dataContext, PageId } from '@sdk';
import { VIEWER_REGISTRY, ViewType } from '@src/types/ViewType';
import { TabFullScreenExit, useTabFullScreen } from '@src/tabs/tab-full-screen';
import { VibeNewChat } from './vibe-new-chat';

const MobileChats = lazy(() =>
  import('@src/components/phone-shell/MobileChats').then((m) => ({ default: m.MobileChats })),
);
const MobileMore = lazy(() =>
  import('@src/components/phone-shell/MobileMore').then((m) => ({ default: m.MobileMore })),
);
const OpenComputers = lazy(() =>
  import('@src/components/remote-control/OpenComputers').then((m) => ({ default: m.OpenComputers })),
);
const VibeWorkspace = lazy(() => import('./vibe-workspace').then((m) => ({ default: m.VibeWorkspace })));
const VibeNoProcessWorkspace = lazy(() =>
  import('./vibe-no-process-workspace').then((m) => ({ default: m.VibeNoProcessWorkspace })),
);
const AssetVibeWorkspace = lazy(() =>
  import('./asset-vibe-workspace').then((m) => ({ default: m.AssetVibeWorkspace })),
);

export default function FlowPage() {
  // The layout is ONE pure rule (docs/navigation/dock-loading.md, step 5) — this
  // component renders its answer and decides nothing itself. A Vibe "session" =
  // a workspace surface: the process's own dock (its ONE shell URL — vibe is a
  // view mode, not a URL family) OR a child tab opened from inside it. Null on
  // the bare home (centered prompt).
  const { layout, assetChatBeside, vibeSession } = useDockLayout();
  const { currentDock, windowMode } = useDockNavigation();

  // The global tab strip is drawn HERE, once, above every layout — a Vibe tab is a
  // tab like any other, and one owner means switching between a Vibe tab and a
  // terminal tab never remounts the strip (ContentPanels below see
  // `TabStripOwnedAbove` and don't draw their own). The Vibe home (new chat / no
  // process) is the tabless open screen; the win/ focus layout has no strip. A
  // session of a vibe-only agent has none either: its own Close stands in for the X.
  const fullScreen = useTabFullScreen((s) => s.on);

  // Only while a workspace shows it: out of Vibe the session is a plain tab under the strip.
  const vibeOnly = !!useVibeOnlyAgent(layout === DockLayout.CONTENT ? null : vibeSession?.processId);
  const mobile = useIsMobile() && !windowMode && !fullScreen && !vibeOnly;
  const panel = mobile ? mobilePanel(currentDock) : null;
  const primary = mobile && hasMobileHeader(currentDock?.viewType);
  const showNavigation = mobile && (panel || primary || currentDock?.viewType === ViewType.HOME);
  const stripEligible = !windowMode && !vibeOnly && currentDock?.page !== PageId.HUB;
  const framedByStrip =
    stripEligible &&
    layout !== DockLayout.VIBE_NEW_CHAT &&
    layout !== DockLayout.VIBE_NO_PROCESS;

  // A phone (below md) is one pane: the nav bar, rail, tab strip and footer are desktop chrome, and
  // `PhoneTopBar` stands in for them. CSS only — nothing unmounts, and at md and up nothing changes.
  const phoneChrome = 'contents max-md:hidden';
  // Unless the view draws its own phone header (`ViewerMeta.phoneHeader`).
  const ownsPhoneHeader = VIEWER_REGISTRY[currentDock?.viewType as ViewType]?.phoneHeader === 'own';

  return (
    /* `flex-col` on the provider's own root (it appends className to a flex div)
       rather than a wrapper of our own: that makes the navigation bar the app's
       REAL top — full window width, above the rail as well as the content. Its
       predecessor was rendered inside each home page, which put it below the
       rail's top edge and made it vanish on every non-home route. Neither the
       runtime signal nor the back button may depend on where you navigated.
       One mount, one place. */
    <SidebarProvider defaultOpen={false} className="h-full !min-h-0 flex-col overflow-hidden bg-background">
      {/* One rail list for the icon rail and the phone menu. */}
      <RailEntriesProvider>
        <div className={phoneChrome}>
          <TopNavBar />
        </div>
        {mobile && !dataContext.caps.localFiles && (
          <Suspense fallback={null}>
            <OpenComputers />
          </Suspense>
        )}
        {!panel && !primary && !ownsPhoneHeader && <PhoneTopBar />}
        <PhoneMenu />
        <div
          data-testid="flow-page"
          data-mobile-panel={panel ?? undefined}
          className="flex min-h-0 w-full flex-1 overflow-hidden"
        >
          {/* Collapsed Icon Sidebar (~50px wide) */}
          <div className={phoneChrome}>
            <CollapsedSidebar />
          </div>

          {/* Main Content Area. min-w-0 is load-bearing: without it this
              flex-row child sizes to max-content and the unified tab strip
              (dozens of chips) blows the column out to thousands of px,
              pushing the right arrow / close-all / opener toolbar off-screen. */}
          <div className="flex min-w-0 flex-1 flex-col">
            {stripEligible && (
              <div className={framedByStrip ? phoneChrome : 'hidden'}>
                <UnifiedTabStrip shortcuts={framedByStrip} />
              </div>
            )}
            <TabStripOwnedAbove.Provider value={framedByStrip}>
              <div
                data-testid="tab-content-area"
                className={
                  fullScreen
                    ? `${FULL_SCREEN} overflow-hidden`
                    : `flex-1 overflow-hidden ${framedByStrip ? 'border-t border-border' : ''}`
                }
              >
                {fullScreen && <TabFullScreenExit />}
                <PrimaryContentRegion>
                  {layout === DockLayout.ASSET_WORKSPACE ? (
                    <Suspense fallback={<ScreenLoading />}>
                      <AssetVibeWorkspace chatBeside={assetChatBeside} session={vibeSession} />
                    </Suspense>
                  ) : layout === DockLayout.VIBE_WORKSPACE && vibeSession ? (
                    <Suspense fallback={<ScreenLoading />}>
                      <VibeWorkspace session={vibeSession} />
                    </Suspense>
                  ) : layout === DockLayout.VIBE_NO_PROCESS ? (
                    <Suspense fallback={<ScreenLoading />}>
                      <VibeNoProcessWorkspace />
                    </Suspense>
                  ) : layout === DockLayout.VIBE_NEW_CHAT ? (
                    <VibeNewChat />
                  ) : (
                    <ContentPanel />
                  )}
                </PrimaryContentRegion>
              </div>
            </TabStripOwnedAbove.Provider>

            <div className={phoneChrome}>
              <Footer />
            </div>
          </div>
          {panel && (
            <div className="mobile-overlay">
              <Suspense fallback={<ScreenLoading />}>{panel === 'chats' ? <MobileChats /> : <MobileMore />}</Suspense>
            </div>
          )}
        </div>
        {showNavigation && <MobileNavigation />}
      </RailEntriesProvider>
    </SidebarProvider>
  );
}
