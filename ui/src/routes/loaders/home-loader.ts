import { config, ContextEntitiesEnum, dataContext, initSdk, isHubOnly, PageId, TypeId } from '@sdk';
import { redirect, type LoaderFunctionArgs as LoaderArgs } from 'react-router';
import { TimeIt } from '@src/utils/timeit';
import { isDeepLinkAction } from '@src/navigation/inbound-link';
import { workspaceEntryDock } from './workspace-scope';
import { adoptScopeProject } from './load-dock-pointer';
import { DockPointer, VIEW_MODE_PARAM } from '@src/navigation/DockPointer';
import { registerLoadRedirect, runLoadRedirects } from './load-redirects';
// Side-effect import: features register their load-redirect resolvers here.
import '@src/journey/journey-load-redirect';
import '@src/agents/agent-auto-launch-redirect'; // after journeys: first redirect wins
import '@src/project-home-page/project-home-page-redirect'; // the Home button's `?homePage=open` target
import { endLaunch, forgetLastPlace, isSafeStart, lastPlaceRestoreRedirect } from '@src/tabs/last-tab-restore';

// Last, from this module's body — after the side-effect imports above have run —
// so every redirect the user or the app asked for on this load outranks it.
registerLoadRedirect('last_place', lastPlaceRestoreRedirect);

/**
 * Ensure compute node is loaded for the current project
 * The route loader owns project selection; initSdk only caches the default.
 */
async function ensureComputeNodeLoaded(): Promise<void> {
  if (dataContext.project && !dataContext.computeNode) {
    await dataContext.refreshProject();
  }

  if (!dataContext.computeNode) {
    const bootstrapNode = dataContext.bootstrapInfo?.default_compute_node;
    if (bootstrapNode?.id && bootstrapNode?.type) {
      await dataContext.setContextEntityTypeId(
        ContextEntitiesEnum.CurrentComputeNodeTypeId,
        new TypeId(bootstrapNode.type, bootstrapNode.id),
      );
    }
  }
}

export async function loadHomePage(args: LoaderArgs) {
  const { params } = args;
  const t = new TimeIt('Home load');

  // React Router runs root + child loaders in parallel; this idempotent
  // re-await on the memoised `initPromise` (see ts_sdk/src/main.ts:25-30)
  // guarantees schemas are registered before any entity construction in
  // the home view. Cheap on warm calls, the actual gate on cold load.
  await initSdk(params);
  t.time('initSdk');

  const url = new URL(args.request.url);

  // Hub page has no desktop home. When the served backend serves only the hub
  // (no `desk`), the index route lands on the hub's Stream Inbox — the first and default screen.
  // Only the login callback's marker comes along, for App to read after this
  // redirect. GA4 receives this page's URL, and the rest of a root query can carry
  // the visitor's details: Auth0's verification link lands here with its own.
  if (isHubOnly()) {
    const marker = [config.SIGNUP_QUERY_PARAM, config.LOGIN_QUERY_PARAM].find((name) => url.searchParams.has(name));
    // eslint-disable-next-line @typescript-eslint/only-throw-error
    throw redirect(`${DockPointer.forStreamInbox().withPage(PageId.HUB).toUrl('/')}${marker ? `?${marker}` : ''}`);
  }

  const dock = DockPointer.root().withOptionsFromUrl(`${url.pathname}${url.search}`);

  const workspaceEntry = await workspaceEntryDock(dock);
  if (workspaceEntry) {
    // eslint-disable-next-line @typescript-eslint/only-throw-error
    throw redirect(workspaceEntry.toUrl(url.pathname));
  }

  // The home has no view mode — it is the one open screen. An address that still
  // carries one (an old bookmark, a history entry from before) is canonicalized
  // to the plain home, so no entry can show a second home.
  //
  // The plain home takes the stale URL's place (I7), so no entry re-runs this
  // loader and redirects forward again.
  //
  // FIRST, before any awaited work: this throw discards the rest of the pass and
  // the router re-runs the whole matched loader tree on the canonical URL.
  if (url.searchParams.has(VIEW_MODE_PARAM)) {
    // eslint-disable-next-line @typescript-eslint/only-throw-error
    throw redirect(dock.toUrl(url.pathname));
  }

  await ensureComputeNodeLoaded();
  t.time('ensureComputeNode');

  // `/?scope-…` means what `/dock/home?scope-…` meant: the root is an ordinary
  // location now, so a scoped home has to adopt its project like any other
  // scoped dock. Together with the viewMode canonicalization above, these are the
  // only two steps the home loader borrows from the dock loader — the rest (tab
  // setup, the other canonicalizers, page redirects) stays out deliberately,
  // because `/` is every cold start and this is the boot path.
  // An inbound handler resolves its own target. Restoring the ambient project
  // first activates it and queues an unrelated auto-index ahead of the launch.
  if (!isDeepLinkAction(url.searchParams.get('action'))) {
    await adoptScopeProject(dock);
    t.time('adoptScope');
  }

  // A clean start after the desktop recovered a hung window: Home only. The last place is the page
  // that hung, and a launch redirect (an agent auto-launch) could be it too.
  if (isSafeStart(url)) {
    endLaunch();
    forgetLastPlace();
    t.done(1.2);
    return;
  }

  // Feature load-redirects (journey auto-launch et al) — done here, at load
  // time, so the destination is real URL state (reload/back safe) rather than
  // a post-render navigation hijack. The loader stays feature-agnostic:
  // features register resolvers from their own modules.
  const loadRedirect = await runLoadRedirects(args.request);
  // The launch gets one resolver pass: if another redirect won it, a later Home click must not restore.
  endLaunch();
  t.time('loadRedirects');
  if (loadRedirect) {
    // eslint-disable-next-line @typescript-eslint/only-throw-error
    throw loadRedirect;
  }
  // Home is the view with no tab: the next launch opens here, not on the tab just left.
  forgetLastPlace();

  t.done(1.2); // warn if total > 1200ms

  // The route loader owns project selection; initSdk only caches the default.
  // If no projects exist, user will be shown project setup screen
}
