/**
 * FocusLayout — the chrome-less host for the `win/` focus-window layout
 * (docs/tab-management.md Part 3 §7). Every dock/<viewType>/<pointer> has a
 * mirror win/<viewType>/<pointer> that renders here: same loaders, same view
 * component, but the tab content is the entire window — no sidebars, no
 * footer, no unified tab strip, no app chrome. A viewer whose registry
 * entry says `focusChrome: 'browser'` (a web app) keeps the top nav bar and
 * the footer.
 *
 * Panel rendering is reused from ContentPanel, which derives its chrome-less
 * mode from the URL (`windowMode`) itself — this file deliberately
 * duplicates nothing.
 *
 * No teardown handlers (§7, non-negotiable): window close relies on
 * disconnect-driven PTY detach. Never add a beforeunload shell-kill here —
 * it would tear down a shell the main window still shows.
 */
import { Footer } from '@src/components/footer';
import { TopNavBar } from '@src/components/top-nav-bar/TopNavBar';
import { SidebarProvider } from '@src/components/ui/sidebar';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { WindowTitle } from '@src/navigation/window-title';
import { VIEWER_REGISTRY } from '@src/types/ViewType';
import { ContentPanel } from './content-panel/content-panel';

export default function FocusLayout() {
  const { currentDock } = useDockNavigation();

  const viewType = currentDock?.viewType as keyof typeof VIEWER_REGISTRY | undefined;
  if (viewType && VIEWER_REGISTRY[viewType]?.focusChrome === 'browser') {
    return (
      <SidebarProvider defaultOpen={false} className="h-full !min-h-0 flex-col overflow-hidden bg-background">
        <TopNavBar />
        <div data-testid="focus-layout" className="min-h-0 w-full flex-1 overflow-hidden">
          <ContentPanel />
        </div>
        <Footer />
      </SidebarProvider>
    );
  }

  return (
    <div data-testid="focus-layout" className="h-full w-full overflow-hidden bg-background">
      {/* No nav bar here to set the OS title, so the window sets its own. */}
      <WindowTitle dock={currentDock} />
      <ContentPanel />
    </div>
  );
}
