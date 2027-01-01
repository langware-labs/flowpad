import { Avatar, AvatarFallback, AvatarImage } from '@src/components/ui/avatar';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { SettingsPane } from '@src/components/ui/settings-pane';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@src/components/ui/tooltip';
import {
  Building2,
  Cloud,
  Globe,
  HelpCircle,
  LogIn,
  LogOut,
  Plug,
  Settings,
  User as UserIcon,
  Wrench,
  Zap,
} from 'lucide-react';
import { notify } from '@src/notifications';

import { UserMenuHeader } from './user-menu-header';
import { WorkspaceSubmenu } from '@src/components/workspace/workspace-switcher';
import { isHubOnly } from '@src/navigation/hub-runtime';
import { DockPointer } from '@src/navigation/DockPointer';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { setDev, useIsDev } from '@src/components/view-mode';
import { cn } from '@src/lib/utils';

import { trackEvent } from '@src/utils/analytics';
import { redirectToConsole } from '@src/utils/navigation';
import {
  SubAgent,
  cloudManager,
  dataContext,
  ExpansionRequest,
  HubConnectionStatus,
  HubLoginStatus,
  navigator,
  Page,
  PAGE_TYPE,
  PageId,
  QueryFilter,
  QueryRequest,
  TypeId,
  ViewType,
  WorldViewProjection,
} from '@sdk';
import {
  useAuth,
  useCloudStatus,
  useConnectionStatus,
  useContext,
  useEntitiesQuery,
  useEntity,
  useWatch,
} from '@sdk/react/hooks';
import { getIconPacks, resolveIcon } from '@sdk/icons';
import { FlowIcon } from '@sdk/react/FlowIcon';
import { usePrivacyMode } from '@src/hooks/use-privacy-mode';
import { useCloudAuthed } from '@src/hooks/use-cloud-authed';
import { useMembershipAvailability } from '@src/hooks/use-membership-availability';
import { guardCloudAction } from '@src/services/privacy-guard';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import { SerializedElementNode, SerializedLexicalNode, SerializedTextNode } from 'lexical';
import { lazy, memo, Suspense, useCallback, useEffect, useMemo, useState } from 'react';

const AccountInfo = lazy(() =>
  import('@src/components/account/account-info').then((m) => ({ default: m.AccountInfo })),
);
import { useParams } from 'react-router';
import { Trans, useLingui } from '@lingui/react/macro';
import { useUiActionRequest } from '@src/navigation/ui-actions';

function isDefaultEmptyLexicalContent(content: { root: { children: SerializedLexicalNode[] } }): boolean {
  if (content.root?.children?.length !== 1) return false;

  const firstChild = content.root.children[0];
  if (firstChild.type !== 'paragraph') return false;

  const paragraphNode = firstChild as SerializedElementNode;
  if (paragraphNode.children?.length !== 1) return false;

  const textNode = paragraphNode.children[0] as SerializedTextNode;
  return textNode.type === 'text' && textNode.text === '';
}

function extractTextFromAnyNode(node: SerializedLexicalNode): string {
  if (!node) return '';

  if (node.type === 'text') {
    return (node as SerializedTextNode).text || '';
  }

  if (node.type === 'list') {
    const listNode = node as SerializedElementNode & { listType?: string };
    const listType = listNode.listType || 'bullet';
    return (listNode.children || [])
      .map((item: SerializedLexicalNode, index: number) => {
        const itemText = extractTextFromAnyNode(item);
        switch (listType) {
          case 'number':
            return `${index + 1}. ${itemText}`;
          case 'check': {
            const checkbox = (item as SerializedLexicalNode & { checked?: boolean }).checked ? '[x]' : '[ ]';
            return `${checkbox} ${itemText}`;
          }
          default:
            return `- ${itemText}`;
        }
      })
      .join('\n');
  }

  // Handle list items, paragraphs, and other container nodes
  const elementNode = node as SerializedElementNode;
  if (Array.isArray(elementNode.children)) {
    return elementNode.children.map(extractTextFromAnyNode).join('');
  }

  return '';
}

function extractRulesFromLexical(content: { root: { children: SerializedElementNode[] } }): string {
  if (isDefaultEmptyLexicalContent(content)) {
    return '';
  }

  const rootChildren = content.root?.children || [];
  return rootChildren.map(extractTextFromAnyNode).filter(Boolean).join('\n\n');
}

function parseRulesContent(rawContent: string): string {
  try {
    return extractRulesFromLexical(JSON.parse(rawContent));
  } catch {
    return rawContent;
  }
}

const agentQuery = new ExpansionRequest({ expand: ['permissions'] });
const instructionsQueryFilter = new QueryFilter({
  expand: ['blobs', 'permissions'],
  match: {
    op: '$IN',
    operands: [
      PAGE_TYPE.INSTRUCTIONS,
      {
        op: '$PROP',
        operands: ['tags'],
      },
    ],
  },
});

function cloudConnectionLabel(status: HubConnectionStatus): string {
  switch (status) {
    case 'verified':
      return 'connection verified';
    case 'connected':
      return 'connected';
    case 'connecting':
      return 'connecting';
    case 'auth_rejected':
      return 'connection rejected';
    case 'error':
      return 'connection error';
    case 'disconnected':
      return 'not connected';
  }
}

function cloudLoginTooltip(
  loginStatus: HubLoginStatus,
  connectionStatus: HubConnectionStatus,
  cloudUrl: string,
  email?: string,
): string {
  if (loginStatus === 'logged_in') {
    const conn = cloudConnectionLabel(connectionStatus);
    if (email && cloudUrl) return `${email} is logged into ${cloudUrl} (${conn})`;
    if (email) return `${email} is logged in (${conn})`;
    return cloudUrl ? `Logged in to ${cloudUrl} (${conn})` : `Logged in (${conn})`;
  }
  if (loginStatus === 'logging_in') return cloudUrl ? `Signing in to ${cloudUrl}…` : 'Signing in…';
  if (loginStatus === 'login_failed') return 'Login failed';
  return cloudUrl ? `Not logged in (${cloudUrl})` : 'Not logged in';
}

/**
 * Avatar status dot. Encodes the (login, connection) tuple:
 *   logged_in + verified/connected → green
 *   logged_in + connecting → amber spinner (rendered as pulse)
 *   logged_in + auth_rejected/error/disconnected → amber/red dot
 *   logged_out → no dot
 */
function statusDotClass(login: HubLoginStatus, connection: HubConnectionStatus): string | null {
  if (login !== 'logged_in') return null;
  if (connection === 'verified' || connection === 'connected') {
    return 'bg-green-500';
  }
  if (connection === 'connecting') {
    return 'bg-amber-400 animate-pulse';
  }
  if (connection === 'auth_rejected') {
    return 'bg-red-500';
  }
  // error | disconnected
  return 'bg-amber-500';
}

/** Reads the route's agent for the menu, so that a navigation that keeps it does not draw the menu again. */
export function UserDropdown() {
  const { agentId } = useParams();
  return <UserMenu agentId={agentId} />;
}

const UserMenu = memo(function UserMenu({ agentId }: { agentId: string | undefined }) {
  const { t } = useLingui();
  const { user, currentUser, currentPrincipal } = useAuth();
  // The chip shows WHO is signed in: a person, or the agent's Identity on its own box (no email there).
  const me = currentPrincipal;
  const myEmail = currentUser?.email;
  const { isConnected } = useConnectionStatus();
  const devMode = useIsDev();
  const { cloudLoginAvailable } = useContext();
  // In Local (private) data-privacy mode the cloud is off-limits, so no login
  // affordance is shown at all.
  const { isLocal } = usePrivacyMode();
  const { available: membershipAvailable } = useMembershipAvailability();
  // App-settings dock viewer — relocated here from the footer (which now hosts
  // the data-privacy control in place of the old gear).
  const navigation = useNavigationActions();
  const TagIcon = iconForType('tag');
  const { login, connection, cloudUrl } = useCloudStatus();
  const dotClass = statusDotClass(login.status, connection.status);
  // The avatar needs a hub sign-in, not just the local desktop user (always set) —
  // otherwise a dropped login keeps drawing the local initials and no Sign in button.
  const cloudAuthed = useCloudAuthed();
  const showAvatar = isLocal ? Boolean(user) : cloudAuthed;
  // Derive up-to-2-char initials from whatever identity we have. `currentUser`
  // is `cloudUser ?? localUser`, so after cloud logout it falls back to the
  // local desktop user — we still show those initials rather than blanking the
  // avatar to a question mark. The glyph only appears when there is genuinely no
  // user at all. The cloud *picture* stays gated on `cloudLoginAvailable` below.
  const avatarInitials = me
    ? (me.name || myEmail?.split('@')[0] || '?')
        .split(/[\s._-]+/)
        .map((n: string) => n[0])
        .join('')
        .toUpperCase()
        .slice(0, 2)
    : null;
  // `picture` carries two unrelated things now. A human's is a URL from the
  // identity provider; a deployed agent's is the icon TOKEN its Agent row was
  // authored with (an emoji or a lucide name — `/current-principal` projects
  // `identity.avatar` straight into this field). Feed a token to <img src> and
  // it 404s, so discriminate: URL → image, known token → glyph, anything else →
  // initials, same order of preference as the rest of the app.
  const picture = cloudLoginAvailable ? (me?.picture ?? '') : '';
  const pictureIsUrl = /^(https?:|data:|\/)/.test(picture);
  // A token is a glyph we can actually draw. Resolution answers that directly
  // and better than the regex it replaces: an emoji is not a legal tag, so it
  // comes back as text and IS drawable, while a bare word like "pirate" is a
  // legal tag that nothing claims — `none` — and falls through to initials
  // rather than putting literal text in the avatar circle.
  const pictureIsToken = !!picture && !pictureIsUrl && resolveIcon(picture, getIconPacks()).kind !== 'none';
  const pictureIcon = pictureIsToken ? <FlowIcon icon={picture} className="h-5 w-5" /> : null;
  // Subtitle under the name. `title` is a BASE-entity field in both repos
  // (flow_sdk `Entity.title`, hub `Entity.title`, and `APIEntity.title` here),
  // so it needs no cast and no per-type plumbing: the hub sends it for an agent
  // principal, and a human's is whatever they set. Absent → the line is skipped
  // and the email moves up. The email is its own line below, never this one.
  const profileTitle = me?.title || null;
  const agentTypeId = useMemo(() => (agentId ? new TypeId(SubAgent.type, agentId) : null), [agentId]);
  const { data: agent } = useEntity<SubAgent>(agentTypeId, {
    query: user ? agentQuery : new ExpansionRequest({}),
  });
  const isOwner = useMemo(() => agent?.ImOwner || false, [agent]);
  const instructionsScope = useMemo(() => (agentTypeId ? [agentTypeId] : []), [agentTypeId]);
  const instructionsRequest = useMemo(
    () =>
      new QueryRequest({
        type: Page.type,
        query: instructionsQueryFilter,
        scope: instructionsScope,
        name: 'UserDropdown-instructions',
      }),
    [instructionsScope],
  );
  const { data: instructionsPages } = useEntitiesQuery<Page>(instructionsRequest, {
    enabled: isOwner && instructionsScope.length > 0,
  });
  const instructionsPage = useMemo(() => instructionsPages?.[0], [instructionsPages]);
  const instructionsPageTypeId = useMemo(() => instructionsPage?.typeId, [instructionsPage]);

  // Prevent unnecessary watch updates by stabilizing the watch condition
  const shouldWatch = useMemo(() => isOwner && !!instructionsPageTypeId, [isOwner, instructionsPageTypeId]);
  useWatch(shouldWatch ? instructionsPageTypeId || null : null, shouldWatch);
  const rules = useMemo(
    () => (instructionsPage?.raw_content ? parseRulesContent(instructionsPage.raw_content) : ''),
    [instructionsPage?.raw_content],
  );

  const handleLogout = useCallback(async () => {
    try {
      await dataContext.cloudLogout();
    } catch (e) {
      console.error('[Logout] Failed:', e);
    }
  }, []);

  const handleCloudLogin = useCallback(async () => {
    // Hidden in Local mode (below), but route through the single guard too so
    // every login entry point shares one defensive seam + standardized notice.
    if (!guardCloudAction('login')) return;
    try {
      await cloudManager.login();
    } catch (e) {
      // Surface as a Sonner toast immediately so the user gets a visible
      // popup even if the hub-side hub_client_error WS broadcast didn't
      // make it through (e.g. WS still reconnecting). The error message
      // is already user-friendly — produced server-side in
      // ``flow_sdk/cli/auth/cloud_login.py::_post_cloud_login``.
      const message = e instanceof Error ? e.message : 'Cloud sign-in failed.';
      // Categorize for the toast title so the user immediately knows the
      // KIND of failure; description carries the specific copy.
      let title = 'Cloud sign-in failed';
      let description = message;
      if (/cloud is not available/i.test(message)) {
        title = 'Cloud is not available';
        description = message.replace(/^cloud is not available\.?\s*/i, '');
      } else if (/invalid email or password|invalid credentials/i.test(message)) {
        title = 'Invalid credentials';
        description = message;
      } else if (/access denied/i.test(message)) {
        title = 'Cloud access denied';
        description = message;
      } else if (/not configured/i.test(message)) {
        title = 'Cloud is not configured';
        description = message;
      }
      notify.error({ title, message: description });
      console.error('[Cloud Login] Failed:', e);
    }
  }, []);

  const handleOpenFlowpadCloud = useCallback(() => {
    window.open('https://app.flowpad.ai', '_blank', 'noopener,noreferrer');
  }, []);

  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  const [isAccountDialogOpen, setIsAccountDialogOpen] = useState(false);
  // "open settings" / "open the database settings" (smart navigation): the same dialog, on that tab.
  const [accountTab, setAccountTab] = useState<string | undefined>();
  useUiActionRequest(['settings-dialog', 'settings-database', 'settings-secrets'], (id) => {
    setAccountTab(id === 'settings-dialog' ? undefined : id.slice('settings-'.length));
    setIsAccountDialogOpen(true);
  });

  useEffect(() => {
    const handler = () => setIsAccountDialogOpen(false);
    window.addEventListener('close-account-dialog', handler);
    return () => window.removeEventListener('close-account-dialog', handler);
  }, []);

  const handleSaveRules = useCallback(
    (newRules: string) => {
      if (!user || !isOwner || !agent) {
        return;
      }

      console.log('Saving new rules:', newRules);

      void (async () => {
        try {
          let currentInstructionsPage = instructionsPage;
          if (!currentInstructionsPage) {
            console.log('No page found, creating new one');
            currentInstructionsPage = new Page({ title: t`Instructions`, tags: [PAGE_TYPE.INSTRUCTIONS] });
            await currentInstructionsPage.save([agent.typeId]);
            // Get the chatbot to call ingest
            await agent.ingest([], [], [], [currentInstructionsPage.typeId]);
          }

          // Format the content as Lexical editor JSON
          const lexicalContent = {
            root: {
              children: [
                {
                  children: [
                    {
                      detail: 0,
                      format: 0,
                      mode: 'normal',
                      style: '',
                      text: newRules,
                      type: 'text',
                      version: 1,
                    },
                  ],
                  direction: 'ltr',
                  format: '',
                  indent: 0,
                  type: 'paragraph',
                  version: 1,
                },
              ],
              direction: 'ltr',
              format: '',
              indent: 0,
              type: 'root',
              version: 1,
            },
          };

          // Set raw_content with properly formatted JSON
          currentInstructionsPage.raw_content = JSON.stringify(lexicalContent);
          await currentInstructionsPage.save();
          console.log('Rules saved successfully');
        } catch (error) {
          console.error('Error saving rules:', error);
        }
      })();
    },
    [user, isOwner, agent, instructionsPage],
  );

  return (
    <>
      <SettingsPane
        isOpen={isSettingsOpen}
        onClose={() => setIsSettingsOpen(false)}
        onSave={handleSaveRules}
        initialRules={rules}
      />

      <Dialog open={isAccountDialogOpen} onOpenChange={setIsAccountDialogOpen}>
        <DialogContent className="flex h-[520px] max-w-lg flex-col">
          <DialogHeader className="shrink-0">
            <DialogTitle>
              <Trans>Settings</Trans>
            </DialogTitle>
            <DialogDescription>
              <Trans>Configure your account, app preferences, and notifications</Trans>
            </DialogDescription>
          </DialogHeader>
          {isAccountDialogOpen && currentUser && (
            <Suspense fallback={null}>
              <AccountInfo user={currentUser} tab={accountTab} onNavigate={() => setIsAccountDialogOpen(false)} />
            </Suspense>
          )}
        </DialogContent>
      </Dialog>

      <div className="flex flex-col items-center gap-2">
        {showAvatar ? (
          <>
            <TooltipProvider>
              <Tooltip>
                {/* Non-modal: its items open dialogs (Settings, New workspace…). A modal menu
                    locks `body` (pointer-events: none) while it is still closing, the dialog
                    opening on top records that lock as the page's own, and restores it on
                    close — leaving the whole app unclickable until a reload. */}
                <DropdownMenu modal={false}>
                  <TooltipTrigger asChild>
                    <DropdownMenuTrigger asChild>
                      {/* The fire ring marks developer mode — unless the box is
                          unreachable, whose orange pulse must not be mistaken for it. */}
                      <div
                        className={cn(
                          'relative cursor-pointer rounded-full',
                          devMode && isConnected && 'dev-fire-ring',
                        )}
                        data-dev-mode={devMode ? 'true' : undefined}
                      >
                        <Avatar
                          className={cn(
                            'h-8 w-8 transition-opacity hover:opacity-80',
                            !isConnected && 'animate-pulse shadow-[0_0_8px_2px_rgba(249,115,22,0.6)] ring-2 ring-orange-500',
                          )}
                          title={!isConnected ? t`Service unavailable` : undefined}
                          data-testid="agent-page-user-avatar"
                        >
                          {cloudLoginAvailable && pictureIsUrl && (
                            <AvatarImage
                              src={me!.picture}
                              alt={me?.name ?? myEmail ?? ''}
                            />
                          )}
                          <AvatarFallback>
                            {pictureIcon ?? avatarInitials ?? <HelpCircle className="h-5 w-5 text-muted-foreground" />}
                          </AvatarFallback>
                        </Avatar>
                        {dotClass && (
                          <span
                            className={`absolute bottom-0 right-0 h-2.5 w-2.5 rounded-full ring-2 ring-background ${dotClass}`}
                          />
                        )}
                      </div>
                    </DropdownMenuTrigger>
                  </TooltipTrigger>
                  <TooltipContent side="top">
                    {cloudLoginTooltip(login.status, connection.status, cloudUrl, myEmail ?? me?.name)}
                  </TooltipContent>
                  <DropdownMenuContent align="end" className="w-64 p-0">
                    <UserMenuHeader
                      name={me?.name}
                      title={profileTitle}
                      email={myEmail}
                      pictureUrl={pictureIsUrl ? picture : null}
                      pictureIcon={pictureIcon}
                      initials={avatarInitials}
                      // Desk only: a workspace is a folder of projects on this machine.
                      bannerSlot={isHubOnly() ? undefined : <WorkspaceSubmenu />}
                      devMode={devMode}
                      onAvatarDoubleClick={() => setDev()}
                    />
                    {/* Rule between who you are and what you can do. `mx-0` so it
                    spans the full menu width — the header block is full-bleed
                    (its backdrop reaches both edges) and an inset rule would
                    read as belonging to the items rather than closing the
                    identity block. */}
                    <DropdownMenuSeparator className="mx-0 my-0" />
                    <div className="p-1">
                      {isOwner && agentId && (
                        <>
                          <DropdownMenuItem onClick={() => setIsSettingsOpen(true)} className="cursor-pointer">
                            <Settings className="me-2 h-4 w-4" />
                            <Trans>Settings</Trans>
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            onClick={() => redirectToConsole(agentId)}
                            onMouseDown={(e) => {
                              if (e.button === 1) {
                                e.preventDefault();
                                redirectToConsole(agentId, true);
                              }
                            }}
                            className="cursor-pointer"
                          >
                            <Wrench className="me-2 h-4 w-4" />
                            <Trans>Go to Console</Trans>
                          </DropdownMenuItem>
                        </>
                      )}
                      {isHubOnly() && (
                        <DropdownMenuItem
                          onClick={() => navigation.openPage(PageId.HUB, ViewType.WORLDVIEW, WorldViewProjection.WORLD)}
                          className="cursor-pointer"
                          data-testid="app-worldview-button"
                        >
                          <Globe className="me-2 h-4 w-4" />
                          <Trans>World view</Trans>
                        </DropdownMenuItem>
                      )}
                      <DropdownMenuItem
                        onClick={() => navigation.openPreferences()}
                        className="cursor-pointer"
                        data-testid="app-preferences-button"
                      >
                        <Settings className="me-2 h-4 w-4" />
                        <Trans>Preferences</Trans>
                      </DropdownMenuItem>
                      {/* Desk screens: the hub has neither. */}
                      {dataContext.caps.localFiles && (
                        <>
                          <DropdownMenuItem
                            onClick={() => navigation.openDock(DockPointer.forAutomations())}
                            className="cursor-pointer"
                            data-testid="app-automations-button"
                          >
                            <Zap className="me-2 h-4 w-4" />
                            <Trans>Automations</Trans>
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            onClick={() => navigation.openDock(DockPointer.forTagBrowser())}
                            className="cursor-pointer"
                            data-testid="app-tags-button"
                          >
                            <TagIcon className="me-2 h-4 w-4" />
                            <Trans>Tags</Trans>
                          </DropdownMenuItem>
                        </>
                      )}
                      <DropdownMenuItem
                        onClick={() => navigation.openCredentials()}
                        className="cursor-pointer"
                        data-testid="app-credentials-button"
                      >
                        <Plug className="me-2 h-4 w-4" />
                        <Trans>Connections</Trans>
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        onClick={() => setIsAccountDialogOpen(true)}
                        className="cursor-pointer"
                        data-testid="agent-page-account-details-button"
                      >
                        <UserIcon className="me-2 h-4 w-4" />
                        <Trans>Settings</Trans>
                      </DropdownMenuItem>
                      {membershipAvailable && (
                        <DropdownMenuItem
                          onClick={() => navigation.openPage(PageId.HUB, ViewType.ORGANIZATION)}
                          className="cursor-pointer"
                          data-testid="app-organization-button"
                        >
                          <Building2 className="me-2 h-4 w-4" />
                          <Trans>Organization</Trans>
                        </DropdownMenuItem>
                      )}
                      {/* Logout below = *cloud* logout. A local-only user (no cloud
                    login) is anonymous — the Login branch should fire. If you
                    see Logout without being cloud-logged-in, cloudLoginAvailable
                    is stale (cloudManager state didn't match /cloud/status). */}
                      {cloudLoginAvailable ? (
                        <>
                          <DropdownMenuItem onClick={handleOpenFlowpadCloud} className="cursor-pointer">
                            <Cloud className="me-2 h-4 w-4" />
                            <Trans>Flowpad Cloud</Trans>
                          </DropdownMenuItem>
                          {/* A cloud box's sign-in was set up by the hub; signing out here would
                              strand it. The box's card on the hub has its own sign-out. */}
                          {!dataContext.caps.hubOwnsAccount && (
                            <DropdownMenuItem
                              onClick={() => void handleLogout()}
                              className="cursor-pointer text-red-500 focus:text-red-500"
                            >
                              <LogOut className="me-2 h-4 w-4" />
                              <Trans>Logout</Trans>
                            </DropdownMenuItem>
                          )}
                        </>
                      ) : isLocal ? null : (
                        <DropdownMenuItem
                          onClick={() => void handleCloudLogin()}
                          title={cloudManager.cloudUrl ? `Logging in to ${cloudManager.cloudUrl}` : undefined}
                          className="cursor-pointer"
                        >
                          <LogIn className="me-2 h-4 w-4" />
                          <Trans>Login</Trans>
                        </DropdownMenuItem>
                      )}
                    </div>
                  </DropdownMenuContent>
                </DropdownMenu>
              </Tooltip>
            </TooltipProvider>
          </>
        ) : isLocal ? null : (
          // Logged-out: the avatar's slot becomes a filled Sign in button with a red dot
          // and a label, so a dropped login is visible without hovering.
          <TooltipProvider>
            <Tooltip>
              <div className="flex flex-col items-center gap-1">
                <TooltipTrigger asChild>
                  <Button
                    variant="default"
                    size="icon"
                    aria-label={t`Sign in`}
                    data-testid="user-login-button"
                    onClick={() => {
                      trackEvent({ event: 'login_clicked', event_source: 'page_header' });
                      void navigator.navigateToLogin();
                    }}
                    className="relative h-8 w-8 rounded-full shadow-sm ring-2 ring-primary/40"
                  >
                    <LogIn className="h-4 w-4" />
                    <span aria-hidden className="absolute -right-0.5 -top-0.5 h-2 w-2 rounded-full bg-destructive" />
                  </Button>
                </TooltipTrigger>
                <span aria-hidden className="text-[10px] font-medium leading-none text-primary">
                  <Trans>Sign in</Trans>
                </span>
              </div>
              <TooltipContent side="top">{cloudLoginTooltip('logged_out', 'disconnected', cloudUrl)}</TooltipContent>
            </Tooltip>
          </TooltipProvider>
        )}
      </div>
    </>
  );
});
