import { useMemo, useState } from 'react';
import { Agent, Project, TypeId } from '@sdk';
import { ShareAgentDialog } from '@src/components/assets/editor/agent-profile/ShareAgentDialog';
import { useAgentProjectId } from '@src/components/assets/editor/agent-profile/use-agent-secrets';
import { compactEntityActionClassName } from '@src/components/entity-actions/action-button-styles';
import { FavoriteStar } from '@src/components/favorites/FavoriteStar';
import { ShareButton } from '@src/components/entity-actions/ShareButton';
import { ShareToConversationDialog } from '@src/components/share-to-conversation/ShareToConversationDialog';
import { PublishProjectDialog } from '@src/components/project-home/PublishProjectDialog';
import { useEntity } from '@src/hooks/entity-hooks';
import { agenticProcessShareSource, genericEntityShareSource, projectShareSource } from '@src/hooks/share-sources';
import { useEntityShare } from '@src/hooks/use-entity-share';
import { cn } from '@src/lib/utils';
import { CloudAssetPublishButton } from './CloudAssetPublishButton';
import { ContextMenuButton } from './ContextMenuButton';
import { isHubOnly } from '@src/navigation/hub-runtime';

type Variant = 'prominent' | 'compact';

export interface EntityActionsToolbarProps {
  typeId: TypeId;
  /** Display label for the favorite tile when the user toggles it on. */
  favoriteTitle: string;
  /** Optional icon key persisted on the bookmark.data; the home desktop grid uses it. */
  favoriteIcon?: string;
  /**
   * 'prominent' renders Share as a labeled pill.
   * 'compact' (default) renders every action as a same-sized icon button.
   */
  variant?: Variant;
  /** Slot for caller-supplied actions before the toolbar's own (the bar's Record screen). */
  leading?: React.ReactNode;
  /** Slot for caller-supplied extra trailing actions (e.g. <ExportEntityButton>). */
  trailing?: React.ReactNode;
  /**
   * Drop the favorite star. For a host that renders its OWN star because it
   * needs to wrap it — the navigation bar hangs the bookmarks menu off it — so
   * that there is exactly one star rather than two side by side.
   */
  hideFavorite?: boolean;
  /** Show the Context button (the entity's context, both directions). The navigation bar asks for it. */
  showContext?: boolean;
  onShared?: () => void;
  className?: string;
}

/**
 * Generic Share + Favorite toolbar — drop into any entity surface.
 *
 *   <EntityActionsToolbar typeId={process.typeId} favoriteTitle="My session" variant="prominent" />
 *
 * Share opens the ShareToConversationDialog; an agent in a project shares that project (ShareAgentDialog).
 * Favorite is the existing FavoriteStar
 * — persists a Bookmark(bookmark_type=favorite) that the desktop
 * renders. For export/download, compose <ExportEntityButton> (e.g. via `trailing`).
 */
export function EntityActionsToolbar({
  typeId,
  favoriteTitle,
  favoriteIcon,
  variant = 'compact',
  leading,
  trailing,
  hideFavorite = false,
  showContext = false,
  onShared,
  className,
}: EntityActionsToolbarProps) {
  const [shareOpen, setShareOpen] = useState(false);
  const [publishOpen, setPublishOpen] = useState(false);
  const { canShare, isAgenticProcess } = useEntityShare(typeId);
  // A Project's share invites people to it, which needs its hub row: an
  // unpublished Project gets the publish popup BEFORE the share dialog.
  const isProject = typeId.type === Project.type;
  const { data: project } = useEntity<Project>(isProject ? typeId : null);
  const isAgent = typeId.type === Agent.type;
  const { data: agent } = useEntity<Agent>(isAgent ? typeId : null);
  const agentProjectId = useAgentProjectId(agent?.shipped ? null : (agent ?? null));
  const { data: agentProject } = useEntity<Project>(agentProjectId ? new TypeId(Project.type, agentProjectId) : null);
  // Which share an agent gets depends on its project: none is offered while that is not known.
  const findingProject = isAgent && (!agent || agentProjectId === undefined || (!!agentProjectId && !agentProject));
  const ready = canShare && !findingProject;
  const openShare = () => {
    // On the hub every project IS its hub row — there is nothing to publish first.
    if (isProject && project && project.remote !== true && !isHubOnly()) {
      setPublishOpen(true);
      return;
    }
    setShareOpen(true);
  };

  // The conversation share's prep: AgenticProcess shares its ClaudeTranscript
  // (claude_session) entity; a Project also grants membership (the message
  // alone leaves the recipient with nothing to install); any other entity rides
  // as a TYPE_ID attachment. Keyed on ``shareOpen`` so each open gets a fresh
  // source (its resolve-once cache resets).
  const shareSource = useMemo(
    () =>
      isAgenticProcess
        ? agenticProcessShareSource(typeId, { label: favoriteTitle, defaultTitle: favoriteTitle })
        : typeId.type === Project.type
          ? projectShareSource(typeId, { label: favoriteTitle })
          : genericEntityShareSource(typeId, { label: favoriteTitle }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [typeId, isAgenticProcess, favoriteTitle, shareOpen],
  );

  const handleClose = () => {
    setShareOpen(false);
    onShared?.();
  };

  return (
    <div className={cn('flex items-center gap-0.5', className)}>
      {leading}
      <CloudAssetPublishButton typeId={typeId} variant={variant} />
      {showContext && <ContextMenuButton typeId={typeId} title={favoriteTitle} />}
      <ShareButton
        variant={variant}
        onClick={openShare}
        disabled={!ready}
        tooltip={ready ? (variant === 'prominent' ? 'Share to a conversation' : 'Share') : 'Loading…'}
        testId="entity-actions-share"
      />

      {!hideFavorite && (
        <FavoriteStar
          entityType={typeId.type}
          entityId={typeId.id}
          title={favoriteTitle}
          icon={favoriteIcon}
          size={variant === 'prominent' ? 16 : 14}
          className={variant === 'compact' ? `${compactEntityActionClassName} p-0` : undefined}
        />
      )}

      {trailing}

      {shareOpen &&
        !findingProject &&
        (isAgent && agent && agentProject ? (
          <ShareAgentDialog agent={agent} project={agentProject} onClose={handleClose} />
        ) : (
          <ShareToConversationDialog open={shareOpen} onClose={handleClose} source={shareSource} />
        ))}
      {project && <PublishProjectDialog project={project} open={publishOpen} onOpenChange={setPublishOpen} />}
    </div>
  );
}
