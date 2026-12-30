import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type ReactNode, useEffect, useMemo, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import {
  ExternalLink,
  History,
  List,
  Loader2,
  MessageSquarePlus,
  MoreHorizontal,
  Pause,
  Play,
  SquareTerminal,
  Trash2,
  TriangleAlert,
} from 'lucide-react';
import {
  Agent,
  AgentMode,
  cloudManager,
  Deployment,
  deploymentParticipant,
  TypeId,
  type DeploymentThread,
  type Project,
} from '@sdk';
import { useEntity } from '@sdk/react/hooks';
import { startDeploymentSession } from '@src/components/agents/use-agent-launcher';
import { useAgentChannels } from '@src/components/agent-resources/AgentWebhooksSection';
import { showDeleteAssetModal } from '@src/components/assets/delete-asset-modal';
import { onOwnMachine } from '@src/components/assets/editor/agent-profile/agent-public-access';
import { AgentAutoLaunchTab } from '@src/components/assets/editor/agent-profile/AgentAutoLaunchTab';
import { canDo } from '@src/components/items/role';
import { AgentPeopleList } from '@src/components/assets/editor/agent-profile/AgentPeopleList';
import { DeployedAgentChatPanel } from '@src/components/assets/editor/agent-profile/DeployedAgentChatPanel';
import { useFundingProblem } from '@src/components/assets/editor/agent-profile/deployment/DeploymentFunding';
import { DeploymentProcessPanel } from '@src/components/assets/editor/agent-profile/deployment/DeploymentProcessPanel';
import { DeploymentThreads } from '@src/components/assets/editor/agent-profile/deployment/DeploymentThreads';
import { ThreadPane, type ThreadView } from '@src/components/assets/editor/agent-profile/deployment/ThreadPane';
import { useDeploymentThreads } from '@src/components/assets/editor/agent-profile/deployment/use-deployment-threads';
import { isOpenByLink } from '@src/components/assets/editor/agent-profile/MoveDeployment';
import { SharePeople } from '@src/components/assets/editor/agent-profile/SharePeople';
import { namedPeople, useSharePeople } from '@src/components/assets/editor/agent-profile/use-share-people';
import { IssueBanners } from '@src/components/asset-counters/issue-counters';
import { ItemChip, RoleChip, StatePill } from '@src/components/items/ItemCard';
import { deploymentRowState, deploymentState } from '@src/components/items/item-state';
import { roleOf } from '@src/components/items/role';
import { NewConversationDialog } from '@src/components/new-conversation-dialog/NewConversationDialog';
import { Button } from '@src/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { Tabs, TabsList, TabsTrigger } from '@src/components/ui/tabs';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { DockPointer, TRANSCRIPT_TIME_PARAM } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';
import { sandboxShareLandingPath } from '@src/pages/hub-home/share-sandbox';
import { deploymentMode } from './deployment-card';
import { useUpgradeConversation } from './DeploymentContext';
import { channelsLine } from './DeploymentRow';
import { DeploymentSettings } from './DeploymentSettings';
import { DeploymentUpgrade } from './DeploymentUpgrade';
import { PROJECT_DEPLOYMENT_OPTION } from './project-deployments-url';
import { hubDeploymentKey } from './use-deployment-update';

/** Which thread is open, and how (`agent` = its process's chat, opened at `t`), are the URL's. */
const THREAD_OPTION = 'conversation';
const VIEW_OPTION = 'pane';
/** The open tab, and the chat with its main agent when it is open in the conversation's place. */
const TAB_OPTION = 'tab';
const CHAT_OPTION = 'chat';

enum PageTab {
  Conversations = 'conversations',
  /** A private deployment's: who has a copy of it, and how it is shared. */
  People = 'people',
  Settings = 'settings',
}

const UPGRADE_POLL_MS = 5000;

/**
 * A deployment's own page, in its project's Deployments page
 * (`/dock/project/<projectId>/project-deployments?deployment=<id>`): its state, who answers there and the one thing
 * to do with it (talk to it, or resume it), what stops it from answering, then two tabs. Conversations: its threads,
 * the active ones first, beside the selected one's events as they happen or the agent's side of it. Settings: how it
 * is run (`DeploymentSettings`). A private one has People too: its sharing, and each person's machine.
 */
export function ProjectDeploymentPage({ project, deploymentId }: { project: Project; deploymentId: string }) {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const queryClient = useQueryClient();
  const deploymentTypeId = useMemo(() => new TypeId(Deployment.type, deploymentId), [deploymentId]);
  const { data: held, notFound } = useEntity<Deployment>(deploymentTypeId);
  // A person's placement of a private deployment lives on the hub, not here: read it there (its actions follow).
  const { data: onHub = null } = useQuery({
    queryKey: hubDeploymentKey(deploymentId),
    queryFn: () => Deployment.fromHub(deploymentId),
    enabled: !!notFound,
    // No change of it is pushed here, and the upgrade it waits for ends by itself.
    refetchInterval: ({ state }) => (state.data?.pending_upgrade ? UPGRADE_POLL_MS : false),
  });
  const deployment = held ?? onHub;
  const { data: agent = null } = useEntity<Agent>(deployment?.mainAgentTypeId ?? null);
  // A paused machine has nobody to list its conversations.
  const paused = deploymentState(deployment?.status?.provider_state) === 'paused';
  const { threads, error, errorIsNotYet } = useDeploymentThreads(paused ? null : deployment);
  const unfunded = useFundingProblem(deployment);
  const upgrades = useUpgradeConversation(deployment, agent);
  const [busy, setBusy] = useState(false);
  /** The New conversation dialog is open. */
  const [talking, setTalking] = useState(false);
  const failed =
    deployment?.status.sync_state === 'error' ? deployment.status.message || t`The deployment failed.` : null;
  const toolProblems = Object.entries(deployment?.tool_problems ?? {});
  // "On" is a wish; a local deployment's process is the fact.
  const [notRunning, setNotRunning] = useState(false);
  const local = deployment?.target.provider === 'local';
  // Asked again when it is another deployment, or this one was paused or resumed -- not on every update of the row.
  const deploymentKey = deployment?.id;
  useEffect(() => {
    setNotRunning(false);
    if (!deployment || !local || paused) return;
    let alive = true;
    void deployment
      .process()
      .then((process) => alive && setNotRunning(!process?.pid))
      .catch(() => {});
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed on the row's identity, see above
  }, [deploymentKey, local, paused]);

  const options = currentDock?.options ?? {};
  const selectedId = options[THREAD_OPTION] ?? threads?.[0]?.conversation_id ?? null;
  const selected = threads?.find((th) => th.conversation_id === selectedId) ?? null;
  const isPrivate = deployment?.agent_mode === AgentMode.Private;
  // Who a shared one is open to is its owner's to see and change; the agent on this computer is shared with nobody.
  const isOwners = !!deployment && !deployment.isLocal && canDo(deployment, 'members') !== false;
  // Their own machine is not shared either, but people may have come along when the agent moved to it: only then is
  // there someone to take out. A link or a roster that could not be read counts as someone.
  const ownMachine = !!deployment && onOwnMachine(deployment);
  const { data: someoneIsIn = false } = useQuery({
    queryKey: ['own-machine-people', deploymentId, agent?.id],
    queryFn: async () =>
      (await isOpenByLink(agent!, deploymentId)) !== false || (await namedPeople(deploymentId))?.length !== 0,
    enabled: !!agent && ownMachine && isOwners,
  });
  const hasPeople = !!agent && (isPrivate || (isOwners && (!ownMachine || someoneIsIn)));
  const asked = options[TAB_OPTION] as PageTab;
  const tab = asked === PageTab.Settings || (asked === PageTab.People && hasPeople) ? asked : PageTab.Conversations;
  const openTab = (next: string) =>
    currentDock &&
    navigation.openDock(currentDock.withOption(TAB_OPTION, (next as PageTab) === PageTab.Conversations ? null : next));
  const view: ThreadView = options[VIEW_OPTION] === 'agent' ? 'agent' : 'events';
  const focusAt = view === 'agent' ? (options[TRANSCRIPT_TIME_PARAM] ?? null) : null;

  const open = (thread: DeploymentThread) =>
    currentDock &&
    navigation.openDock(
      currentDock
        .withOption(THREAD_OPTION, thread.conversation_id)
        .withOption(CHAT_OPTION, null)
        .withOption(VIEW_OPTION, null)
        .withOption(TRANSCRIPT_TIME_PARAM, null),
    );
  const setView = (next: ThreadView, at: string | null = null) =>
    currentDock &&
    selected &&
    navigation.openDock(
      currentDock
        .withOption(THREAD_OPTION, selected.conversation_id)
        .withOption(VIEW_OPTION, next === 'agent' ? 'agent' : null)
        .withOption(TRANSCRIPT_TIME_PARAM, next === 'agent' ? at : null),
    );

  // The hub's `/compute_node/<id>` page: it resumes or launches the machine, then lands in its workspace.
  const nodeId = deployment?.computeNodeId;
  const hubUrl = cloudManager.cloudAppUrl;
  const workspaceUrl =
    nodeId && hubUrl && deployment?.target.provider !== 'local'
      ? `${hubUrl.replace(/\/+$/, '')}${sandboxShareLandingPath(nodeId)}`
      : null;
  const name = local ? t`This computer` : (deployment?.name ?? '');
  const channels = deployment ? channelsLine(deployment) : '';
  const mode = deployment ? deploymentMode(deployment) : null;
  const chatting = !!agent && !!deployment && options[CHAT_OPTION] === deployment.id;

  const act = async (run: () => Promise<unknown>, failure: string) => {
    setBusy(true);
    try {
      await run();
      // A row held on the hub only is not pushed here.
      if (onHub) void queryClient.invalidateQueries({ queryKey: hubDeploymentKey(deploymentId) });
    } catch (e) {
      notify.error({ title: failure, message: errorMessage(e, failure), forceToast: true });
    } finally {
      setBusy(false);
    }
  };
  const remove = () =>
    deployment &&
    showDeleteAssetModal({
      name,
      description: local
        ? t`This stops the project on this computer.`
        : isPrivate
          ? t`This destroys every person's machine in it, with their runs and chats. The codes and the link stop working.`
          : t`This destroys the cloud machine. Its runs and chats on that machine are lost.`,
      onConfirm: () =>
        act(
          async () => {
            await deployment.delete();
            // The URL still names the deployment just deleted: back to the project's list.
            if (currentDock?.options?.[PROJECT_DEPLOYMENT_OPTION] === deployment.id)
              navigation.openDock(currentDock.withOption(PROJECT_DEPLOYMENT_OPTION, null));
          },
          t`Could not delete the deployment`,
        ),
    });
  /** A conversation reaches a shared cloud machine through the hub; this computer and a private one are talked to here. */
  const shared = !local && deployment?.agent_mode !== AgentMode.Private;
  const newConversation = () =>
    shared
      ? setTalking(true)
      : currentDock &&
        navigation.openDock(currentDock.withOption(TAB_OPTION, null).withOption(CHAT_OPTION, deploymentId));

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="project-deployment-page">
      <IssueBanners typeid={deploymentTypeId.toString()} />
      <header className="flex flex-wrap items-center gap-3 px-6 pb-4 pt-1">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2.5">
            <h1 className="truncate text-lg font-semibold">{name}</h1>
            {/* The same state words as its card: failed or stopped-while-on ask for you; else the provider's state. */}
            {deployment && (
              <span data-testid="deployment-state">
                <StatePill state={failed || notRunning ? 'attention' : deploymentRowState(deployment)} />
              </span>
            )}
            {mode && (
              <span data-testid="deployment-mode">
                <ItemChip>{mode}</ItemChip>
              </span>
            )}
            <RoleChip role={roleOf(deployment)} />
          </div>
          <div className="text-xs text-muted-foreground" data-testid="deployment-subtitle">
            {agent ? (
              <button
                type="button"
                className="underline-offset-2 hover:underline"
                onClick={() => navigation.openDock(agent.dockPointer)}
              >
                {agent.displayName}
              </button>
            ) : (
              <Trans>No agent</Trans>
            )}
            {channels && ` · ${channels}`}
          </div>
        </div>
        {deployment && (
          <div className="flex shrink-0 items-center gap-2">
            {paused ? (
              <Button
                size="sm"
                disabled={busy}
                onClick={() => void act(() => deployment.resume(), t`Could not resume the deployment`)}
                data-testid="project-deployment-resume"
              >
                <Play className="h-3.5 w-3.5" />
                <Trans>Resume</Trans>
              </Button>
            ) : (
              agent && (
                <Button size="sm" onClick={newConversation} data-testid="project-deployment-new-conversation">
                  <MessageSquarePlus className="h-3.5 w-3.5" />
                  <Trans>New conversation</Trans>
                </Button>
              )
            )}
            <DropdownMenu modal={false}>
              <DropdownMenuTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-8 w-8 text-muted-foreground"
                  disabled={busy}
                  aria-label={t`More`}
                  title={t`More`}
                  data-testid="project-deployment-menu"
                >
                  {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <MoreHorizontal className="h-4 w-4" />}
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="min-w-48">
                {workspaceUrl && (
                  <DropdownMenuItem asChild>
                    <a href={workspaceUrl} target="_blank" rel="noreferrer" data-testid="deployment-open-workspace">
                      <ExternalLink />
                      <Trans>Open workspace</Trans>
                    </a>
                  </DropdownMenuItem>
                )}
                {/* The others have it in the chat that opens here. */}
                {shared && agent && !paused && (
                  <DropdownMenuItem
                    onSelect={() =>
                      void act(
                        async () =>
                          navigation.enterVibe({ processId: await startDeploymentSession(agent, deployment.id) }),
                        t`Could not open the session`,
                      )
                    }
                    data-testid="deployment-open-session"
                  >
                    <SquareTerminal />
                    <Trans>Open a session on this machine</Trans>
                  </DropdownMenuItem>
                )}
                <DropdownMenuItem
                  onSelect={() => navigation.openDock(DockPointer.forProcessRuns({ deployment_id: deployment.id }))}
                  data-testid="project-deployment-runs"
                >
                  <List />
                  <Trans>All runs</Trans>
                </DropdownMenuItem>
                {upgrades && (
                  <DropdownMenuItem
                    onSelect={() => navigation.openDock(DockPointer.forConversation(upgrades))}
                    data-testid="deployment-upgrades-link"
                  >
                    <History />
                    <Trans>Upgrade history</Trans>
                  </DropdownMenuItem>
                )}
                <DropdownMenuSeparator />
                {!paused && (
                  <DropdownMenuItem
                    onSelect={() => void act(() => deployment.pause(), t`Could not pause the deployment`)}
                    data-testid="project-deployment-pause"
                  >
                    <Pause />
                    <Trans>Pause</Trans>
                  </DropdownMenuItem>
                )}
                <DropdownMenuItem
                  className="text-destructive"
                  onSelect={remove}
                  data-testid="project-deployment-delete"
                >
                  <Trash2 />
                  <Trans>Delete</Trans>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        )}
      </header>
      {failed && (
        <Problem testId="deployment-failed">
          <span className="flex-1">{failed}</span>
        </Problem>
      )}
      {toolProblems.length > 0 && (
        <Problem testId="deployment-tool-problems">
          <ul className="flex-1">
            {toolProblems.map(([tool, why]) => (
              <li key={tool}>{why}</li>
            ))}
          </ul>
        </Problem>
      )}
      {unfunded && (
        <Problem testId="deployment-unfunded">
          <span className="flex-1" title={unfunded.reason}>
            {unfunded.text}
          </span>
          {tab !== PageTab.Settings && (
            <Button
              size="sm"
              variant="outline"
              className="text-foreground"
              onClick={() => openTab(PageTab.Settings)}
              data-testid="deployment-change-budget"
            >
              <Trans>Change budget</Trans>
            </Button>
          )}
        </Problem>
      )}
      {deployment?.pending_upgrade && <DeploymentUpgrade upgrade={deployment.pending_upgrade} />}
      {isPrivate && (
        <p className="px-6 pb-3 text-sm text-muted-foreground" data-testid="deployment-private-note">
          <Trans>
            Private: this deployment runs no machine of its own. Each person's machine starts on their first message.
          </Trans>
        </p>
      )}
      <div className="px-6 pb-3">
        <Tabs value={tab} onValueChange={openTab}>
          <TabsList>
            <TabsTrigger value={PageTab.Conversations} data-testid="project-deployment-tab-conversations">
              <Trans>Conversations</Trans>
            </TabsTrigger>
            {hasPeople && (
              <TabsTrigger value={PageTab.People} data-testid="project-deployment-tab-people">
                <Trans>People</Trans>
              </TabsTrigger>
            )}
            <TabsTrigger value={PageTab.Settings} data-testid="project-deployment-tab-settings">
              <Trans>Settings</Trans>
            </TabsTrigger>
          </TabsList>
        </Tabs>
      </div>
      {tab === PageTab.Settings ? (
        <div className="min-h-0 flex-1 overflow-y-auto border-t px-6 py-5">
          {deployment && <DeploymentSettings project={project} deployment={deployment} mainAgent={agent} />}
        </div>
      ) : tab === PageTab.People && agent && deployment ? (
        <div className="min-h-0 flex-1 overflow-y-auto border-t px-6 py-5">
          <DeploymentPeople agent={agent} deployment={deployment} />
        </div>
      ) : paused ? (
        <div
          className="flex min-h-[360px] flex-1 flex-col items-center justify-center gap-3 border-t text-center"
          data-testid="deployment-paused"
        >
          <Pause className="h-6 w-6 text-muted-foreground" />
          <div>
            <p className="text-sm font-medium">
              <Trans>Paused</Trans>
            </p>
            <p className="text-sm text-muted-foreground">
              {local ? (
                <Trans>Resume it to answer on this computer again.</Trans>
              ) : (
                <Trans>A new message wakes it. Resume it to see its conversations.</Trans>
              )}
            </p>
          </div>
        </div>
      ) : (
        <div className="grid min-h-0 flex-1 grid-cols-1 border-t lg:grid-cols-[minmax(18rem,0.8fr)_minmax(0,1.2fr)]">
          <section className="min-h-0 overflow-y-auto" aria-label={t`Conversations`}>
            {error ? (
              <p className={cn('px-5 py-6 text-sm', errorIsNotYet ? 'text-muted-foreground' : 'text-destructive')}>
                {error}
              </p>
            ) : threads === null ? (
              // A cloud deployment's threads are read from its machine, which takes seconds: a blank
              // list there read as "no threads yet".
              <p className="px-5 py-6 text-sm text-muted-foreground" data-testid="deployment-threads-loading">
                <Trans>Reading the conversations…</Trans>
              </p>
            ) : (
              <DeploymentThreads
                threads={threads}
                selected={chatting ? null : (selected?.conversation_id ?? null)}
                onSelect={open}
              />
            )}
          </section>
          <section className="flex min-h-0 flex-col border-t lg:border-s lg:border-t-0" aria-label={t`Conversation`}>
            {chatting && deployment ? (
              <DeployedAgentChatPanel key={deployment.id} agent={agent} deployment={deployment} />
            ) : deployment && selected ? (
              <ThreadPane deployment={deployment} thread={selected} view={view} focusAt={focusAt} onView={setView} />
            ) : (
              <div className="flex flex-1 items-center justify-center px-6 text-center text-sm text-muted-foreground">
                <Trans>Select a conversation to see what happened in it.</Trans>
              </div>
            )}
          </section>
        </div>
      )}
      {/* A local deployment IS a process here: its terminal and its file, under its conversations. */}
      {deployment && local && tab === PageTab.Conversations && <DeploymentProcessPanel deployment={deployment} />}
      {talking && deployment && (
        <NewConversationDialog
          open
          onClose={() => setTalking(false)}
          initialParticipants={[deploymentParticipant(deployment.id, agent?.displayName || name)]}
        />
      )}
    </div>
  );
}

/** A deployment's people: who it was shared with, then, for a private one, each person's machine. */
function DeploymentPeople({ agent, deployment }: { agent: Agent; deployment: Deployment }) {
  const wired = useAgentChannels(agent);
  return (
    <div className="flex w-full max-w-4xl flex-col gap-6" data-testid="deployment-people">
      <AgentAutoLaunchTab agent={agent} deployment={deployment} />
      {onOwnMachine(deployment) && <OwnMachinePeople deployment={deployment} />}
      {wired && deployment.agent_mode === AgentMode.Private && <AgentPeopleList people={wired.people ?? []} />}
    </div>
  );
}

/** Who was added by name to an agent now on its owner's own machine: taken out here, as Share is not offered for it. */
function OwnMachinePeople({ deployment }: { deployment: Deployment }) {
  return <SharePeople people={useSharePeople(deployment)} canAdd={false} />;
}

/** What stops this deployment from answering, above its tabs. */
function Problem({ children, testId }: { children: ReactNode; testId: string }) {
  return (
    <div
      className="mx-6 mb-4 flex items-center gap-3 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive"
      role="alert"
      data-testid={testId}
    >
      <TriangleAlert className="h-4 w-4 shrink-0" aria-hidden />
      {children}
    </div>
  );
}
