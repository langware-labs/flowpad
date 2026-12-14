import '@src/styles/highlightjs.css';
import { useAsyncSdkInit } from '@src/hooks/use-async-sdk-init';
import { trackEvent } from '@src/utils/analytics';
import { loadGoogleTagManager } from '@src/utils/google-tag-manager';
import { settleHeldSignUp, trackSignUpWhenConsented } from '@src/utils/pending-signup';
import { config, dataContext, navigator } from '@sdk';
import { useLocation } from 'react-router';
import { useAuth, useGlobalEvents } from '@sdk/react/hooks';
import { HarnessCapabilitiesProvider } from '@src/contexts/HarnessCapabilitiesContext';
import { TooltipProvider } from '@src/components/ui/tooltip';
import { QueryClientProvider } from '@tanstack/react-query';
import { NotificationOutlet, NotificationCommandBridge, initNotificationIngest } from '@src/notifications';
import { flushAgentAutoLaunchWarning } from '@src/agents/agent-auto-launch-warning';
import { ActivityProgressModalRoot } from '@src/components/search-index/ActivityProgressModalRoot';
import { ActivityDetailsModalRoot } from '@src/components/footer/ActivityDetailsModal';
import { WikiModalRoot } from '@src/components/wiki-tip/WikiModalRoot';
import { RunPreviewRoot } from '@src/components/runs/RunPreviewRoot';
import { FilePreviewRoot } from '@src/components/file-preview/FilePreviewRoot';
import { DeleteAssetModal } from '@src/components/assets/delete-asset-modal';
import { InputPromptModal } from '@src/components/ui/input-prompt-modal';
import { ImageAnnotatorRoot } from '@src/components/image-annotator/image-annotator-store';
import { memo, useEffect, useRef } from 'react';
import { OAuthCodeFlowModal } from '@src/components/oauth/OAuthCodeFlowModal';
import { GitHubDeviceFlowModal } from '@src/components/oauth/GitHubDeviceFlowModal';
import { HarnessLoginModalRoot } from '@src/components/harness-login/HarnessLoginModal';
import { LaunchFailureRoot } from '@src/components/launch-failure/LaunchFailureCard';
import { UpgradeScreenRoot } from '@src/components/upgrade/UpgradeScreen';
import { HarnessSignInDialogRoot } from '@src/components/harness-login/HarnessSignInDialog';
import { ProjectLoadDialogRoot } from '@src/components/project-setup/ProjectLoadDialog';
import { ProjectSetupDialogRoot } from '@src/components/project-setup/ProjectSetupDialog';
import { SourceSetupDialogRoot } from '@src/components/setup-wizard/SourceSetupDialog';
import { MissingDependenciesDialogRoot } from '@src/components/project-home/MissingDependenciesDialog';
import MigrateLegacyKeychain from '@src/components/migrate-legacy-keychain';
import { SessionTakenOverOverlay } from '@src/components/session-taken-over-overlay';
import { SnifferActiveNotice } from '@src/components/hooks/SnifferActiveNotice';
import { SnifferProvider } from '@src/contexts/SnifferContext';
import { RagRootsProvider } from '@src/hooks/use-rag-roots';
import { FloatingChatProvider } from '@src/components/floating-chat';
import { usePresenceReporter } from '@src/hooks/use-presence-reporter';
import { useKeepAliveReporter } from '@src/hooks/use-keep-alive-reporter';
import { useUiCommandListener } from '@src/hooks/use-ui-command-listener';
import { useShowTargetListener } from '@src/hooks/use-show-target-listener';
import { useSyncOsBadge } from '@src/hooks/useStreamInboxManager';
import { Spotlight, useSpotlightHotkey } from '@src/components/spotlight';
import { JourneyController } from '@src/journey/JourneyController';
import { IncomingDeepLink } from '@src/components/task-receive/IncomingDeepLink';
import { UiTagEmitter } from '@src/tags/ui.onTag';
import { TagHighlightObserver } from '@src/tags/highlight.onTag';
import { useDockViewModeOverrideSync } from '@src/contexts/view-mode-context';
import { isHubOnly } from '@src/navigation/hub-runtime';

import { queryClient } from '@sdk/lazy';
import { PrimaryContentProvider } from '@sdk/react/primary-content';
import { AddAssetDialogRoot } from '@src/components/install/AddAssetDialog';
import { AskModalRoot } from '@src/components/ask/AskModal';
import { WizardPopupRoot } from '@src/components/assets/editor/wizard/WizardPopupRoot';
import { FirstRunGateRoot } from '@src/components/setup-incomplete/first-run-gate';
import { UiActionRoot } from '@src/navigation/UiActionRoot';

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
  // OS dock/launcher badge = the backend-owned StreamInboxManager.unread (state,
  // not a notification event) — mounted once, next to the WS listeners.
  useSyncOsBadge();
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
  // On each route: a sign-up that landed on a page without GTM can reach one in-app.
  useEffect(() => settleHeldSignUp(), [pathname, search]);
  // On the route, not at page start: the login callback lands on `/`, which redirects to the hub home.
  useEffect(() => loadGoogleTagManager(pathname, search), [pathname, search]);
  return null;
};

// Component that handles auth logic.
// Memoized and free of `useLocation()` so route navigations (which update
// `PrimaryContentProvider`'s `navigationKey` in `App`) do not re-render all
// global modal/overlay roots and top-level context providers on every click.
const AppContent = memo(function AppContent({ children }: { children: React.ReactNode }) {
  useAsyncSdkInit();
  const { user, someone } = useAuth();
  const analyticsTrackingRef = useRef(false);

  // Wire all WS-driven notifications (hub errors, bootstrap notice, skill/task badges).
  useEffect(() => {
    const cleanup = initNotificationIngest();
    // A load-time resolver (agent auto-launch) cannot toast before the outlet
    // exists; it stashes, and this is the flush.
    flushAgentAutoLaunchWarning();
    return cleanup;
  }, []);

  // Visitor is now handled by bootstrap - no need for ensureVisitor()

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

  // The desktop's own dialogs; the hub runtime has none of their APIs.
  const desk = !isHubOnly();

  return (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <NotificationOutlet />
        <NotificationCommandBridge />
        <DeleteAssetModal />
        <InputPromptModal />
        <ImageAnnotatorRoot />
        <Spotlight />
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
        <RunPreviewRoot />
        <FilePreviewRoot />
        {/* A ComputeOp `ask` raised on this live tab — see `use-ui-command-listener`.
            Mounted at the root like every other global overlay, so it opens over
            whatever page is showing rather than replacing it. */}
        <AskModalRoot />
        {/* A popup wizard (first-run setup) shown over the current page, which stays as it was. */}
        <WizardPopupRoot />
        {/* A project setup held for first-run setup carries on once that wizard is all green. */}
        <FirstRunGateRoot />
        <GlobalEvents />
        {/* One-click install from the hub lands here — desktop only (it writes files). */}
        {desk && <AddAssetDialogRoot />}
        <GitHubDeviceFlowModal />
        <OAuthCodeFlowModal />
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
            <ProjectSetupDialogRoot />
            <ProjectLoadDialogRoot />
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
              <FloatingChatProvider>{children}</FloatingChatProvider>
            </RagRootsProvider>
          </SnifferProvider>
        </HarnessCapabilitiesProvider>
      </TooltipProvider>
    </QueryClientProvider>
  );
});

const App = ({ children }: { children: React.ReactNode }) => {
  const location = useLocation();
  return (
    <PrimaryContentProvider navigationKey={location.key}>
      <AppContent>{children}</AppContent>
    </PrimaryContentProvider>
  );
};

export default App;
