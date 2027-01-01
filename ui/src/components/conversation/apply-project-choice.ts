import { apiClient, Conversation, dataManager, GRAPH_API_PREFIX, Project, Task, TypeId } from '@sdk';
import type { IConversation } from '@sdk/entities/conversation';
import type { ITask } from '@sdk/entities/task';
import { type ProjectMapping, writeProjectMapping } from './useProjectMapping';

export interface ApplyProjectResult {
  /** True when at least one entity was actually written. */
  saved: boolean;
  /** True when the conversation already had a *different* `project_id` and it was replaced. */
  wasReplacement: boolean;
}

/**
 * Stamp a chosen Project onto a Task — its `project_id` and the `project_name` /
 * `project_root` annotations. Idempotent. The task only: its conversation is
 * filed by `stampProject`, which knows both.
 */
export async function applyProjectToTask(taskId: string, project: Project): Promise<ApplyProjectResult> {
  if (!taskId) return { saved: false, wasReplacement: false };
  const task = await dataManager
    .getByTypeId<Task>(new TypeId(Task.type, taskId))
    .catch(() => null);
  if (!task) return { saved: false, wasReplacement: false };

  const previous = {
    project_id: task.project_id,
    project_name: task.project_name,
    project_root: task.project_root,
  };
  const newId = project.id ?? null;
  let saved = false;
  if (task.project_id !== newId) { task.project_id = newId; saved = true; }
  const newName = project.name ?? '';
  if ((task.project_name ?? '') !== newName) { task.project_name = newName; saved = true; }
  const newRoot = project.fs_storage_mount_path ?? '';
  if ((task.project_root ?? '') !== newRoot) { task.project_root = newRoot; saved = true; }
  if (saved) {
    try {
      await task.save();
    } catch (error) {
      task.project_id = previous.project_id;
      task.project_name = previous.project_name;
      task.project_root = previous.project_root;
      throw error;
    }
  }

  return { saved, wasReplacement: false };
}

async function saveConversationProjectLocally(conv: Conversation): Promise<Conversation> {
  if (!conv.id) throw new Error('Conversation is missing id');
  const updatedEntityJson = await apiClient.put<unknown>(
    `${GRAPH_API_PREFIX}/${Conversation.type}/${conv.id}`,
    conv.toJSON(),
  );
  if (!updatedEntityJson) throw new Error('No data returned');
  return dataManager.updateEntityFromJson<Conversation>(updatedEntityJson);
}

/**
 * Stamp a chosen Project onto a Conversation. Used for task-less conversations
 * (project-scoped or hub-direct chats) where there's no task to anchor the
 * mapping. Sets `conversation.project_id`; `null` un-files it, so its next
 * launch asks for a project again. Idempotent. Returns
 * `wasReplacement=true` when the conversation previously pointed at a
 * different project.
 */
export async function applyProjectToConversation(
  conversationId: string,
  project: Project | null,
): Promise<ApplyProjectResult> {
  if (!conversationId) return { saved: false, wasReplacement: false };
  const conv = await dataManager
    .getByTypeId<Conversation>(new TypeId(Conversation.type, conversationId))
    .catch(() => null);
  if (!conv) return { saved: false, wasReplacement: false };
  const previous = conv.project_id ?? null;
  const next = project?.id ?? null;
  if (previous === next) return { saved: false, wasReplacement: false };
  const wasReplacement = !!previous && !!next;
  conv.project_id = next;
  try {
    // `project_id` is a receiver-local mapping. Saving it through the generic
    // remote entity path adds Hub-Reflect and fails when the current user is
    // only a conversation member; the chip is projected from this field.
    await saveConversationProjectLocally(conv);
    return { saved: true, wasReplacement };
  } catch (error) {
    conv.project_id = previous;
    throw error;
  }
}

/**
 * Persist a remote→local project mapping in the per-machine mapping table
 * so that future messages tagged with the same `remote_project_id` auto-route
 * to the picked local project without re-prompting. No-op when either id
 * is missing.
 */
export async function persistRemoteToLocalMapping(
  remoteProjectId: string | null | undefined,
  localProjectId: string | null | undefined,
): Promise<void> {
  if (!remoteProjectId || !localProjectId) return;
  try {
    await writeProjectMapping(remoteProjectId, localProjectId);
  } catch {
    // non-fatal — the user can re-pick later if it didn't stick.
  }
}

type ProjectSubject = {
  task?: Pick<ITask, 'id' | 'project_id'> | null;
  conversation?: Pick<IConversation, 'id' | 'project_id' | 'remote_project_id'> | null;
};

/**
 * The local project a conversation is already filed under, if any — the task's,
 * the conversation's, or the one this machine mapped its remote project to. The
 * same order the route loader uses. Pure: it reads, it never asks or saves.
 */
export function savedProjectId({ task, conversation }: ProjectSubject, mapping: ProjectMapping): string | null {
  const remote = conversation?.remote_project_id;
  return task?.project_id ?? conversation?.project_id ?? (remote ? mapping[remote] : undefined) ?? null;
}

/** A project by id — null when it cannot be loaded. */
export function loadProjectById(id: string): Promise<Project | null> {
  return dataManager.getByTypeId<Project>(new TypeId(Project.type, id)).catch(() => null);
}

/** The saved project, loaded — null when there is none or it has no folder on this machine. */
export async function loadSavedProject(subject: ProjectSubject, mapping: ProjectMapping): Promise<Project | null> {
  const id = savedProjectId(subject, mapping);
  const project = id ? await loadProjectById(id) : null;
  return project?.fs_storage_mount_path ? project : null;
}

/**
 * File a conversation under a project: on the conversation itself (a local save,
 * so it lands whoever owns the conversation) and on its task when it has one.
 * The two saves are independent — a task the hub will not let this user edit
 * does not stop the conversation's. Resolves to whether either is now filed
 * under the project; never throws.
 */
export async function stampProject({ task, conversation }: ProjectSubject, project: Project): Promise<boolean> {
  const filed = async (what: string, save: () => Promise<ApplyProjectResult>, already: boolean) => {
    try {
      return (await save()).saved || already;
    } catch (err) {
      console.error(`[project] could not file the ${what} under the project`, err);
      return false;
    }
  };
  const [onConversation, onTask] = await Promise.all([
    conversation?.id
      ? filed('conversation', () => applyProjectToConversation(conversation.id!, project), conversation.project_id === project.id)
      : false,
    task?.id ? filed('task', () => applyProjectToTask(task.id!, project), task.project_id === project.id) : false,
  ]);
  return onConversation || onTask;
}

/**
 * Remember a project choice for next time: file the conversation (and task)
 * under it, and map the sender's project to it for their next conversation.
 * Best-effort and independent of whatever the choice was made for — a caller
 * starts its work with the project in hand and never waits on this. Resolves to
 * whether the conversation is now under it (see `savedProjectId`): the task's
 * project wins, so a task that kept another one means it did not move.
 */
export async function rememberProject(subject: ProjectSubject, project: Project): Promise<boolean> {
  const landed = await stampProject(subject, project);
  if (landed) await persistRemoteToLocalMapping(subject.conversation?.remote_project_id, project.id);
  return landed && (subject.task?.project_id ?? project.id) === project.id;
}
