import { Agent, AGENT_AVATAR_FILE, AGENT_AVATAR_REF, FSRef, setOwnIcon, TypeId, type AgentVersionState } from '@sdk';
import { isPublicPlace, useAgentPlaces } from './use-agent-places';
import { usePrimaryContentPending } from '@sdk/react/primary-content';
import { isHubOnly } from '@sdk/utils/hub-runtime';
import { Trans, useLingui } from '@lingui/react/macro';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Loader2, Mail, MoreHorizontal, Play, Rocket, Trash2, UserPlus } from 'lucide-react';
import { useNavigate } from 'react-router';
import { useQueryClient } from '@tanstack/react-query';

import { notify } from '@src/notifications';
import { cn } from '@src/lib/utils';
import { AgentAvatar } from '@src/components/agents/AgentAvatar';
import { RoleChip } from '@src/components/items/ItemCard';
import { canDo, roleOf } from '@src/components/items/role';
import { MakeIconButton } from '@src/components/icons/MakeIconButton';
import { AgentAvatarPicker } from '@src/components/ui/agent-avatar-picker';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { errorMessage } from '@src/lib/error-message';
import { prepareAvatarImage } from '@src/lib/prepare-avatar-image';
import { Input } from '@src/components/ui/input';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@src/components/ui/tabs';
import { MilkdownEditor } from '@src/components/milkdown-editor/MilkdownEditor';
import { FullScreenButton, FullScreenView } from '@src/components/ui/full-screen';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { Button } from '@src/components/ui/button';

import { AttachedChannelsBar, useAttachedChannels } from '@src/components/stream-inbox-view/AttachedChannelsBar';
import { AgentDeployWatch } from './AgentDeployWatch';
import { AgentBuildTab } from './AgentBuildTab';
import { AgentPlacesColumn } from './AgentPlacesColumn';
import { AgentUpdateButton, AgentUpdatePicker } from './AgentUpdateButton';
import { NewDeploymentWizard } from './NewDeploymentWizard';
import { agentLaunchPath } from './agent-public-access';
import { AgentSettingsTab } from './AgentSettingsTab';
import { ShareAgentDialog } from './ShareAgentDialog';
import { AgentAutoLaunchTab } from './AgentAutoLaunchTab';
import { needsAttention } from './project-secrets';
import { useAgentSecrets } from './use-agent-secrets';
import { useAgentMcpSync } from './use-agent-mcp-sync';
import { invalidateGitPreflight } from '@src/hooks/use-git-share-preflight';
import type { AgentDocumentPatch } from './agent-fields';
import { useMarkdownContent } from '@src/hooks/use-markdown-content';
import { DocumentSaveNotice } from '../DocumentSaveNotice';
import type { DocumentValue } from '@sdk/fs/AssetDocument';
import { entityReloadKey } from '@src/utils/entity-reload-key';
import { showDeleteAssetModal } from '@src/components/assets/delete-asset-modal';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { DockPointer } from '@src/navigation/DockPointer';
import {
  LOCAL_VERSION_KEY,
  UpdateState,
  useUpdateStates,
} from '@src/components/project-deployments/use-deployment-update';
import { useNestedHost } from '../nested-host';

interface AgentProfileEditorProps {
  /** Always resolved — AssetEditorRouter renders this inside an
   *  EntityResolutionGate, which only calls render() with a non-null entity. */
  agent: Agent;
  /** Primary agent.md ref returned by the entity's record/refs action. */
  mainRef: FSRef;
}

/** Dock options: the editor's open tab, the invite codes opened in its Deployments tab, and the deploy card
 *  (`?deploy=1`, which the assistant shows when asked to deploy). */
const EDITOR_TAB_OPTION = 'tab';
const INVITES_OPTION = 'invites';
const DEPLOY_OPTION = 'deploy';

enum EditorTab {
  /** Its instructions and a chat that tries it. The tab a link with no `tab` opens. */
  BUILD = 'build',
  DEPLOYMENTS = 'deployments',
  SETTINGS = 'settings',
}

const isEditorTab = (value: string | undefined): value is EditorTab =>
  (Object.values(EditorTab) as string[]).includes(value ?? '');

/** What the invite section reads on the hub, where the agent row is the published version. */
const HUB_PUBLISHED: AgentVersionState = { published: true, published_commit: '', has_repo: false, pending_changes: 0 };

/**
 * The agent page: who it is, one Deploy, and three tabs — Build (write it and try it), Deployments (where it runs)
 * and Settings. What is rare (share, its stream inbox, delete) is in the one menu beside Deploy.
 *
 * The entity record resolves the filesystem authority. The editor always patches agent.md through the same
 * revision-checked document action; the backend preserves YAML and identity data.
 */
export function AgentProfileEditor({ agent, mainRef }: AgentProfileEditorProps) {
  const { t } = useLingui();
  const hub = isHubOnly();
  // Held here so the Settings tab's badge counts the credentials that need a person before the tab is opened.
  const secrets = useAgentSecrets(agent);
  const attention = needsAttention(secrets.rows ?? []);

  const agentRef = useRef(agent);
  agentRef.current = agent;
  const { navigation, currentDock } = useDockNavigation();
  const nested = useNestedHost();
  const routerNavigate = useNavigate();
  const onDelete = useCallback(() => {
    showDeleteAssetModal({
      name: agentRef.current.title || agentRef.current.name || t`this agent`,
      onConfirm: async () => {
        await agentRef.current.delete();
      },
      // Nested in another editor: back to it, not to the agent list.
      onAfterDelete: () => (nested ? nested.close() : navigation.openDock(DockPointer.forAssetList(Agent.type))),
    });
  }, [navigation, nested, t]);
  const writeQueueRef = useRef<Promise<boolean>>(Promise.resolve(true));
  const content = useMarkdownContent(mainRef, { autoSave: false, reloadKey: entityReloadKey(agent.updated_date) });
  const contentRef = useRef(content);
  contentRef.current = content;
  const profile = content.typedFields as Partial<Agent>;
  // A hub serves no agent document, so its draft title is empty: the agent's own name is the title then.
  const title = content.fields.title || (hub || content.loadError ? agent.displayName : '') || '';
  const description = content.fields.description ?? '';
  const prompt = content.body;
  const [avatarRevision, setAvatarRevision] = useState(0);
  const [version, setVersion] = useState<AgentVersionState | null>(null);
  // The channels people reach this agent on, drawn in the header the way the stream inbox header
  // draws them: one mark per attached channel, the featured ones still to connect, and "+". A mark
  // opens the agent's stream inbox on that channel — there is no list here to narrow.
  const channelsOwner = useMemo(() => new TypeId(Agent.type, agent.id), [agent.id]);
  const {
    rows: channelRows,
    specFor: channelSpecFor,
    offers: channelOffers,
    builtInOffered,
  } = useAttachedChannels(hub ? null : channelsOwner);
  const openChannel = useCallback(
    (key: string) => navigation.openDock(DockPointer.forAgentStreamInbox(agent.id, { channel: key })),
    [navigation, agent.id],
  );
  const [shareOpen, setShareOpen] = useState(false);
  // Who may deploy is the hub's policy (owner or admin): anyone else sees none of it. On the desktop the agent is the
  // author's own (its read carries no permissions).
  const canDeploy = canDo(agent, 'public_deployments') ?? !hub;
  const { places, settled: placesSettled, reload: reloadPlaces } = useAgentPlaces(agent);
  // Hold background chrome queries until this agent's deployments resolve so the
  // Deployments list and the sidebar's "Add schedule" button enable promptly.
  // `settled`, not `places`: after a failed read `places` stays null, and the hold would never end.
  usePrimaryContentPending(!placesSettled);
  // The open tab lives in the URL (`?tab=`): saving the agent re-renders the editor, and a tab kept only in state
  // would snap back to the first one.
  const asked = currentDock?.options?.[EDITOR_TAB_OPTION];
  const named = isEditorTab(asked) ? asked : EditorTab.BUILD;
  const tab = !canDeploy && named === EditorTab.DEPLOYMENTS ? EditorTab.BUILD : named;
  const invitesOpen = !!currentDock?.options?.[INVITES_OPTION];
  const openTab = (next: string, invites = false) =>
    currentDock &&
    navigation.openDock(
      currentDock
        .withOption(EDITOR_TAB_OPTION, (next as EditorTab) === EditorTab.BUILD ? null : next)
        .withOption(INVITES_OPTION, invites ? '1' : null)
        .withOption(DEPLOY_OPTION, null),
    );
  const deployOpen = canDeploy && !!currentDock?.options?.[DEPLOY_OPTION];
  const openDeploy = (open: boolean) =>
    currentDock && navigation.openDock(currentDock.withOption(DEPLOY_OPTION, open ? '1' : null));
  const [promptFull, setPromptFull] = useState(false);
  // The agent answered in "Try it" while this page is open: Deploy is the next thing to do then.
  const [tried, setTried] = useState(false);
  const onAnswered = useCallback(() => setTried(true), []);
  // Milkdown rebuilds on a new onChange, so keep the callback stable and read the latest body from a ref.
  const setBodyRef = useRef(content.setBody);
  setBodyRef.current = content.setBody;
  const onPromptChange = useCallback((md: string) => setBodyRef.current(md), []);

  const queryClient = useQueryClient();
  const loadVersion = useCallback(async () => {
    if (hub) return;
    try {
      setVersion(await agentRef.current.versionState());
    } catch {
      setVersion(null);
    }
  }, [hub]);

  // A deploy publishes the agent without touching its row, so the header follows the deployments too:
  // without this it still said "Not published yet" after a cloud deploy, until the page was reopened.
  // Invite templates and visitors' boxes are the invite deployment's, never places of their own.
  const plainPlaces = (places ?? []).filter((p) => !isPublicPlace(p.deployment));
  const shownPlaces = plainPlaces.length;
  const cloud = plainPlaces.filter((p) => !p.is_local).map((p) => p.deployment);
  const updates = useUpdateStates(cloud);
  // One machine is updated from the header; several are picked in their list, where each row has its own Update.
  const offersUpdate =
    updates.some((state) => state !== UpdateState.Current) && (cloud.length === 1 || tab !== EditorTab.DEPLOYMENTS);
  const upgrade = cloud.length === 1 ? cloud[0].pending_upgrade : null;
  const upgrading = !!upgrade && (upgrade.now || !!upgrade.started_at);
  const localPlace = places?.find((p) => p.is_local) ?? null;
  const placesKey = places
    ? places
        .map(
          (p) =>
            `${p.deployment.id}:${p.deployment.status?.provider_state ?? ''}:${p.deployment.source_revision ?? ''}`,
        )
        .join(',')
    : '';
  useEffect(() => {
    void loadVersion();
    void queryClient.invalidateQueries({ queryKey: LOCAL_VERSION_KEY });
  }, [loadVersion, queryClient, agent.updated_date, placesKey]);

  const save = useCallback((patch: AgentDocumentPatch): Promise<boolean> => {
    const current = contentRef.current;
    for (const [key, value] of Object.entries(patch)) {
      if (key === 'system_prompt') current.setBody(typeof value === 'string' ? value : '');
      else if (value === undefined) current.dropField(key);
      else current.setField(key, value as DocumentValue);
    }
    const operation = writeQueueRef.current.then(async () => {
      // A save with nothing changed writes nothing, so it is not an edit: no recency stamp and no
      // git re-check (a blur on an untouched field used to stamp the agent as edited).
      const wrote = contentRef.current.isDirty();
      const saved = await contentRef.current.save();
      if (saved && wrote) {
        agentRef.current.markEdit();
        // A saved agent.md in a git checkout is auto-committed server-side
        // (`asset_versioning`), which moves the branch ahead of its remote with
        // no event of its own. Say so on the preflight channel, so the Git share
        // surfaces re-ask instead of claiming nothing is pending.
        invalidateGitPreflight(agentRef.current.typeId);
      }
      return saved;
    });
    writeQueueRef.current = operation;
    return operation;
  }, []);

  const chooseAvatar = async (value: string | null) => {
    if (hub) return void save({ avatar: value }); // it keeps no icon packs: the file says the icon alone
    try {
      await setOwnIcon(agent.typeId, value);
    } catch (error) {
      notify.error({ title: t`The icon could not be saved`, message: errorMessage(error, t`Try again`) });
    }
  };

  const handleAvatarImage = useCallback(
    async (file: File) => {
      if (!agentRef.current) {
        notify.error({ title: t`Could not upload avatar`, message: t`The Agent bundle is not available.` });
        return;
      }
      try {
        const prepared = await prepareAvatarImage(file);
        const upload = await mainRef.parent.uploadFile(prepared);
        await upload.waitForCompletion();
        agentRef.current.markEdit();
        if (await save({ avatar: AGENT_AVATAR_REF })) setAvatarRevision((value) => value + 1);
      } catch (error) {
        notify.error({
          title: t`Could not upload avatar`,
          message: error instanceof Error ? error.message : t`Upload failed.`,
        });
      }
    },
    [mainRef, save, t],
  );

  /** Commit a text field only when it actually changed, so blur is cheap. */
  // Every MCP server in the project is attached (the temporary policy); the list itself is shown in
  // the agent-resources menu, not here.
  const commitMcp = useCallback((ids: string[]) => void save({ mcp_servers: ids }), [save]);
  useAgentMcpSync(profile.mcp_servers, commitMcp, !hub);

  const commit = useCallback(
    <K extends keyof AgentDocumentPatch>(key: K, value: AgentDocumentPatch[K]) => {
      void save({ [key]: value } as AgentDocumentPatch);
    },
    [save],
  );

  const AgentIcon = iconForType(Agent.type);
  // Save the prompt when focus leaves its editor box (not when it moves inside it).
  const commitPromptOnLeave = (e: React.FocusEvent<HTMLDivElement>) => {
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) commit('system_prompt', prompt);
  };
  const avatarImageUrl =
    profile.avatar === AGENT_AVATAR_REF ? mainRef.parent.child(AGENT_AVATAR_FILE).getDownloadUrl() : null;
  const pending = version?.pending_changes ?? 0;

  if (content.isLoading) return <Loader2 className="m-4 h-5 w-5 animate-spin" />;
  // An unreadable definition (a hub that serves no agent document) fails only the definition column:
  // the deployments beside it come from the agent row, not from this file.
  const definitionError = content.loadError;
  const promptMode = hub || definitionError ? 'view' : 'editor';
  const promptEditor = (toolbarRight?: React.ReactNode) => (
    <MilkdownEditor content={prompt} onChange={onPromptChange} editorMode={promptMode} toolbarRight={toolbarRight} />
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      <DocumentSaveNotice {...content} />
      <div className="flex shrink-0 flex-wrap items-center gap-4 px-6 py-5">
        <Popover>
          <PopoverTrigger asChild>
            <button
              type="button"
              aria-label={t`Change avatar`}
              className={cn(
                'flex h-14 w-14 shrink-0 items-center justify-center overflow-hidden rounded-full',
                'text-2xl text-white shadow-sm transition hover:opacity-90',
                'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
              )}
            >
              <AgentAvatar
                key={`${profile.avatar ?? 'none'}:${avatarRevision}`}
                agent={agent}
                imageUrl={avatarImageUrl}
                // null, not undefined: undefined would fall back to the saved row, not the draft.
                color={profile.color ?? null}
                className="h-full w-full text-2xl"
                glyphClassName="h-7 w-7 text-2xl"
                fallback={<AgentIcon className="h-7 w-7" />}
              />
            </button>
          </PopoverTrigger>
          <PopoverContent className="w-auto p-3" align="start">
            <AgentAvatarPicker
              action={<MakeIconButton typeId={agent.typeId} />}
              value={profile.avatar}
              onValueChange={chooseAvatar}
              onImageSelected={handleAvatarImage}
              color={profile.color}
              onColorChange={(color) => void save({ color: color ?? undefined })}
            />
          </PopoverContent>
        </Popover>

        <div className="min-w-[14rem] flex-1">
          <div className="flex items-center gap-3">
            {/* As wide as its text, so the chip sits beside the name and not at the far end. */}
            <span className="inline-grid min-w-0 text-2xl font-semibold">
              <span className="invisible col-start-1 row-start-1 truncate whitespace-pre" aria-hidden>
                {title || t`Agent title`}
              </span>
              <Input
                size={1}
                value={title}
                onChange={(e) => content.setField('title', e.target.value)}
                onBlur={() => commit('title', title.trim())}
                readOnly={hub}
                placeholder={t`Agent title`}
                aria-label={t`Agent title`}
                className="col-start-1 row-start-1 h-auto w-full min-w-0 border-0 bg-transparent p-0 text-2xl font-semibold shadow-none focus-visible:ring-0 md:text-2xl"
              />
            </span>
            {upgrading && (
              <span className="text-xs text-muted-foreground" role="status" data-testid="agent-updating">
                {upgrade.version ? (
                  <Trans>
                    Version {upgrade.version.number} is going to {cloud[0].name}. New messages wait until it ends.
                  </Trans>
                ) : (
                  <Trans>The new version is going to {cloud[0].name}. New messages wait until it ends.</Trans>
                )}
              </span>
            )}
            {!hub && pending > 0 && !upgrading && (
              <span
                className="shrink-0 rounded-full bg-amber-500/15 px-2 py-0.5 text-xs font-medium text-amber-700 dark:text-amber-400"
                data-testid="agent-pending"
              >
                {pending === 1 ? t`1 change not published` : t`${pending} changes not published`}
              </span>
            )}
          </div>
          {description && (
            <div className="truncate text-sm text-muted-foreground" title={description}>
              {description}
            </div>
          )}
          {hub && (
            <div className="mt-1 flex items-center gap-2 text-xs text-muted-foreground">
              <RoleChip role={roleOf(agent)} />
              <Trans>Published version. Edit it on the author's computer.</Trans>
            </div>
          )}
          {!hub && (
            <div className="mt-2" data-testid="agent-header-channels">
              <AttachedChannelsBar
                owner={channelsOwner}
                rows={channelRows}
                specFor={channelSpecFor}
                offers={channelOffers}
                builtInOffered={builtInOffered}
                onMarkPress={openChannel}
              />
            </div>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {/* On the hub there is no project to chat in: Run goes to the agent's launch page, which opens the
              person's own box when the agent is public and otherwise says what to ask its owner for. */}
          {hub && (
            <Button
              variant={canDeploy ? 'outline' : 'default'}
              size="sm"
              onClick={() => void routerNavigate(agentLaunchPath(agent))}
              data-testid="agent-run"
            >
              <Play className="h-3.5 w-3.5" />
              <Trans>Run</Trans>
            </Button>
          )}
          {canDeploy && offersUpdate && cloud.length === 1 && (
            <AgentUpdateButton key={cloud[0].id} deployment={cloud[0]} />
          )}
          {canDeploy && offersUpdate && cloud.length > 1 && (
            <AgentUpdatePicker onOpen={() => openTab(EditorTab.DEPLOYMENTS)} />
          )}
          {canDeploy && (
            <Button
              size="sm"
              // Quiet until the agent was tried, and beside Update.
              variant={hub || ((tried || cloud.length > 0) && !offersUpdate) ? 'default' : 'outline'}
              onClick={() => openDeploy(true)}
              disabled={deployOpen || upgrading}
              data-testid="agent-deploy"
            >
              <Rocket className="h-3.5 w-3.5" />
              <Trans>Deploy</Trans>
            </Button>
          )}
          {!hub && (
            <DropdownMenu modal={false}>
              <DropdownMenuTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-8 w-8 text-muted-foreground"
                  aria-label={t`More`}
                  title={t`More`}
                  data-testid="agent-more-menu"
                >
                  <MoreHorizontal className="h-4 w-4" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="min-w-48">
                <DropdownMenuItem onSelect={() => setShareOpen(true)} data-testid="agent-share">
                  <UserPlus />
                  <Trans>Share…</Trans>
                </DropdownMenuItem>
                <DropdownMenuItem
                  onSelect={() => navigation.openDock(DockPointer.forAgentStreamInbox(agent.id))}
                  data-testid="agent-stream-inbox"
                >
                  <Mail />
                  <Trans>Stream Inbox</Trans>
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem className="text-destructive" onSelect={onDelete} data-testid="agent-delete">
                  <Trash2 />
                  <Trans>Delete agent</Trans>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          )}
        </div>
      </div>

      <section className="flex min-h-0 flex-1 flex-col gap-4 px-6" aria-label={t`Agent`}>
        {definitionError && (
          <div
            role="alert"
            className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive"
            data-testid="agent-definition-error"
          >
            <Trans>Could not load the agent's definition: {definitionError.message}</Trans>
          </div>
        )}
        {canDeploy && <AgentDeployWatch agent={agent} reload={reloadPlaces} />}
        {deployOpen && (
          <div className="min-h-0 flex-1 overflow-y-auto pb-5">
            <NewDeploymentWizard
              agent={agent}
              onClose={() => openDeploy(false)}
              onDeployed={() => openTab(EditorTab.DEPLOYMENTS)}
              onOpenInvite={() => openTab(EditorTab.DEPLOYMENTS, true)}
            />
          </div>
        )}
        <Tabs
          value={tab}
          className={cn('flex min-h-0 flex-1 flex-col gap-4', deployOpen && 'hidden')}
          onValueChange={(next) => openTab(next)}
        >
          <TabsList className="shrink-0 self-start">
            <TabsTrigger value={EditorTab.BUILD} data-testid="agent-tab-build">
              <Trans>Build</Trans>
            </TabsTrigger>
            {canDeploy && (
              <TabsTrigger value={EditorTab.DEPLOYMENTS} data-testid="agent-tab-deployments">
                <Trans>Deployments</Trans>
                {shownPlaces > 0 && (
                  <span
                    className="ms-1.5 inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-primary px-1.5 text-[11px] font-semibold tabular-nums leading-none text-primary-foreground"
                    data-testid="agent-tab-deployments-count"
                  >
                    {shownPlaces}
                  </span>
                )}
              </TabsTrigger>
            )}
            <TabsTrigger value={EditorTab.SETTINGS} data-testid="agent-tab-settings">
              <Trans>Settings</Trans>
              {attention > 0 && (
                <span
                  className="ms-1.5 text-amber-500"
                  title={attention === 1 ? t`1 credential needs attention` : t`${attention} credentials need attention`}
                  data-testid="agent-tab-settings-issues"
                >
                  ⚠ {attention}
                </span>
              )}
            </TabsTrigger>
          </TabsList>
          <TabsContent
            value={EditorTab.BUILD}
            className="mt-0 flex min-h-0 flex-1 flex-col overflow-y-auto pb-5 data-[state=inactive]:hidden"
          >
            <AgentBuildTab
              agent={agent}
              built={prompt.trim().length > 0}
              local={localPlace?.deployment ?? null}
              settled={placesSettled}
              onStarted={reloadPlaces}
              next={!tried && placesSettled && cloud.length === 0}
              onAnswered={onAnswered}
              instructions={
                <div
                  className="min-h-0 flex-1 overflow-y-auto text-sm"
                  aria-label={t`System prompt`}
                  data-testid="agent-system-prompt"
                  onBlur={commitPromptOnLeave}
                >
                  {/* One editor at a time: while full screen is open, the prompt is edited there. */}
                  {!promptFull &&
                    promptEditor(<FullScreenButton className="ms-auto" onClick={() => setPromptFull(true)} />)}
                </div>
              }
            />
            <FullScreenView
              open={promptFull}
              onExit={() => {
                setPromptFull(false);
                commit('system_prompt', prompt);
              }}
              title={title || agent.name}
              subtitle={<Trans>Instructions</Trans>}
              icon={
                <AgentAvatar
                  agent={agent}
                  imageUrl={avatarImageUrl}
                  color={profile.color ?? null}
                  className="h-9 w-9 shrink-0"
                  glyphClassName="h-5 w-5 text-lg"
                  fallback={<AgentIcon className="h-5 w-5" />}
                />
              }
            >
              <div
                className="flex min-h-0 flex-1 flex-col overflow-y-auto text-sm"
                data-testid="agent-system-prompt-full"
                onBlur={commitPromptOnLeave}
              >
                {promptEditor()}
              </div>
            </FullScreenView>
          </TabsContent>
          {/* Not force-mounted: read on first open, and the invite codes' 10s poll stops when another tab is shown. */}
          <TabsContent value={EditorTab.DEPLOYMENTS} className="mt-0 min-h-0 flex-1 overflow-y-auto pb-5">
            {invitesOpen ? (
              // The hub row IS the published agent: there is no local version to read there.
              <AgentAutoLaunchTab
                agent={agent}
                version={hub ? HUB_PUBLISHED : version}
                onBack={() => openTab(EditorTab.DEPLOYMENTS)}
              />
            ) : (
              <AgentPlacesColumn agent={agent} onOpenInvite={() => openTab(EditorTab.DEPLOYMENTS, true)} />
            )}
          </TabsContent>
          {/* Kept mounted so a settings draft survives switching tabs. */}
          <TabsContent
            value={EditorTab.SETTINGS}
            forceMount
            className="mt-0 min-h-0 flex-1 overflow-y-auto pb-5 data-[state=inactive]:hidden"
          >
            <AgentSettingsTab
              agent={agent}
              content={content}
              save={save}
              secrets={secrets}
              readOnly={hub || !!definitionError}
            />
          </TabsContent>
        </Tabs>
      </section>
      <ShareAgentDialog
        open={shareOpen}
        onOpenChange={setShareOpen}
        agent={agent}
        version={version}
        onPublished={loadVersion}
      />
    </div>
  );
}
