import { ScreenLoading } from '@src/components/ui/screen-loading';
import AgentLayout from '@src/components/agent-layout/agent-layout';
import ErrorScreen from '@src/components/agent-layout/error-screen/error-screen';
import { FloatingChatWindow } from '@src/components/floating-chat';
import { WizardHost } from '@src/components/wizard/WizardHost';
import { PooledTerminals } from '@src/pages/flow-page/pooled-terminals';
import { SessionTransportSync } from '@src/pages/flow-page/session-transport-sync';
import { AppPool } from '@src/components/app-pool/AppPool';
// `WorkflowTracePreviewPage` was a dev-only standalone preview that bypassed
// the entity layer. Removed.
import { BASE_PATH } from '@src/constants/basePath';
import { loadDiscover, loadDiscoverDetail } from '@src/routes/loaders/load-discover';
import FlowPage from '@src/pages/flow-page/flow-page';
import NotFound from '@src/pages/NotFound';
import App from '@src/App';
import { markdownRedirectTarget, skillsRedirectTarget } from '@src/navigation/dead-route-redirects';
import { devToDockPath } from '@src/navigation/url-builder';
import {
  createBrowserRouter,
  createRoutesFromElements,
  Navigate,
  Outlet,
  Route,
  useLocation,
  useParams,
  type ShouldRevalidateFunctionArgs,
} from 'react-router';
import { bindHistoryPosition } from '@src/navigation/history-position-store';
import { sinceTabSwitch } from '@src/navigation/tab-switch-state';
import { toplog } from '@sdk';
import { lazy, Suspense, useEffect } from 'react';

// Non-dock routes are lazy-loaded so /dock/shell cold loads don't pull entry,
// discover, dev, or keychain-approval module trees on boot.
const ApiKeysView = lazy(() =>
  import('@src/components/api-keys-view/api-keys-view').then((m) => ({ default: m.ApiKeysView })),
);
const DeveloperLayout = lazy(() => import('@src/components/developer-layout/developer-layout'));
const HooksView = lazy(() => import('@src/components/hooks-view/hooks-view').then((m) => ({ default: m.HooksView })));
const SessionsView = lazy(() =>
  import('@src/components/sessions-view/sessions-view').then((m) => ({ default: m.SessionsView })),
);
const DiscoverPage = lazy(() => import('@src/pages/discover-page/discover-page'));
const DiscoverDetailPage = lazy(() => import('@src/pages/discover-page/DiscoverDetailPage'));
const FocusLayout = lazy(() => import('@src/pages/flow-page/FocusLayout'));
const KeychainApproval = lazy(() => import('@src/pages/keychain-approval'));
const InvitePage = lazy(() => import('@src/pages/entry/InvitePage'));
const WrongAccountPage = lazy(() => import('@src/pages/entry/WrongAccountPage'));
const MessageLanding = lazy(() => import('@src/pages/entry/MessageLanding'));
const LaunchLanding = lazy(() => import('@src/pages/entry/LaunchLanding'));
const OpenSandboxLanding = lazy(() => import('@src/pages/entry/OpenSandboxLanding'));
const OpenPcLanding = lazy(() => import('@src/pages/entry/OpenPcLanding'));
const InstallLanding = lazy(() => import('@src/pages/entry/InstallLanding'));
const EntityLanding = lazy(() => import('@src/pages/entry/EntityLanding'));
const ProjectShareLanding = lazy(() => import('@src/pages/entry/ProjectShareLanding'));
const DiagnosisRequestLanding = lazy(() => import('@src/pages/entry/DiagnosisRequestLanding'));
const ServiceEndpointLanding = lazy(() => import('@src/pages/entry/ServiceEndpointLanding'));
const HubOnly = lazy(() => import('@src/pages/entry/entry-shell').then((m) => ({ default: m.HubOnly })));

/**
 * Root-level `/dev/<anything-not-main-or-hooks>` URLs forward to `/dock/<same>`.
 *
 * Why: url-builder.ts and DockPointer treat `dock` and `dev` as interchangeable
 * layout keywords (see parseDockUrl), so users land here from copy/paste,
 * stale links, or hand-typed URLs. Without this redirect, the root catch-all
 * NotFound swallows them — surprising and unhelpful.
 */
/**
 * `/dock/skills` — the standalone Skills view was folded into the Assets
 * browser. Without this the slug falls through to the full Home dashboard, so
 * a stale link silently lands somewhere unrelated rather than where it says.
 * `ViewType.SKILLS` stays in the SDK enum for persisted-DockPointer
 * back-compat; only the route-level redirect is added here. The target comes
 * from the DockPointer grammar, never hand-concatenated.
 */
function SkillsRedirect() {
  return <Navigate to={skillsRedirectTarget()} replace />;
}

/**
 * `/dock/markdown/<id>` — a bare markdown pointer renders an empty "No
 * markdown file selected" state. Redirect to the canonical asset-editor URL,
 * or NotFound when `<id>` cannot form a valid markdown TypeId.
 */
function MarkdownRedirect() {
  const { id } = useParams();
  const target = markdownRedirectTarget(id);
  return target ? <Navigate to={target} replace /> : <NotFound />;
}

function DevToDockRedirect() {
  const location = useLocation();
  const target = `${devToDockPath(location.pathname)}${location.search}${location.hash}`;
  return <Navigate to={target} replace />;
}

/**
 * Root layout — sits inside the loader-gated subtree so `<App>` and every
 * entity-touching hook it contains (useAuth, useGlobalEvents, …) only mount
 * after `loadRoot` has resolved (i.e. SDK schemas + bootstrap are ready).
 *
 * `<FloatingChatWindow>` lives here because its descendants call
 * react-router hooks (`useNavigate()`); placing it inside `<App>` keeps it
 * below `<RouterProvider>` while still letting `FloatingChatProvider` (in
 * `<App>`) own the open/close state across route changes.
 */
function RootLayout() {
  // `tab_switch` paint point for EVERY tab kind — home, the dock, the `/win`
  // focus window: this is the one parent of every body, and a parent's effect
  // runs after its children committed, so the rAF lands on the first frame that
  // shows the new URL. Kinds with async content (terminal replay, chat
  // history…) add their own `ready` line.
  const { pathname, search } = useLocation();
  useEffect(() => {
    if (!toplog.isOn('tab_switch')) return;
    const [, layout, viewType] = pathname.split('/');
    const frame = requestAnimationFrame(() => {
      toplog.log('tab_switch', `painted ${sinceTabSwitch()} kind=${viewType || layout || 'home'} path=${pathname}`);
    });
    return () => cancelAnimationFrame(frame);
  }, [pathname, search]);

  return (
    <App>
      <Suspense fallback={<div className="h-screen"><ScreenLoading /></div>}>
        <Outlet />
      </Suspense>
      <WizardHost />
      <FloatingChatWindow />
      {/* Every terminal runtime lives here, above every layout, for the life of its
          tab — a layout swap moves a terminal, it never rebuilds one
          (docs/navigation/dock-loading.md, I6). */}
      <PooledTerminals />
      <SessionTransportSync />
      <AppPool />
    </App>
  );
}

// Import loaders
import { loadHomePage } from './routes/loaders/home-loader';
import { loadAgentApp } from './routes/loaders/main-loader';
import { loadRoot } from './routes/loaders/root-loader';
import { redirectHistoryStrategy } from './routes/loaders/redirect-history';

function shouldRevalidateDock({ currentUrl, nextUrl, defaultShouldRevalidate }: ShouldRevalidateFunctionArgs): boolean {
  if (
    // The dock loader (`loadAgentApp` → `loadDockPointer`) is the single writer
    // of URL-derived context — project, process, conversation, asset, … — and
    // it lives on the PARENT `dock` route, which React-Router won't revalidate
    // when only the child splat changes. So any change to the dock/win URL must
    // force it to re-run, for EVERY view type (not just `shell`): otherwise a
    // client-side switch (e.g. project→project via the chip) moves the URL but
    // leaves `dataContext` pointing at the previously-loaded entity.
    // win/ mirrors dock/ (tab-management.md Part 3 §7): same loaders.
    /\/(?:dock|win)(?:\/|$)/.test(nextUrl.pathname) &&
    (currentUrl.pathname !== nextUrl.pathname || currentUrl.search !== nextUrl.search)
  ) {
    return true;
  }

  return defaultShouldRevalidate;
}

export const router = createBrowserRouter(
  createRoutesFromElements(
    <Route
      path="/"
      element={<RootLayout />}
      loader={loadRoot}
      // `loadRoot` is init-once (see its header). React-Router re-runs a loader whenever
      // the search string changes — and the first tab switch after a page load does
      // change it (`?viewMode=…&scope-…` → `?scope-…&viewMode=…`). Re-running it
      // re-activates the SAME locale, Lingui announces a change, and every i18n consumer
      // re-renders past its `memo`: a 900-row chat took 2.7 s (FLOWPAD-2193). A loader that
      // failed still re-runs — its data is `undefined`, which RR treats as never loaded.
      shouldRevalidate={() => false}
      errorElement={<ErrorScreen />}
      HydrateFallback={() => (
        <div className="flex min-h-screen items-center justify-center">
          <div className="h-12 w-12 animate-spin rounded-full border-b-2 border-ring"></div>
        </div>
      )}
    >
      {/* Root and /main routes use DeveloperLayout */}

      {/* Shared shell for Home (`/`) and Dock (`/dock/:viewType/*`): one AgentLayout
          and one FlowPage mount, so navigating between Home and any dock tab never
          unmounts TopNavBar / RuntimeChip or drops open popover state mid-transition. */}
      <Route element={<AgentLayout />} errorElement={<ErrorScreen />}>
        <Route element={<FlowPage />}>
          <Route index element={null} loader={loadHomePage} />
          <Route path="dock" loader={loadAgentApp} shouldRevalidate={shouldRevalidateDock}>
            <Route path=":viewType" element={null} />
            <Route path=":viewType/*" element={null} />
          </Route>
        </Route>
        {/* Static /dock redirect leaves sit outside FlowPage (which renders no Outlet)
            so redirects and /dock/markdown/<invalid>'s NotFound render directly. */}
        <Route path="dock" loader={loadAgentApp} shouldRevalidate={shouldRevalidateDock}>
          <Route index element={<Navigate to="/" replace />} />
          {/* Dead/legacy slugs → canonical asset routes. Static segments outrank
              the `:viewType` dynamic match. */}
          <Route path="skills" element={<SkillsRedirect />} />
          <Route path="markdown/:id" element={<MarkdownRedirect />} />
        </Route>
      </Route>
      {/* Legacy hub-console deep links → the hub page's dock URLs, so old
          bookmarks/links keep working after the console is retired. (On a
          desk-only server these targets get bounced back to /dock/home by the
          main-loader supported_pages guard, so they're harmless there.) */}
      <Route path="organization" element={<Navigate to="/dock/hub/worldview/organization" replace />} />
      <Route path="org-graph" element={<Navigate to="/dock/hub/worldview/world" replace />} />
      {/* Discover — full-page asset marketplace. Sits inside RootLayout (so
          loadRoot/auth/theme gate it) but OUTSIDE AgentLayout/FlowPage, so it
          renders full-screen with its own chrome (no sidebar/tab strip). */}
      <Route path="discover" element={<DiscoverPage />} loader={loadDiscover} />
      <Route path="discover/:typeid" element={<DiscoverDetailPage />} loader={loadDiscoverDetail} />
      {/* Entry journeys — full-screen pages the hub BACKEND sends users to
          (invite emails, accept-flow redirects, post-accept landings). Inside
          RootLayout so initSdk/bootstrap has run, outside the dock subtrees so
          loadAgentApp's supported_pages redirect never touches them. */}
      <Route path="invite/:token" element={<InvitePage />} />
      <Route path="wrong_account" element={<WrongAccountPage />} />
      <Route path="flow_message/:messageId" element={<MessageLanding />} />
      {/* One-click "try this repo": /launch?repo=<git url> asks before it
          launches anything (the link came from outside the app). */}
      {/* Where a sandbox share invitation lands: says "preparing" and then
          goes, instead of a blank tab or a hunt for the card.
          Addressed `<entity type>/<id>` like `flow_message/:messageId` above —
          and it is the URL the hub's own `build_entity_url` already emits as the
          post-accept landing, so nothing has to steer the invitation here. */}
      <Route path="compute_node/:nodeId" element={<OpenSandboxLanding />} />
      <Route path="launch" element={<LaunchLanding />} />
      {/* An agent's public deployment: a visitor's invite code opens that code's own sandbox. */}
      <Route path="open-pc/:agentId" element={<OpenPcLanding />} />
      <Route path="install" element={<InstallLanding />} />
      {/* Project share landing: `Project.share` sets it as the invitation's `callback_override`. */}
      <Route
        path="project/:projectId"
        element={
          <HubOnly>
            <ProjectShareLanding />
          </HubOnly>
        }
      />
      {/* Where a diagnosis request's "a run came back" email lands (the hub's `build_entity_url`). */}
      <Route
        path="diagnosis_request/:requestId"
        element={
          <HubOnly>
            <DiagnosisRequestLanding />
          </HubOnly>
        }
      />
      {/* Where a shared app's link lands: its "Open" goes into the app, not to the endpoint's record. */}
      <Route
        path="service_endpoint/:endpointId"
        element={
          <HubOnly>
            <ServiceEndpointLanding />
          </HubOnly>
        }
      />
      {/* Generic landing for the hub's post-accept `/<type>/<id>`; the static routes around it outrank it. */}
      <Route
        path=":entityType/:entityId"
        element={
          <HubOnly>
            <EntityLanding />
          </HubOnly>
        }
      />
      {/* win/ focus-window routes (tab-management.md Part 3 §7): mirror the
          dock routes — same loaders — but render the chrome-less FocusLayout
          so the routed view content is the entire window. */}
      <Route path="win" element={<AgentLayout />} loader={loadAgentApp} shouldRevalidate={shouldRevalidateDock}>
        <Route index element={<Navigate to="/" replace />} />
        <Route path=":viewType" element={<FocusLayout />} />
        <Route path=":viewType/*" element={<FocusLayout />} />
      </Route>
      <Route path="dev" element={<DeveloperLayout />} loader={loadAgentApp}>
        <Route index element={<SessionsView />} />
        <Route path="main" element={<SessionsView />} />
        <Route
          path="main/api-keys"
          element={
            <div className="h-full overflow-auto p-4">
              <ApiKeysView className="max-w-4xl" />
            </div>
          }
        />
        {/* Connections route hidden until OAuth flow is fully implemented */}
        <Route path="hooks" element={<HooksView />} />
        <Route path="*" element={<DevToDockRedirect />} />
      </Route>

      {/* Deep-link bridge: silently provisions keychain access (via
          secretApprovalGate.request) when the /auth/login_callback handler
          detects it isn't set up, then re-invokes the callback. */}
      <Route path="electron/keychain-approval" element={<KeychainApproval />} />

      {/* Global catch-all */}
      <Route path="*" element={<NotFound />} />
    </Route>,
  ),
  {
    basename: BASE_PATH,
    // I7: every loader redirect takes the place of the URL being loaded, and only that URL.
    dataStrategy: redirectHistoryStrategy,
  },
);

/**
 * The router is the sole event source for "where am I in history", which the
 * nav bar's Back/Forward buttons read. Bound here, at module scope, because by
 * this point `createBrowserHistory` has already stamped its initial `idx` — and
 * because subscribing here catches pops the app never initiated (browser chrome
 * buttons, the macOS swipe, the Electron mouse buttons) for free.
 */
bindHistoryPosition(router);

/**
 * `tab_switch` commit point: the router went loading → idle, i.e. every loader
 * of the navigation settled and the new URL is what renders. One line per
 * settled navigation; `painted` / `ready` follow from the views.
 */
let lastNavigationState = 'idle';
router.subscribe((state) => {
  const now = state.navigation.state;
  if (now === 'idle' && lastNavigationState !== 'idle' && toplog.isOn('tab_switch')) {
    toplog.log(
      'tab_switch',
      `committed ${sinceTabSwitch()} action=${state.historyAction} path=${state.location.pathname} error=${state.errors ? 'yes' : 'no'}`,
    );
  }
  lastNavigationState = now;
});
