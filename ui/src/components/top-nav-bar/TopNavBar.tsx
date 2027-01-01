import { memo, useCallback, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import type { Project } from '@sdk';
import { ArrowLeft, ArrowRight, FolderOpen, Home, RefreshCw, type LucideIcon } from 'lucide-react';
import type { RailEntry } from '@src/components/collapsed-sidebar/collapsed-sidebar';
import { useContext } from '@src/hooks/useContext';
import { useProjectLocation } from '@src/hooks/use-project-location';
import { smartAskOrOpen } from '@src/navigation/smart-ask';
import { useDockNavigation, useNavigationActions } from '@src/navigation/useDockNavigation';
import { ViewType } from '@src/types/ViewType';
import type { NavigationActions } from '@src/navigation/NavigationActions';
import { useHistoryNav } from '@src/navigation/use-history-nav';
import { useDocumentTitle, windowTitleFor } from '@src/navigation/window-title';
import { useOptionalFloatingChat } from '@src/components/floating-chat/floating-chat-context';
import { AddressAskField } from './AddressAskField';
import { AddressField } from './AddressField';
import { AddressSearchField } from './AddressSearchField';
import { AppButton } from './AppButton';
import { NavIconButton } from './NavIconButton';
import { ProjectSetupButton } from './ProjectSetupButton';
import { RuntimeChip } from './RuntimeChip';
import { TopBarActions } from './TopBarActions';
import { StalePageIndicator } from './StalePageIndicator';
import { UpdateReadyIndicator } from './UpdateReadyIndicator';
import { MeetingReminders } from '@src/components/calendar-view/MeetingReminders';
import { NowMeetingIndicator } from './NowMeetingIndicator';
import { ScreenAskForHelp } from '@src/components/help/ScreenAskForHelp';
import { useEntityBreadcrumbs } from './use-entity-breadcrumbs';
import { NewWorkspaceDialogHost } from '@src/components/workspace/workspace-switcher';
import { useActiveWorkspace } from '@src/hooks/use-workspaces';

/**
 * The bar's place-buttons as data — the same shape as a rail entry, so the phone menu lists them with
 * the rail's. Home is Flowpad's own home page, never a project's; Files sat on the rail once.
 */
function usePlaces(navigation: NavigationActions) {
  const { t } = useLingui();
  return [
    {
      key: 'home',
      id: 'home',
      title: t`Home`,
      icon: Home,
      view: ViewType.HOME,
      open: () => navigation.goHome({ homePage: true }),
    },
    {
      key: 'files',
      id: 'files',
      title: t`Files`,
      icon: FolderOpen,
      view: ViewType.EXPLORER,
      open: () => navigation.openTab(ViewType.EXPLORER),
    },
  ] as const;
}

/** The place-buttons with the current one marked, for the phone menu. */
export function useNavBarPlaces(): (RailEntry & { icon: LucideIcon })[] {
  const { currentDock, navigation } = useDockNavigation();
  return usePlaces(navigation).map(({ view, ...place }) => ({ ...place, active: currentDock?.viewType === view }));
}

/**
 * The app's navigation bar — full window width, above the rail and the content
 * column, mounted once in `FlowPage`.
 *
 * It is a browser navigation bar in the literal sense: history controls, then a
 * chip saying which machine is serving this UI and which project you are in
 * (its name opens the project's home, its chevron the project list), then an
 * address (a breadcrumb of where the current entity lives), then the actions
 * for it.
 *
 * The root is a `div`, not a button: it holds many independent controls, and a
 * button inside a button is invalid HTML that React warns about and screen
 * readers mis-announce. A unit test pins that.
 */
const MemoAppButton = memo(AppButton);
const MemoRuntimeChip = memo(RuntimeChip);
const MemoProjectSetupButton = memo(ProjectSetupButton);
const MemoNewWorkspaceDialogHost = memo(NewWorkspaceDialogHost);
const MemoStalePageIndicator = memo(StalePageIndicator);
const MemoUpdateReadyIndicator = memo(UpdateReadyIndicator);
const MemoNowMeetingIndicator = memo(NowMeetingIndicator);
const MemoMeetingReminders = memo(MeetingReminders);
const MemoScreenAskForHelp = memo(ScreenAskForHelp);
const MemoTopBarActions = memo(TopBarActions);
const MemoAddressField = memo(AddressField);

const TopBarHistoryControls = memo(function TopBarHistoryControls() {
  const { t } = useLingui();
  const { canGoBack, canGoForward, goBack, goForward, reload } = useHistoryNav();
  return (
    <>
      {/* Back/forward are the only glyphs in this cluster that encode a
          direction, so they are the only ones that mirror — see `mirrorInRtl`. */}
      <NavIconButton
        icon={ArrowLeft}
        label={t`Back`}
        onClick={goBack}
        disabled={!canGoBack}
        mirrorInRtl
        testId="top-nav-back"
      />
      <NavIconButton
        icon={ArrowRight}
        label={t`Forward`}
        onClick={goForward}
        disabled={!canGoForward}
        mirrorInRtl
        testId="top-nav-forward"
      />
      {/* A full window reload, the same as the browser's own — no modifier
          gesture and no soft variant. Anything less does not reload. */}
      <NavIconButton icon={RefreshCw} label={t`Reload`} onClick={reload} testId="top-nav-reload" />
    </>
  );
});

const TopBarPlaceButtons = memo(function TopBarPlaceButtons({ projectId }: { projectId: string | null }) {
  const [home, files] = usePlaces(useNavigationActions());
  return (
    <>
      <NavIconButton icon={home.icon} label={home.title} onClick={home.open} testId="top-nav-home" />
      {/* Right after Home, where it is found, rather than at the far edge of the bar. */}
      <MemoScreenAskForHelp projectId={projectId} origin="top_bar" />
      <NavIconButton icon={files.icon} label={files.title} onClick={files.open} testId="top-nav-files" />
    </>
  );
});

const TopBarAddressAndActions = memo(function TopBarAddressAndActions() {
  // The address slot's mode: where you are, where you'd rather be, or what you want done.
  const [mode, setMode] = useState<'address' | 'search' | 'ask'>('address');
  const assistant = useOptionalFloatingChat();
  const { currentDock, navigation } = useDockNavigation();
  // Resolved ONCE per navigation and shared: the address and the actions both
  // need the dock's target, and resolving it twice would double the work on
  // every click.
  const { crumbs, targetTypeId, targetTitle } = useEntityBreadcrumbs(currentDock);
  const { project, projectPath } = useProjectLocation();
  const openSearch = useCallback(() => setMode('search'), []);
  const openAsk = useCallback(() => setMode('ask'), []);
  // The OS window title mirrors the address — same crumbs, no second resolve.
  useDocumentTitle(windowTitleFor(crumbs));

  return (
    <>
      {/* One slot, three modes — the address is where you are, search is
          where you'd rather be, and ask (a click on the pill's dead space) is
          what you want done, handed to the Flowpad Assistant. Same pill, same
          width, so the row doesn't reflow when it flips; the magnifier that flips it sits on the pill's
          right edge, which is also where the rail's search used to live. */}
      {mode === 'search' ? (
        <AddressSearchField onClose={() => setMode('address')} />
      ) : mode === 'ask' && assistant ? (
        <AddressAskField
          onAsk={(text, rect) =>
            // A plain "open X" opens X with no assistant turn when the hub has a decision API;
            // anything else -- or no decision API at all -- is today's ask, unchanged. Signed
            // out, the session's first request asks whether to sign in first (smart-ask.ts).
            void smartAskOrOpen(text, {
              open: (dock) => navigation.openDock(dock),
              ask: (prompt) =>
                assistant.ask(prompt, {
                  rect: rect && { x: rect.left, y: rect.top, width: rect.width, height: rect.height },
                }),
            })
          }
          onClose={() => setMode('address')}
        />
      ) : (
        <MemoAddressField
          crumbs={crumbs}
          projectId={project?.id}
          projectPath={projectPath}
          projectInCloud={project?.remote === true}
          onSearch={openSearch}
          onAsk={assistant ? openAsk : undefined}
        />
      )}
      <MemoStalePageIndicator />
      <MemoUpdateReadyIndicator />
      <MemoNowMeetingIndicator />
      <MemoMeetingReminders />
      <MemoTopBarActions targetTypeId={targetTypeId} targetTitle={targetTitle} dock={currentDock} />
    </>
  );
});

/** Changes when a package is added to the project or taken from it. */
const projectSourcesKey = (project?: Project | null): string =>
  JSON.stringify([project?.context_roots ?? [], project?.include_dirs ?? []]);

export const TopNavBar = memo(function TopNavBar() {
  const { runtimeKind, project: contextProject } = useContext();
  // A project of another workspace is not shown as current: a new workspace starts
  // with none. Display-only — the context is the loader's to write.
  const { contains } = useActiveWorkspace();
  const project = contextProject && contains(contextProject.fs_storage_mount_path) ? contextProject : null;

  return (
    <div
      data-testid="top-nav-bar"
      data-runtime={runtimeKind}
      className="flex w-full shrink-0 items-center gap-2 border-b bg-muted/40 px-2.5 py-2"
    >
      <TopBarHistoryControls />
      <TopBarPlaceButtons projectId={project?.id ?? null} />
      <MemoAppButton project={project} sourcesKey={projectSourcesKey(project)} />
      <MemoRuntimeChip kind={runtimeKind} project={project} />
      <MemoProjectSetupButton project={project} />
      <MemoNewWorkspaceDialogHost />
      <TopBarAddressAndActions />
    </div>
  );
});
