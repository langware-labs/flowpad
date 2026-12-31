import '@src/styles/highlightjs.css';
import { useAsyncSdkInit } from '@src/hooks/use-async-sdk-init';
import { trackEvent } from '@src/utils/analytics';
import { loadGoogleTagManager } from '@src/utils/google-tag-manager';
import { settleHeldSignUp, trackSignUpWhenConsented } from '@src/utils/pending-signup';
import { config, dataContext, navigator, onDependencyLoaded } from '@sdk';
import { useLocation } from 'react-router';
import { useAuth, useGlobalEvents } from '@sdk/react/hooks';
import { HarnessCapabilitiesProvider } from '@src/contexts/HarnessCapabilitiesContext';
import { TooltipProvider } from '@src/components/ui/tooltip';
import { QueryClientProvider } from '@tanstack/react-query';
import { NotificationOutlet, NotificationCommandBridge, initNotificationIngest } from '@src/notifications';
import { registerTitle, registerWidget } from '@src/notifications/widget-registry';
import { flushAgentAutoLaunchWarning } from '@src/agents/agent-auto-launch-warning';
import { ActivityProgressModalRoot } from '@src/components/search-index/ActivityProgressModalRoot';
import { ActivityDetailsModalRoot } from '@src/components/footer/ActivityDetailsModal';
import { WikiModalRoot } from '@src/components/wiki-tip/WikiModalRoot';
import { useRunPreviewStore } from '@src/components/runs/run-preview';
import { FilePreviewRoot } from '@src/components/file-preview/FilePreviewRoot';
import { CloseRunningTabsDialog } from '@src/tabs/close-running-tabs';
import { DeleteAssetModal } from '@src/components/assets/delete-asset-modal';
import { InputPromptModal } from '@src/components/ui/input-prompt-modal';
import { ImageAnnotatorRoot } from '@src/components/image-annotator/image-annotator-store';
import { lazy, Suspense, useEffect, useRef } from 'react';
import { OAuthCodeFlowModal } from '@src/components/oauth/OAuthCodeFlowModal';
import { SignInNoticeModal } from '@src/components/oauth/SignInNoticeModal';
import { GitHubDeviceFlowModal } from '@src/components/oauth/GitHubDeviceFlowModal';
import { HarnessLoginModalRoot } from '@src/components/harness-login/HarnessLoginModal';
import { LaunchFailureRoot } from '@src/components/launch-failure/LaunchFailureCard';
import { UpgradeScreenRoot } from '@src/components/upgrade/UpgradeScreen';
import { HarnessSignInDialogRoot } from '@src/components/harness-login/HarnessSignInDialog';
import { openProjectLoad, useProjectLoadStore } from '@src/components/project-setup/project-load-store';
import { useProjectSetupStore } from '@src/components/project-setup/project-setup-store';
import { SourceSetupDialogRoot } from '@src/components/setup-wizard/SourceSetupDialog';
import { MissingDependenciesDialogRoot } from '@src/components/project-home/MissingDependenciesDialog';
import MigrateLegacyKeychain from '@src/components/migrate-legacy-keychain';
import { SessionTakenOverOverlay } from '@src/components/session-taken-over-overlay';
import { SnifferActiveNotice } from '@src/components/hooks/SnifferActiveNotice';
import { SnifferProvider } from '@src/contexts/SnifferContext';
import { RagRootsProvider } from '@src/hooks/use-rag-roots';
import { ShownTypesProvider } from '@src/hooks/use-shown-types';
import { FloatingChatProvider } from '@src/components/floating-chat/FloatingChatContext';
import { usePresenceReporter } from '@src/hooks/use-presence-reporter';
import { useKeepAliveReporter } from '@src/hooks/use-keep-alive-reporter';
import { useUiCommandListener } from '@src/hooks/use-ui-command-listener';
import { useShowTargetListener } from '@src/hooks/use-show-target-listener';
import { useSpotlightHotkey } from '@src/components/spotlight/useSpotlightHotkey';
import { useSpotlightStore } from '@src/store/use-spotlight-store';
import { JourneyController } from '@src/journey/JourneyController';
import { IncomingDeepLink } from '@src/components/task-receive/IncomingDeepLink';
import { UiTagEmitter } from '@src/tags/ui.onTag';
import { TagHighlightObserver } from '@src/tags/highlight.onTag';
import { useDockViewModeOverrideSync } from '@src/contexts/view-mode-context';
import { isHubOnly } from '@src/navigation/hub-runtime';

import { queryClient } from '@sdk/lazy';
import { PrimaryContentNavigation, PrimaryContentProvider } from '@sdk/react/primary-content';
import { AddAssetDialogRoot } from '@src/components/install/AddAssetDialog';
import { useAskModalStore } from '@src/components/ask/ask-modal-store';
import { WizardPopupRoot } from '@src/components/assets/editor/wizard/WizardPopupRoot';
import { FirstRunGateRoot } from '@src/components/setup-incomplete/first-run-gate';
import { UiActionRoot } from '@src/navigation/UiActionRoot';

// Heavy global modal roots stay off the cold boot module graph until opened,
// mirroring FilePreviewRoot: tiny store selectors live here while the modal
// trees (search, run execution panels, ask forms, project setup) load on demand.
const LazySpotlight = lazy(() => import('@src/components/spotlight/Spotlight').then((m) => ({ default: m.Spotlight })));
const LazyRunPreviewRoot = lazy(() =>
  import('@src/components/runs/RunPreviewRoot').then((m) => ({ default: m.RunPreviewRoot })),
);
const LazyAskModalRoot = lazy(() =>
  import('@src/components/ask/AskModal').then((m) => ({ default: m.AskModalRoot })),
);
const LazyProjectSetupDialogRoot = lazy(() =>
  import('@src/components/project-setup/ProjectSetupDialog').then((m) => ({ default: m.ProjectSetupDialogRoot })),
);
const LazyProjectLoadDialogRoot = lazy(() =>
  import('@src/components/project-setup/ProjectLoadDialog').then((m) => ({ default: m.ProjectLoadDialogRoot })),
);

// A message's arrival is the one notification with a widget in it: what the conversation's app puts there.
registerWidget(
  'conversation.message',
  lazy(() => import('@src/components/conversation/NotificationWidget').then((m) => ({ default: m.NotificationWidget }))),
);
registerTitle(
  'conversation.message',
  lazy(() => import('@src/components/conversation/NotificationWidget').then((m) => ({ default: m.NotificationTitle }))),
);

const SpotlightGate = () => {
  const open = useSpotlightStore((s) => s.open);
  if (!open) return null;
  return (
    <Suspense fallback={null}>
      <LazySpotlight />
    </Suspense>
  );
};

const RunPreviewGate = () => {
  const target = useRunPreviewStore((s) => s.payload);
  if (!target) return null;
  return (
    <Suspense fallback={null}>
      <LazyRunPreviewRoot />
    </Suspense>
  );
};

const AskModalGate = () => {
  const open = useAskModalStore((s) => s.open);
  const questionId = useAskModalStore((s) => s.payload);
  if (!open || !questionId) return null;
  return (
    <Suspense fallback={null}>
      <LazyAskModalRoot />
    </Suspense>
  );
};

const ProjectSetupDialogGate = () => {
  const payload = useProjectSetupStore((s) => s.payload);
  if (!payload) return null;
  return (
    <Suspense fallback={null}>
      <LazyProjectSetupDialogRoot />
    </Suspense>
  );
};

const ProjectLoadDialogGate = () => {
  const open = useProjectLoadStore((s) => s.open);
  const payload = useProjectLoadStore((s) => s.payload);
  useEffect(
    () =>
      onDependencyLoaded((dependency) => {
        if (dependency.project_id && dependency.lifecycle && dependency.lifecycle.state !== 'ready') {
          openProjectLoad({
            projectId: dependency.project_id,
            projectName: dependency.label || dependency.name,
            initial: dependency.lifecycle,
          });
        }
      }),
    [],
  );
  if (!open || !payload) return null;
  return (
    <Suspense fallback={null}>
      <LazyProjectLoadDialogRoot />
    </Suspense>
  );
};

// Bootstrap-error UX is handled by the router's root `errorElement`
// (`<ErrorScreen/>` in `router.tsx`). The root loader (`loadRoot`) re-throws
// service-unavailable / network / config errors before any React tree mounts,
// so a parallel inline error UI here is no longer needed.

// The default-harness capability is owned by `HarnessCapabilitiesProvider` below: it
// subscribes once and every consumer reads it from there. What is installed and signed in
// is the status record (`useStatusRecord`), pushed by the backend.

/**
 * The app's global listener mount: WS commands, presence, `flow show`, the OS
 * badge, hotkeys. Renders nothing.
 *
 * MODULE SCOPE ON PURPOSE. Declared inside `AppContent` it was a NEW component
 * identity on every render, so React unmounted and remounted the whole subtree
 * each time `AppContent` re-rendered (auth / SDK-init state). Every remount
 * re-ran these hooks' mount effects — which is how the notification-click
 * bridge reached 11 stacked listeners, and how the WS/presence subscriptions
 * were being torn down and rebuilt for no reason.
 */
const GlobalEvents = () => {
  void useGlobalEvents();
  usePresenceReporter();
  // Holds a hub sandbox awake while a person is using it — see the hook.
  useKeepAliveReporter();
  useUiCommandListener();
  // `flow show` outside vibe — mints the shown target as a tab beside the
  // calling process (never navigates). Vibe's own display surfaces own the
  // vibe branch, so this no-ops there.
  useShowTargetListener();
  useDockViewModeOverrideSync();
  useSpotlightHotkey();
  // Re-report browser_context (incl. the current URL) on every navigation.
  // The reporter's mobx autorun only fires on context-slot changes, so a
  // pure-URL move (e.g. leaving a conversation for Home) wouldn't otherwise
  // refresh the pathname the backend reads to tell what page is open. The query too:
  // `CurrentUrl` carries viewMode / scope / focus, which change without the path.
  const { pathname, search } = useLocation();
  useEffect(() => {
    dataContext.resendBrowserContext();
  }, [pathname, search]);
  return null;
};

const RouteAnalyticsEffects = () => {
  const { pathname, search } = useLocation();
  // On each route: a sign-up that landed on a page without GTM can reach one in-app.
  useEffect(() => settleHeldSignUp(), [pathname, search]);
  // On the route, not at page start: the login callback lands on `/`, which redirects to the hub home.
  useEffect(() => loadGoogleTagManager(pathname, search), [pathname, search]);
  return null;
};

/** Leaf: a background read that failed asks again once the next page has painted (`useAfterNavigation`). */
const BackgroundRetryOnNavigation = () => <PrimaryContentNavigation navigationKey={useLocation().key} />;

// Leaf for boot-time SDK prefetch + one-shot visit analytics so AppContent
// itself never subscribes to dataContext churn.
const AppBootEffects = () => {
  useAsyncSdkInit();
  const { user, someone } = useAuth();
  const analyticsTrackingRef = useRef(false);

  useEffect(() => {
    if (analyticsTrackingRef.current || !someone) return;
    analyticsTrackingRef.current = true;

    let eventName = 'visit';
    if (user) {
      if (navigator.checkAndRemoveQueryParam && navigator.checkAndRemoveQueryParam(config.LOGIN_QUERY_PARAM)) {
        eventName = 'login';
      } else if (navigator.checkAndRemoveQueryParam && navigator.checkAndRemoveQueryParam(config.SIGNUP_QUERY_PARAM)) {
        eventName = 'sign_up';
      }
    }

    // A sign-up happens once, on a first load where the cookie banner is usually unanswered.
    if (eventName === 'sign_up') {
      trackSignUpWhenConsented();
      return;
    }

    trackEvent({
      user_id: user?.id ?? null,
      event: eventName,
    });
  }, [someone, user]);

  return null;
};

// Component that handles auth logic
const AppContent = ({ children }: { children: React.ReactNode }) => {
  // Wire all WS-driven notifications (hub errors, bootstrap notice, skill/task badges).
  useEffect(() => {
    const cleanup = initNotificationIngest();
    // A load-time resolver (agent auto-launch) cannot toast before the outlet
    // exists; it stashes, and this is the flush.
    flushAgentAutoLaunchWarning();
    return cleanup;
  }, []);

  // The desktop's own dialogs; the hub runtime has none of their APIs.
  const desk = !isHubOnly();

  return (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <AppBootEffects />
        <RouteAnalyticsEffects />
        <NotificationOutlet />
        <NotificationCommandBridge />
        <DeleteAssetModal />
        <CloseRunningTabsDialog />
        <InputPromptModal />
        <ImageAnnotatorRoot />
        {/* What a smart-navigation action needs from the tree, and the dialogs it opens anywhere. */}
        <UiActionRoot />
        <UiTagEmitter />
        <TagHighlightObserver />
        <JourneyController />
        {/* `?action=open&…` — must be app-level: the app has several homes and a
            box opens on whichever the view mode picks. */}
        <IncomingDeepLink />
        <ActivityProgressModalRoot />
        <ActivityDetailsModalRoot />
        <WikiModalRoot />
        <RunPreviewGate />
        <FilePreviewRoot />
        {/* A ComputeOp `ask` raised on this live tab — see `use-ui-command-listener`.
            Mounted at the root like every other global overlay, so it opens over
            whatever page is showing rather than replacing it. */}
        <AskModalGate />
        {/* A popup wizard (first-run setup) shown over the current page, which stays as it was. */}
        <WizardPopupRoot />
        {/* A project setup held for first-run setup carries on once that wizard is all green. */}
        <FirstRunGateRoot />
        <GlobalEvents />
        {/* One-click install from the hub lands here — desktop only (it writes files). */}
        {desk && <AddAssetDialogRoot />}
        <GitHubDeviceFlowModal />
        <OAuthCodeFlowModal />
        <SignInNoticeModal />
        {/* Harness/LLM-keys setup is a desktop-only concern (local coding CLIs);
            it has no place in hub mode. */}
        {desk && <HarnessLoginModalRoot />}
        {/* A coding agent the server refused to start — one recovery card. */}
        {desk && <LaunchFailureRoot />}
        {/* Out of tokens: opened by the bus (`agent.no_token_source`) or by the chat's own card. */}
        <UpgradeScreenRoot />
        {desk && <HarnessSignInDialogRoot />}
        {desk && (
          <>
            <ProjectSetupDialogGate />
            <ProjectLoadDialogGate />
          </>
        )}
        {desk && <SourceSetupDialogRoot />}
        {/* A required dependency of the open project is not on this machine. */}
        {desk && <MissingDependenciesDialogRoot />}
        <MigrateLegacyKeychain />
        <SessionTakenOverOverlay />
        <SnifferActiveNotice />
        <HarnessCapabilitiesProvider>
          <SnifferProvider>
            <RagRootsProvider>
              <ShownTypesProvider>
                {/* In here: a result is drawn with its own icon. */}
                <SpotlightGate />
                <FloatingChatProvider>{children}</FloatingChatProvider>
              </ShownTypesProvider>
            </RagRootsProvider>
          </SnifferProvider>
        </HarnessCapabilitiesProvider>
      </TooltipProvider>
    </QueryClientProvider>
  );
};

const App = ({ children }: { children: React.ReactNode }) => {
  return (
    <PrimaryContentProvider>
      <BackgroundRetryOnNavigation />
      <AppContent>{children}</AppContent>
    </PrimaryContentProvider>
  );
};

export default App;
