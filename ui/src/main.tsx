import '@src/i18n-init';
import { connectionManager, offlineTagFollows, setLaunchSurface, toplog } from '@sdk';
import { sdkConfig } from '@sdk/config/index';
import { initDesktopBackend } from '@sdk/config/desktop';
import '@src/styles/index.css';
import { ThemeProvider } from 'next-themes';
import React from 'react';
import ReactDOM from 'react-dom/client';
import { RouterProvider } from 'react-router';
import '@src/contexts/view-mode-context';
import { initLocale } from '@src/contexts/locale-context';
import { LocaleProviders } from '@src/contexts/LocaleProviders';
import { ErrorDetailsDialog } from '@src/notifications';
import { AskForHelpHost } from '@src/components/help/AskForHelpHost';
import { VersionChoiceHost } from '@src/components/version-choice/VersionChoiceHost';
import '@src/tabs/agentic-process-tab-adapter';
import { router } from './router';
import { NavigationActions } from '@src/navigation/NavigationActions';
import { skipSubFrameLoading } from '@src/navigation/skip-sub-frame-loading';
import { sinceTabSwitch } from '@src/navigation/tab-switch-state';
import { hearEscapeFromFrames } from '@src/lib/frame-escape';
import { installPageHealth } from '@src/lib/page-health';
import { installMacLineKeys } from '@src/lib/mac-line-keys';
import { reportError, startSentryReaction } from '@src/telemetry/sentry';
import { desktopShell } from './hooks/use-mobile';
import { trackKeyboardInset } from './components/phone-shell/keyboard-inset';
import './styles/highlightjs.css';

function defineGlobals() {
  void import('@sdk').then((sdk) => {
    (window as any).AgenticProcess = sdk.AgenticProcess;
    (window as any).Shell = sdk.Shell;
  });
  (window as any).__flowpadRouter = router;
}

// NOTE: the renderer deliberately does NOT bind the X1/X2 mouse buttons.
// The Electron main process is the single navigator for them
// (`electron/main.js`: macOS `input-event` + `swipe`, Windows/Linux
// `app-command`). A renderer-side `mouseup` button 3/4 handler used to exist
// here on the assumption that macOS never delivers the raw button to the web
// layer — false on hardware that sends a real X1: BOTH fired and one press
// stepped history twice. One gesture, one navigator.

// Ground-truth trace of every history transition the renderer sees — fires for
// real back/forward (browser, Electron gesture, mouse buttons) AND for the
// synthetic popstate that NavigationActions.commitBrowserNavigation dispatches
// after a pushState. A single "back" gesture that produces two of these (or a
// did-navigate pair in the Electron `[nav]` log) is the double-navigation bug.
function bindNavigationTrace() {
  window.addEventListener('popstate', (e) => {
    toplog.log('navigation', 'popstate', {
      url: location.pathname + location.search,
      state: e.state,
      historyLen: window.history.length,
    });
    // A real history step — the nav bar's Back/Forward, the browser, the
    // Electron gesture — starts a tab switch. Our own synthetic popstate
    // (commitDetached) is untrusted and already logged its start.
    if (e.isTrusted) NavigationActions.logTabSwitchStart('popstate', null);
  });
}

// Anything thrown outside a React boundary or a loader — a rejected promise in a
// mount effect, a throw in a timer — shows up only here. Attributed to the switch
// in flight so a broken tab's error lands in its own trail.
function bindUncaughtErrorTrace() {
  window.addEventListener('error', (e) => {
    // Chrome reports a ResizeObserver callback that resized its own target as
    // an error with no Error attached; xterm's fit does that on every resize.
    // It is a notification, not a failure, and would flood the trail.
    if (!toplog.isOn('tab_switch') || (!e.error && e.message.startsWith('ResizeObserver loop'))) return;
    toplog.log('tab_switch', `uncaught ${sinceTabSwitch()} kind=error err:`, e.error ?? e.message);
  });
  window.addEventListener('unhandledrejection', (e) => {
    if (toplog.isOn('tab_switch'))
      toplog.log('tab_switch', `uncaught ${sinceTabSwitch()} kind=rejection err:`, e.reason);
  });
}

// Resolve backend URL from Electron IPC before rendering (no-op in browser).
// `<App>` is intentionally NOT wrapped here — it lives inside the router's
// loader-gated subtree (see `RootLayout` in `router.tsx`) so its hooks only
// mount after `loadRoot` has finished `initSdk()`.
async function init() {
  // Every process this app launches is an app launch — the backend gives it the
  // COMMON_UI system-prompt layer (`common_ui.md`). Set before anything can launch.
  setLaunchSurface('app');
  defineGlobals();
  bindNavigationTrace();
  bindUncaughtErrorTrace();
  hearEscapeFromFrames();
  installPageHealth();
  installMacLineKeys();
  offlineTagFollows(connectionManager);
  // Follows the bootstrap `initSdk` stores (and every later write) — it never fetches anything.
  startSentryReaction();
  document.documentElement.toggleAttribute('data-desktop-shell', desktopShell);
  await initDesktopBackend(sdkConfig);
  // Seed toplog state + subscribe to live tag toggles. Without this the
  // frontend `toplog.log(...)` calls (incl. the `navigation` tag) are no-ops
  // because the in-memory state never mirrors the backend. Idempotent; the GET
  // runs after the backend URL is resolved by initDesktopBackend above.
  void toplog.bootstrap();
  // Resolve + activate the locale and set `<html lang/dir>` BEFORE first paint
  // so there's no flash of wrong-language / wrong-direction content.
  await initLocale();
  trackKeyboardInset();

  const viewRouter = skipSubFrameLoading(router);

  ReactDOM.createRoot(document.getElementById('root')!).render(
    <React.StrictMode>
      <ThemeProvider attribute="class" defaultTheme="dark" enableSystem disableTransitionOnChange>
        <LocaleProviders>
          <RouterProvider
            router={viewRouter}
            // A navigation commits at once. As a React transition it kept the page being left on screen, and
            // clickable, for up to half a second after the URL had moved.
            unstable_useTransitions={false}
            onError={(error) => {
              console.error('Error loading session:', error);
              reportError(error, 'router');
              toplog.log('tab_switch', `error ${sinceTabSwitch()} sink=router_on_error err:`, error);
            }}
          />
          {/* Outside the router on purpose: the root `errorElement`
              (`<ErrorScreen/>`) REPLACES `<RootLayout>`, so anything mounted
              inside `<App>` is gone exactly when a route blows up — which is
              when the error screen's stethoscope needs this host. One instance
              here serves both the app and every error boundary. */}
          <AskForHelpHost />
          <VersionChoiceHost />
          <ErrorDetailsDialog />
        </LocaleProviders>
      </ThemeProvider>
    </React.StrictMode>,
  );
}

void init();
