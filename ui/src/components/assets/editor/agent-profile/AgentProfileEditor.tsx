import { Agent, AGENT_AVATAR_FILE, AGENT_AVATAR_REF, FSRef, setOwnIcon, TypeId, type AgentVersionState } from '@sdk';
import { isPublicPlace, useAgentPlaces } from './use-agent-places';
import { useAgentLauncher } from '@src/components/agents/use-agent-launcher';
import { usePrimaryContentPending } from '@sdk/react/primary-content';
import { isHubOnly } from '@sdk/utils/hub-runtime';
import { Trans, useLingui } from '@lingui/react/macro';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Loader2, Mail, Menu, Play, Rocket, Settings, Trash2 } from 'lucide-react';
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
import { AgentInstructions } from './AgentInstructions';
import { AgentPublished } from './AgentPublished';
import { NewDeploymentWizard } from './NewDeploymentWizard';
import { agentLaunchPath } from './agent-public-access';
import { AgentSettings, isSettingsTab, SettingsTab } from './AgentSettings';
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
import { VersionConflictChip } from '@src/components/version-choice/VersionConflictChip';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { DockPointer } from '@src/navigation/DockPointer';
import { LOCAL_VERSION_KEY } from '@src/components/project-deployments/use-deployment-update';
import { useNestedHost } from '../nested-host';

interface AgentProfileEditorProps {
  /** Always resolved — AssetEditorRouter renders this inside an
   *  EntityResolutionGate, which only calls render() with a non-null entity. */
  agent: Agent;
  /** Primary agent.md ref returned by the entity's record/refs action. */
  mainRef: FSRef;
}

/** Dock options: the settings' open tab (absent: where the agent is published), and the publish card (`?deploy=1`,
 *  which the assistant shows when asked to publish). */
const SETTINGS_TAB_OPTION = 'tab';
const PUBLISH_OPTION = 'deploy';

/**
 * The agent page: who it is, Publish and Try it, then where it is published. Its settings are one menu away, a tab per
 * subject; what is rare (its stream inbox, delete) is in the same menu.
 *
 * The entity record resolves the filesystem authority. The editor always patches agent.md through the same
 * revision-checked document action; the backend preserves YAML and identity data.
 */
export function AgentProfileEditor({ agent, mainRef }: AgentProfileEditorProps) {
  const { t } = useLingui();
  const hub = isHubOnly();
  // Held here so the menu's Settings says when a credential needs a person before it is opened.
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
  const content = useMarkdownContent(mainRef, {
    autoSave: !hub,
    autoSaveMs: 2000,
    reloadKey: entityReloadKey(agent.updated_date),
  });
  const contentRef = useRef(content);
  contentRef.current = content;
  const profile = content.typedFields as Partial<Agent>;
  // A hub serves no agent document, so its draft title is empty: the agent's own name is the title then.
  const title = content.fields.title || (hub || content.loadError ? agent.displayName : '') || '';
  const description = content.fields.description ?? '';
  const prompt = content.body;
  const [avatarRevision, setAvatarRevision] = useState(0);
  const [version, setVersion] = useState<AgentVersionState | null>(null);
  // The channels people reach this agent on, drawn in the header as the stream inbox draws them. A mark opens the
  // agent's stream inbox on that channel; connecting one is in its Settings.
  const channelsOwner = useMemo(() => new TypeId(Agent.type, agent.id), [agent.id]);
  const { rows: channelRows, specFor: channelSpecFor } = useAttachedChannels(hub ? null : channelsOwner);
  const openChannel = useCallback(
    (key: string) => navigation.openDock(DockPointer.forAgentStreamInbox(agent.id, { channel: key })),
    [navigation, agent.id],
  );
  // Who may deploy is the hub's policy (owner or admin): anyone else sees none of it. On the desktop the agent is the
  // author's own (its read carries no permissions).
  const canDeploy = canDo(agent, 'public_deployments') ?? !hub;
  const { places, settled: placesSettled, reload: reloadPlaces } = useAgentPlaces(agent);
  // Hold background chrome queries until this agent's deployments resolve so the
  // Deployments list and the sidebar's "Add schedule" button enable promptly.
  // `settled`, not `places`: after a failed read `places` stays null, and the hold would never end.
  usePrimaryContentPending(!placesSettled);
  // What is shown lives in the URL: saving the agent re-renders the editor, and a view kept only in state would snap
  // back. Someone who may not publish has only the settings to see.
  const asked = currentDock?.options?.[SETTINGS_TAB_OPTION];
  const settingsTab = isSettingsTab(asked) ? asked : canDeploy ? null : SettingsTab.About;
  // While a publish runs its dialog stays, but the URL is already where it ends: a refresh in the middle shows what was
  // published, not step one again.
  const [publishing, setPublishing] = useState(false);
  const publishOpen = canDeploy && (publishing || !!currentDock?.options?.[PUBLISH_OPTION]);
  const show = (tab: SettingsTab | null, publish = false) =>
    currentDock &&
    navigation.openDock(
      currentDock.withOption(SETTINGS_TAB_OPTION, tab).withOption(PUBLISH_OPTION, publish ? '1' : null),
    );
  const [promptFull, setPromptFull] = useState(false);
  const { launch, busyId } = useAgentLauncher();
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

  // A deploy publishes the agent without touching its row, so the header follows the deployments too: without this it
  // still said "Not published yet" after one, until the page was reopened.
  const cloud = (places ?? []).filter((p) => !p.is_local && !isPublicPlace(p.deployment)).map((p) => p.deployment);
  const upgrade = cloud.length === 1 ? cloud[0].pending_upgrade : null;
  const upgrading = !!upgrade && (upgrade.now || !!upgrade.started_at);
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
    // `flush`, not `save`: an autosave under way does not make this one fail.
    const operation = writeQueueRef.current.then(() => contentRef.current.flush());
    writeQueueRef.current = operation;
    return operation;
  }, []);

  // Set only by a save that wrote (an autosave too), so a blur on an untouched field is not an edit.
  const { lastSync } = content;
  useEffect(() => {
    if (!lastSync) return;
    agentRef.current.markEdit();
    // A saved agent.md in a git checkout is auto-committed server-side
    // (`asset_versioning`), which moves the branch ahead of its remote with
    // no event of its own. Say so on the preflight channel, so the Git share
    // surfaces re-ask instead of claiming nothing is pending.
    invalidateGitPreflight(agentRef.current.typeId);
  }, [lastSync]);

  // A tab press closes the open tab without a blur: what was typed in it is saved now.
  useEffect(() => {
    if (contentRef.current.isDirty()) void save({});
  }, [settingsTab, save]);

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
  // On the hub there is no project to chat in: it goes to the agent's launch page, which opens the person's own box
  // when the agent is public and otherwise says what to ask its owner for.
  const tryIn = currentDock?.scopeProjectId ?? agent.project_id ?? null;
  const cannotTry = hub
    ? null
    : !prompt.trim() && !definitionError
      ? t`Nothing to talk to yet. Write its instructions first.`
      : !tryIn
        ? t`Move the agent into a project to try it here.`
        : null;
  const tryIt = async () => {
    if (hub) return void routerNavigate(agentLaunchPath(agent));
    // The chat reads the saved file: what was just typed is written first. A refused save says so above.
    if (contentRef.current.isDirty() && !(await save({}))) return;
    await launch(agent, tryIn);
  };
  const promptMode = hub || definitionError ? 'view' : 'editor';
  const promptEditor = (toolbarRight?: React.ReactNode) => (
    <MilkdownEditor
      content={prompt}
      onChange={onPromptChange}
      editorMode={promptMode}
      projectId={agent.project_id}
      toolbarRight={toolbarRight}
    />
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
            {!hub && !upgrading && (
              <VersionConflictChip projectId={agent.project_id ?? null} commits={!!version?.git_native && pending > 0}>
                {pending > 0 && (
                  <span
                    className="shrink-0 rounded-full bg-amber-500/15 px-2 py-0.5 text-xs font-medium text-amber-700 dark:text-amber-400"
                    data-testid="agent-pending"
                  >
                    {pending === 1 ? t`1 change not published` : t`${pending} changes not published`}
                  </span>
                )}
              </VersionConflictChip>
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
          {channelRows.length > 0 && (
            <div className="mt-2" data-testid="agent-header-channels">
              <AttachedChannelsBar
                owner={channelsOwner}
                rows={channelRows}
                specFor={channelSpecFor}
                marksOnly
                onMarkPress={openChannel}
              />
            </div>
          )}
        </div>
      </div>

      <div className="flex shrink-0 items-start justify-between gap-4 px-6 pb-4">
        <div className="flex flex-wrap items-center gap-2">
          {canDeploy && (
            <Button
              className="h-10 px-5"
              // The one thing to do until it is published, quiet after.
              variant={cloud.length > 0 ? 'outline' : 'default'}
              onClick={() => show(null, true)}
              disabled={publishOpen || upgrading}
              data-testid="agent-deploy"
            >
              <Rocket className="h-4 w-4" />
              <Trans>Publish</Trans>
            </Button>
          )}
          <Button
            className="h-10 px-5"
            variant={canDeploy ? 'outline' : 'default'}
            onClick={() => void tryIt()}
            disabled={publishOpen || !!cannotTry || busyId === agent.id}
            title={cannotTry ?? undefined}
            data-testid="agent-run"
          >
            {busyId === agent.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
            <Trans>Try it</Trans>
          </Button>
        </div>
        {/* On the hub the menu holds only Settings, which someone who may not publish is looking at already. */}
        {(!hub || canDeploy) && (
          <DropdownMenu modal={false}>
            <DropdownMenuTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-10 w-10 data-[state=open]:bg-accent"
                aria-label={t`More`}
                title={t`More`}
                data-testid="agent-more-menu"
              >
                <Menu className="h-4 w-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="min-w-48">
              <DropdownMenuItem
                onSelect={() => show(settingsTab ?? (attention > 0 ? SettingsTab.Environment : SettingsTab.About))}
                data-testid="agent-settings-open"
              >
                <Settings />
                <Trans>Settings</Trans>
                {attention > 0 && (
                  <span
                    className="ms-auto text-xs text-amber-500"
                    title={
                      attention === 1 ? t`1 credential needs attention` : t`${attention} credentials need attention`
                    }
                    data-testid="agent-settings-issues"
                  >
                    ⚠ {attention}
                  </span>
                )}
              </DropdownMenuItem>
              {!hub && (
                <>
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
                </>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </div>

      <section className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 pb-5" aria-label={t`Agent`}>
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
        {publishOpen ? (
          <NewDeploymentWizard
            agent={agent}
            onClose={() => {
              setPublishing(false);
              show(settingsTab);
            }}
            onDeploying={() => {
              setPublishing(true);
              show(null);
            }}
            onDeployed={(mainAgent) => {
              setPublishing(false);
              // Its card is on the page of the agent it runs.
              if (mainAgent && mainAgent.id !== agent.id)
                navigation.openDock(DockPointer.forAssetEditorByTypeId(Agent.type, mainAgent.typeId));
              else show(null);
            }}
          />
        ) : settingsTab ? (
          <AgentSettings
            agent={agent}
            content={content}
            save={save}
            secrets={secrets}
            readOnly={hub || !!definitionError}
            tab={settingsTab}
            onTab={(tab) => show(tab)}
            onBack={canDeploy ? () => show(null) : undefined}
            instructions={
              <AgentInstructions
                agent={agent}
                editor={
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
            }
          />
        ) : (
          <AgentPublished agent={agent} onPublish={() => show(null, true)} />
        )}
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
      </section>
    </div>
  );
}
