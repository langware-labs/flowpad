/**
 * Conversation dock loader for
 * /dock/conversation/<conversationId>[/message/<messageId>].
 *
 * The optional `/message/<id>` deep-link segment is view-level state — the
 * route component derives the selected bubble from `currentDock` and scrolls
 * it into view; the loader only resolves the conversation (head segment).
 *
 * Pure primitive `loadConversation(id)`:
 *   - Cache-first fetch of the Conversation entity.
 *   - If the conversation has a parent task, fetch it too (and the Project
 *     it's mapped to via task.project_id) so the page renders warm
 *     instead of flashing through "Loading task context…".
 *   - Writes `dataContext`:
 *       - CurrentProjectTypeId  — untouched with `keepProject`; else from task.project_id,
 *                                 or conv.project_id when there's no task; else the project
 *                                 its open tab is filed under; none when there is no such
 *                                 project
 *       - CurrentActiveEntityTypeId — to the conversation itself
 *       - workdir              — from task.project_root when known (with `keepProject`,
 *                                 only for a task of the current project)
 *
 * Wrapper `loadConversationRoute(pointer)` is the URL-aware shell. Mirrors
 * the load-shell / load-project two-layer split: the primitive doesn't know
 * about URLs and only throws typed errors; the wrapper translates failures
 * into declarative dock-load resolutions.
 */

import { t } from '@lingui/core/macro';
import {
  type Conversation,
  ContextEntitiesEnum,
  dataContext,
  dataManager,
  Project,
  tabForDockKey,
  tabManager,
  type Task,
  TypeId,
} from '@sdk';
import { Conversation as ConversationEntity } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { DockLoadError } from './dock-load-error';

export type ConversationLoadErrorKind = 'not_found' | 'unauthorized' | 'network_error';

export class ConversationLoadError extends Error {
  readonly severity = 'hard'; // conversation not found is always terminal

  constructor(
    readonly kind: ConversationLoadErrorKind,
    readonly conversationId: string,
  ) {
    super(`conversation-load:${kind}`);
  }
}

/**
 * Pure primitive — fetch the Conversation, parent Task, and Project; write
 * dataContext. Throws `ConversationLoadError` on a hard failure. Best-effort
 * for parent fetches: a missing task or project doesn't fail the conversation
 * load (the page can still render the conversation without those).
 *
 * `keepProject`: the URL names a project — the user's decision, final. The
 * conversation opens as its guest and never switches it (same rule as `loadAssetRoute`).
 */
export async function loadConversation(
  conversationId: string,
  { keepProject = false }: { keepProject?: boolean } = {},
): Promise<Conversation> {
  let conv: Conversation | null = null;

  try {
    conv = await dataManager.getByTypeId<Conversation>(new TypeId(ConversationEntity.type, conversationId));
  } catch (error) {
    const typedError = error as { response?: { status?: number }; status?: number } | null;
    const status = typedError?.response?.status ?? typedError?.status;

    // Distinguish error types
    if (status === 404 || status === 403) {
      throw new ConversationLoadError('not_found', conversationId);
    }
    // Network or other errors
    throw new ConversationLoadError('network_error', conversationId);
  }

  if (!conv) {
    throw new ConversationLoadError('not_found', conversationId);
  }

  // Parent task — best-effort. Project-scoped conversations don't have one.
  let task: Task | null = null;
  const taskTypeId = conv.firstContextOfType('task');
  if (taskTypeId) {
    task = await dataManager.getByTypeId<Task>(taskTypeId).catch(() => null);
  }

  // Task wins when present (it owns project_root for cwd). Otherwise fall
  // through to the conversation's own project_id — task-less conversations
  // (project-scoped chats, hub-direct convs) carry their mapping there. Without
  // this fallback, refreshing a task-less conversation drops ctx.project to
  // null and the StatusBar renders the red "Select Project" pill even though
  // the conversation already knows which local Project it belongs to.
  //
  // Neither has one: the window follows the conversation's TAB (a pure store read —
  // the row is minted before this loader runs). A tab filed under a project (a
  // conversation an agent created from inside it) keeps the window there; any other
  // unmapped conversation's tab is project-less, and so is the window. The strip
  // shows only the window's project, so the two must agree or the open conversation
  // has no tab on screen.
  const tab = tabForDockKey(tabManager.getSnapshot(), DockPointer.forConversation(conversationId).tabHash);
  const projectId = task?.project_id ?? conv.project_id ?? tab?.project_id ?? undefined;
  const projectRoot = task?.project_root ?? undefined;

  // Active entity = the conversation. Same pattern as the session view's
  // setActiveEntity for AgenticProcess.
  await dataContext.setActiveEntityTypeId(new TypeId(ConversationEntity.type, conversationId));

  // The URL's project is already entered; only a task of that project sets the workdir.
  // None entered (it no longer exists): the conversation's own project applies, below.
  const entered = keepProject ? dataContext.project : null;
  if (entered) {
    if (projectRoot && task?.project_id === entered.id) dataContext.setWorkdir(projectRoot);
    return conv;
  }

  if (projectId) {
    await dataContext.setContextEntityTypeId(
      ContextEntitiesEnum.CurrentProjectTypeId,
      new TypeId(Project.type, projectId),
    );
    // Prefetch the Project entity into the cache so the footer label / any
    // useEntity(Project, …) read in the page is warm on first paint.
    await dataManager.getByTypeId<Project>(new TypeId(Project.type, projectId)).catch(() => null);
  } else {
    await dataContext.setContextEntityTypeId(ContextEntitiesEnum.CurrentProjectTypeId, null);
  }

  if (projectRoot) {
    dataContext.setWorkdir(projectRoot);
  }

  return conv;
}

/**
 * Route-level loader for /dock/conversation/<id>. Owns route error policy.
 * Delegates the actual work to `loadConversation`.
 */
export async function loadConversationRoute(
  pointer: string | undefined,
  options: { keepProject?: boolean } = {},
): Promise<void> {
  if (!pointer) {
    // No conversation id — page renders its empty state ("No conversation
    // specified."). Nothing to load.
    return;
  }

  // Trailing segments (e.g. `/message/<id>`) are view-level deep-link state;
  // the loader only needs the head id. Same parser as `ConversationRoute.tsx`
  // so the pointer grammar lives in exactly one place.
  const { conversationId } = DockPointer.parseConversationPointer(pointer);
  if (!conversationId) return;

  try {
    await loadConversation(conversationId, options);
  } catch (e) {
    if (e instanceof ConversationLoadError) {
      if (e.kind === 'not_found') {
        throw new DockLoadError(
          'conversation_not_found',
          'hard',
          {
            action: 'render_error',
            title: t`Conversation not found`,
            message: t`This conversation no longer exists or is unavailable.`,
            link: { label: t`Go to stream inbox`, pointer: DockPointer.forStreamInbox() },
          },
          'conversation',
          e,
        );
      }
      if (e.kind === 'network_error') {
        throw new DockLoadError(
          'conversation_network_error',
          'soft',
          {
            action: 'render_error',
            title: t`Conversation unavailable`,
            message: t`Could not load this conversation. Try again in a moment.`,
            retryable: true,
          },
          'conversation',
          e,
        );
      }
    }
    throw e;
  }
}
