import { APIEntity, dataManager, registerEntity } from '../APIEntity';
import { dataContext } from '../FlowSync/context';
import { QueryFilter, QueryRequest } from '../FlowSync/query';
import { FrontMatterFsRef } from '../fs/FrontMatterFsRef';
import { ActionInfo } from '../models/ActionInfo';
import { TypeId } from '../models/TypeId';
import { DockPointerData } from '../models/DockPointer';
import { IEntity, EntityMerge } from '../IEntity';
import type { GitOrigin } from '../models/GitOrigin';
import { normalizeEmail } from '../utils/utils';
import type { ComputeCall } from './compute-op';
import type { ConversationParticipant } from './conversation';
import { createAndSendConversation, type ConversationSendPayload } from './conversation-send';

export enum TaskKind {
  STANDARD = 'standard',
  GROUP = 'group',
  /** Raised from the Vibe workspace's "Ask for help" button — the tasks that button lists. */
  VIBE = 'vibe',
}

export interface TaskAssignOptions {
  /** Rides the invitation email, and the notification message when sent. */
  message?: string;
  /** Session transcript to send with the notification: the file plus its
   *  TypeId, so the chip and the bytes can't drift apart. */
  transcript?: { files: File[]; ref?: string };
  /** Skip the notification conversation. The assignment itself still lands —
   *  the task and its invitation email do not depend on it. Default: send. */
  notify?: boolean;
  /** Cloud-login gate for the notification send (UI passes useCloudLoginGate). */
  ensureCloudLogin?: () => Promise<{ ok: true } | { ok: false; error: string }>;
}

/** A person a task names or is shown to: their hub user id, their email, or both. */
export interface TaskPerson {
  user_id?: string | null;
  email?: string | null;
}

/** Who is asking "is this mine": a person, or a bare email. */
export type TaskViewer = TaskPerson | string | null | undefined;

/** Are these one person? The ids decide when both sides have one; else the emails do. */
export function samePerson(a: TaskViewer, b: TaskViewer): boolean {
  const [x, y] = [a, b].map((p) => (typeof p === 'string' ? { email: p } : p));
  if (!x || !y) return false;
  if (x.user_id && y.user_id) return x.user_id === y.user_id;
  const email = normalizeEmail(x.email);
  return !!email && email === normalizeEmail(y.email);
}

type Assigned = Pick<ITask, 'assignee_id' | 'assignee'>;
type Reported = Pick<ITask, 'reporter_id' | 'reporter'>;

/** The person a task is assigned to, or null when nobody is. */
export function taskAssignee(task: Assigned): TaskPerson | null {
  return task.assignee_id || task.assignee ? { user_id: task.assignee_id, email: task.assignee } : null;
}

/** The person who asked for a task, or null when nobody is recorded. */
export function taskReporter(task: Reported): TaskPerson | null {
  return task.reporter_id || task.reporter ? { user_id: task.reporter_id, email: task.reporter } : null;
}

export const isTaskAssignee = (task: Assigned, viewer: TaskViewer) => samePerson(taskAssignee(task), viewer);
export const isTaskReporter = (task: Reported, viewer: TaskViewer) => samePerson(taskReporter(task), viewer);
/** The person who asked is the person who does it. */
export const isSelfAssigned = (task: Assigned & Reported) => samePerson(taskAssignee(task), taskReporter(task));

export interface TaskAssignResult {
  /** Notification conversation id; null when not sent. */
  conversationId: string | null;
  /** True when the assignee is the caller — a local stamp, nothing delivered. */
  self: boolean;
}

/** A task's kept recap: the `task.recap` value, and the task as it was when it was read. */
export interface TaskSavedRecap {
  recap: { task: string; summary: string; actions?: unknown[] };
  at: string;
  title?: string;
  status?: string;
  assignee?: string;
  assignee_id?: string | null;
  /** The conversation's `message_count` then. */
  messages?: number | null;
}

export interface ITask extends IEntity {
  title?: string;
  /** Folder-backed asset: tasks/<name>/ holding task.md + inner spec.md. */
  asset_ref?: string;
  description?: string;
  status?: string;
  /** TaskKind: 'group' = overview task owning one member task per group member;
   *  'vibe' = raised from the Vibe workspace's "Ask for help" button. */
  kind?: string;
  /** Contacts-group name a group task was assigned to — shown as "Owner: <group_name>". */
  group_name?: string | null;
  /** Group-task parent pointer; '' = top-level. Children own only their status. */
  parent_id?: string;
  last_viewed_at?: Date;
  due_at?: Date;
  start_date?: string | null;
  ttl?: number | null;
  target_entity?: string | null;
  archived_at?: string | null;
  /** Who does it: the hub user id is the identity, the email only an address (set when known). */
  assignee_id?: string | null;
  assignee?: string;
  /** Who asked, the same way. Compare people with `isTaskAssignee` / `isTaskReporter`, never the fields. */
  reporter_id?: string | null;
  reporter?: string;
  workspace_id?: string;
  task_type?: string;
  priority?: string;
  tags?: string[];
  shared_by_id?: string | null;
  /** Local Project FK — receiver picks via the mapping dialog; sender's own project at send time. */
  project_id?: string | null;
  /** Cached `Spec.spec_type` so receivers don't need the Spec loaded to know "session" vs "plan". */
  spec_type?: string | null;
  /** The help desk (its hub project id) this task was asked of, set by the hub when the ticket opens. Unpicked, it
   *  has no assignee: the desk holds it. A desk task is a task with this set; there is no desk kind. */
  desk_id?: string | null;
  /** Local AgenticProcess for this conversation (the user's clean Claude Code session). */
  my_process_id?: string | null;
  /** Forked AgenticProcess that runs *approved* incoming prompts. Initiator-only. */
  shared_process_id?: string | null;

  // Promoted from former `metadata` blob — first-class fields.
  active_form?: string | null;
  analysis_json_path?: string | null;
  analysis_path?: string | null;
  artifacts?: any[] | null;
  classification_category?: string | null;
  classification_command?: string | null;
  classification_path?: string | null;
  classification_title?: string | null;
  command?: string | null;
  completed_at?: Date | string | null;
  error_fingerprint?: string | null;
  folder_name?: string | null;
  output_dir?: string | null;
  process_id?: string | null;
  project_name?: string | null;
  project_root?: string | null;
  origin?: GitOrigin | null;
  recipient_email?: string | null;
  result_uname?: string | null;
  sender_email?: string | null;
  sender_name?: string | null;
  session_id?: string | null;
  skill_name?: string | null;
  skill_path?: string | null;
  skill_scope?: string | null;
  task_type_label?: string | null;
  team_space_id?: string | null;
  worker_session_id?: string | null;
  // A delegated task (the task ledger): who asked, who does it, what came of it, where it lives.
  creator?: string | null;
  owner?: string | null;
  budget_usd?: number | null;
  budget_turns?: number | null;
  cost_usd?: number | null;
  result?: string | null;
  /** `repo` — a folder asset in the project (git); `instance` — this machine only, until kept. */
  placement?: string | null;
  /** This machine's last recap (flow_sdk/tasks/recap.py): the backend writes it, a save never does. */
  recap?: TaskSavedRecap | null;
  /** The run recapping it now, or the last one that failed. */
  recap_call?: string | null;
}

// `implements ITask` only checks the class; it contributes no members, so every
// field declared solely on ITask read as "does not exist". deepAssign populates
// them from the wire — this merge makes them part of the class type.
// eslint-disable-next-line @typescript-eslint/no-empty-object-type
export interface Task extends EntityMerge<ITask> {}

@registerEntity
export class Task extends APIEntity<Task> implements ITask {
  title: string;
  asset_ref?: string;
  description?: string;
  status?: string;
  kind?: string;
  group_name?: string | null;
  parent_id?: string;
  last_viewed_at?: Date;
  due_at?: Date;
  start_date?: string | null;
  ttl?: number | null;
  target_entity?: string | null;
  archived_at?: string | null;
  /** Who does it: the hub user id is the identity, the email only an address (set when known). */
  assignee_id?: string | null;
  assignee?: string;
  /** Who asked, the same way. Compare people with `isTaskAssignee` / `isTaskReporter`, never the fields. */
  reporter_id?: string | null;
  reporter?: string;
  workspace_id?: string;
  task_type?: string;
  priority?: string;
  tags?: string[];
  shared_by_id?: string | null;
  project_id?: string | null;
  spec_type?: string | null;
  my_process_id?: string | null;
  shared_process_id?: string | null;

  active_form?: string | null;
  analysis_json_path?: string | null;
  analysis_path?: string | null;
  artifacts?: any[] | null;
  classification_category?: string | null;
  classification_command?: string | null;
  classification_path?: string | null;
  classification_title?: string | null;
  command?: string | null;
  completed_at?: Date | string | null;
  error_fingerprint?: string | null;
  folder_name?: string | null;
  output_dir?: string | null;
  process_id?: string | null;
  project_name?: string | null;
  project_root?: string | null;
  origin?: GitOrigin | null;
  recipient_email?: string | null;
  result_uname?: string | null;
  sender_email?: string | null;
  sender_name?: string | null;
  session_id?: string | null;
  skill_name?: string | null;
  skill_path?: string | null;
  skill_scope?: string | null;
  task_type_label?: string | null;
  team_space_id?: string | null;
  worker_session_id?: string | null;
  // A delegated task (the task ledger): who asked, who does it, what came of it, where it lives.
  creator?: string | null;
  owner?: string | null;
  budget_usd?: number | null;
  budget_turns?: number | null;
  cost_usd?: number | null;
  result?: string | null;
  /** `repo` — a folder asset in the project (git); `instance` — this machine only, until kept. */
  placement?: string | null;
  /** This machine's last recap (flow_sdk/tasks/recap.py): the backend writes it, a save never does. */
  recap?: TaskSavedRecap | null;
  /** The run recapping it now, or the last one that failed. */
  recap_call?: string | null;

  static type: string = 'task';

  constructor(entity: Partial<ITask> = {}) {
    super(entity);
    this.title = entity.title ||= '';
    this.asset_ref = entity.asset_ref;
    this.description = entity.description;
    this.status = entity.status;
    this.kind = entity.kind;
    this.group_name = entity.group_name;
    this.parent_id = entity.parent_id;
    this.last_viewed_at = entity.last_viewed_at;
    this.due_at = entity.due_at;
    this.start_date = entity.start_date;
    this.ttl = entity.ttl;
    this.target_entity = entity.target_entity;
    this.archived_at = entity.archived_at;
    this.assignee_id = entity.assignee_id;
    this.assignee = entity.assignee;
    this.reporter_id = entity.reporter_id;
    this.reporter = entity.reporter;
    this.workspace_id = entity.workspace_id;
    this.task_type = entity.task_type;
    this.priority = entity.priority;
    this.tags = entity.tags ||= [];
    this.shared_by_id = entity.shared_by_id;
    this.project_id = entity.project_id;
    this.spec_type = entity.spec_type;
    this.my_process_id = entity.my_process_id;
    this.shared_process_id = entity.shared_process_id;

    this.active_form = entity.active_form;
    this.analysis_json_path = entity.analysis_json_path;
    this.analysis_path = entity.analysis_path;
    this.artifacts = entity.artifacts;
    this.classification_category = entity.classification_category;
    this.classification_command = entity.classification_command;
    this.classification_path = entity.classification_path;
    this.classification_title = entity.classification_title;
    this.command = entity.command;
    this.completed_at = entity.completed_at;
    this.error_fingerprint = entity.error_fingerprint;
    this.folder_name = entity.folder_name;
    this.output_dir = entity.output_dir;
    this.process_id = entity.process_id;
    this.project_name = entity.project_name;
    this.project_root = entity.project_root;
    this.origin = entity.origin;
    this.recipient_email = entity.recipient_email;
    this.result_uname = entity.result_uname;
    this.sender_email = entity.sender_email;
    this.sender_name = entity.sender_name;
    this.session_id = entity.session_id;
    this.skill_name = entity.skill_name;
    this.skill_path = entity.skill_path;
    this.skill_scope = entity.skill_scope;
    this.task_type_label = entity.task_type_label;
    this.team_space_id = entity.team_space_id;
    this.worker_session_id = entity.worker_session_id;
    this.creator = entity.creator;
    this.owner = entity.owner;
    this.budget_usd = entity.budget_usd;
    this.budget_turns = entity.budget_turns;
    this.cost_usd = entity.cost_usd;
    this.result = entity.result;
    this.placement = entity.placement;
    this.recap = entity.recap;
    this.recap_call = entity.recap_call;
  }

  /** Default open target: the generic task asset editor (URL-first). */
  override get dockPointer(): DockPointerData {
    return this.assetEditorPointer() ?? this.defaultDockPointer;
  }

  override get editorDockPointer(): DockPointerData {
    return this.assetEditorPointer() ?? super.editorDockPointer;
  }


  /** FrontMatterFsRef for task.md (frontmatter fields + description body). */
  get doc(): FrontMatterFsRef | null {
    const typeId = dataContext.computeNodeTypeId;
    if (!typeId || !this.asset_ref) return null;
    return new FrontMatterFsRef(this.asset_ref.replace(/\/$/, '') + '/task.md', typeId);
  }

  /** FrontMatterFsRef for the inner spec.md (the plan/issue — a plain file). */
  get specDoc(): FrontMatterFsRef | null {
    const typeId = dataContext.computeNodeTypeId;
    if (!typeId || !this.asset_ref) return null;
    return new FrontMatterFsRef(this.asset_ref.replace(/\/$/, '') + '/spec.md', typeId);
  }

  // NOTE: Task's former FE-side projection of project_id / assignee /
  // my_process_id / shared_process_id into the chip context lived here as
  // ``_directFieldsAsTypeIds``. Implicit projection moved server-side
  // (Python ``Entity.get_implicit_private_context_entities``): the backend
  // computes the merged ``private_context_entities`` list and ships it
  // over the wire. The FE never combines implicit + explicit any more.
  // Currently only ``project_id`` is implicit; assignee / my_process_id /
  // shared_process_id were dropped per "base returns project_id only for
  // now" — reintroduce in Python's ``get_implicit_private_context_entities``
  // override on Task if there's a confirmed UX need.

  get descriptionPlainText(): string {
    if (!this.description || this.description === '') {
      return '';
    }
    // A plain or markdown body (task.md, "Task it", the help dialog) IS the text; only the legacy
    // Lexical JSON needs unwrapping — parsing every body logged an error per plain one.
    if (!this.description.trimStart().startsWith('{')) return this.description;
    try {
      const root = JSON.parse(this.description).root;
      const lines: string[] = (root.children || []).map((paragraph: any) =>
        (paragraph.children || []).map((node: any) => node.text || '').join('')
      );
      return lines.join('\n');
    } catch (e) {
      console.error('Error parsing task description', e, this.description);
      return this.description;
    }
  }

  /** The description is stored as written — plain or markdown, the task.md body. Reading still
   *  unwraps a legacy Lexical JSON body; writing never produces one. */
  set descriptionPlainText(text: string) {
    this.description = text;
  }

  /** Recap this task on this machine, in the background; the recap lands on `recap`. Joins a run at work. */
  startRecap(): Promise<ComputeCall> {
    const info = new ActionInfo('start-recap', Task.type, this.id, 'POST');
    info.bodyParameters = {};
    return dataManager.callAction<unknown, ComputeCall>(info);
  }

  /** The run `recap_call` names, as it stands now. */
  readRecapCall(): Promise<ComputeCall | null> {
    return dataManager.callAction<unknown, ComputeCall | null>(new ActionInfo('recap-call', Task.type, this.id, 'GET'));
  }

  /**
   * Give this task to someone — the whole assignment in one call.
   *
   * Assignment is a SHARE: the backend `assign-task` action puts THIS task on the
   * hub and grants the assignee `editor` on it, so it simply appears on their
   * machine (the hub grants an internal invite's roles at invite time — no accept
   * step). There is no second "member task": that shape belongs to the
   * contacts-group fan-out, where every member needs their own status. Their
   * status changes reflect back automatically, scoped to the fields an assignee
   * owns (`TypeInfo.assignee_owned_fields`), so they can move the work along
   * without rewriting the ask.
   *
   * Then, unless `notify: false`, a notification conversation goes out carrying
   * the task chip and any `files` (pass `transcript` to include the session), and
   * the task is linked to it — the conversation it lives in.
   *
   * `person` may be a bare email or a picker participant (member / contact /
   * free-form email) — known by their hub user id, their email, or both. Assigning to yourself only
   * stamps the assignee locally.
   */
  async assign(
    person: ConversationParticipant | string,
    opts: TaskAssignOptions = {},
  ): Promise<TaskAssignResult> {
    const participant: ConversationParticipant =
      typeof person === 'string' ? { email: person } : person;
    const email = normalizeEmail(participant.email);
    const userId = participant.user_id || null;
    if (!email && !userId) throw new Error('Task.assign: a recipient is required');

    const info = new ActionInfo('assign-task', Task.type, this.id, 'POST');
    info.bodyParameters = {
      ...(userId ? { user_id: userId } : {}),
      ...(email ? { email } : {}),
      ...(participant.name ? { name: participant.name } : {}),
      ...(opts.message?.trim() ? { message: opts.message.trim() } : {}),
    };
    const { self } = await dataManager.callAction<
      Record<string, unknown>,
      { self: boolean; assignee_id: string | null; assignee: string | null }
    >(info);

    this.assignee_id = userId;
    this.assignee = email ?? undefined;
    if (self || opts.notify === false) return { conversationId: null, self };

    // One ask, one task chip (plus the transcript when the caller attached one).
    const sent = await createAndSendConversation(
      {
        project_id: null, // cross-user bundle conversation
        members: [participant],
        title: this.title || 'Task',
      },
      this.carriedBy(
        {
          text: (opts.message ?? '').trim(),
          ...(opts.transcript?.files.length ? { files: opts.transcript.files } : {}),
        },
        opts.transcript?.ref ? [opts.transcript.ref] : [],
      ),
      opts.ensureCloudLogin ? { ensureCloudLogin: opts.ensureCloudLogin } : undefined,
    );
    // The task lives in that conversation from now on: whoever opens the task (the Vibe
    // "Ask for help" button, a board row) opens the conversation it was asked in. A local action,
    // not a save: the task is on the hub now, and a field save round-trips through it, dropping
    // what the hub does not model — this link is this machine's own (a PRIVATE field).
    if (sent.conversation_id) await this.linkConversation(sent.conversation_id);
    return { conversationId: sent.conversation_id, self };
  }

  /**
   * `payload` carrying this task: its chip (plus `extra` refs) in the message's references AND its
   * shared context — the chip is how the receiver's side finds the task in the conversation.
   */
  carriedBy(payload: ConversationSendPayload, extra: string[] = []): ConversationSendPayload {
    const chips = [this.typeId.toString(), ...extra];
    return {
      ...payload,
      assetReferences: [...(payload.assetReferences ?? []), ...chips],
      sharedContextEntities: [...(payload.sharedContextEntities ?? []), ...chips],
    };
  }

  /**
   * The one conversation this task lives in: the `conversation-<id>` entry of its shared context, which
   * travels with the task and which the backend keeps as a context edge (docs/collab/task-model.md).
   */
  get conversationId(): string | null {
    return this.firstContextOfType('conversation', 'shared')?.id ?? null;
  }

  /** The message the task was made from ("Task it"), linked the same way. */
  get messageId(): string | null {
    return this.firstContextOfType('flow_message', 'shared')?.id ?? null;
  }

  /** The tasks of a conversation: the ones with a context edge to it. Answered by the server only. */
  static ofConversation(conversationId: string): QueryRequest {
    return new QueryRequest({
      type: Task.type,
      name: `tasksOfConversation:${conversationId}`,
      query: new QueryFilter({
        match: QueryFilter.edge('context', 'shared', 'out', new TypeId('conversation', conversationId)),
      }),
    });
  }

  /** Make `conversationId` the conversation this task lives in, on both sides. */
  async linkConversation(conversationId: string): Promise<void> {
    const link = new ActionInfo('link-conversation', Task.type, this.id, 'POST');
    link.bodyParameters = { conversation_id: conversationId };
    await dataManager.callAction(link);
  }

  /**
   * "Task it": the task a conversation message asks for — the one-click follow-up on a message,
   * received or sent. Assigned to `me`; the message text is the description, its first line the
   * title. Its shared context names the message and its conversation, which is how the bubble and the
   * conversation find it.
   */
  static async fromMessage(
    message: TaskableMessage,
    opts: { me?: string | null; meId?: string | null; project?: { typeId?: TypeId } | null } = {},
  ): Promise<Task> {
    const text = (message.text ?? '').trim();
    const base = taskTitleFromText(text) || (message.sender_name ? `Message from ${message.sender_name}` : 'Message');
    const scope = opts.project?.typeId ? [opts.project.typeId] : [];
    return Task.createWithFreeTitle(
      {
        title: base,
        description: text || undefined,
        assignee_id: opts.meId || undefined,
        assignee: opts.me || undefined,
        reporter_id: opts.meId || undefined,
        reporter: opts.me || undefined,
        sender_name: message.sender_name ?? null,
        shared_context_entities: [
          ...(message.conversation_id ? [new TypeId('conversation', message.conversation_id).toString()] : []),
          ...(message.id ? [new TypeId('flow_message', message.id).toString()] : []),
        ],
      },
      scope,
    );
  }

  /**
   * Create a task under `fields.title`, or the next free one ("… (2)") when that name is taken.
   * A task is a folder named by its title, unique in its scope, so a title the caller derived
   * (a message's first line, a help request typed again) can collide with one already there.
   */
  static async createWithFreeTitle(
    fields: ConstructorParameters<typeof Task>[0] & { title: string },
    scope: TypeId[] = [],
  ): Promise<Task> {
    for (let n = 1; ; n++) {
      const task = new Task({ ...fields, title: n === 1 ? fields.title : `${fields.title} (${n})` });
      try {
        return await task.save(scope);
      } catch (err) {
        if (n >= TASK_TITLE_TRIES || !isNameTaken(err)) throw err;
      }
    }
  }

  /**
   * Create a task with the given title. The `project` argument is accepted for
   * Create a file-backed task in the selected scope and optional exact destination.
   */
  static async createInProject(
    project: { typeId?: TypeId } | null,
    name: string,
    destination?: import('../fs/FSRef').FSRefJson,
  ): Promise<Task> {
    const task = new Task({ title: name.trim() });
    return task.save(project?.typeId ? [project.typeId] : [], destination);
  }
}

/** What "Task it" reads off a conversation message — a FlowMessage, or the one a send just made. */
export type TaskableMessage = {
  id?: string | null;
  text?: string | null;
  conversation_id?: string | null;
  sender_name?: string | null;
};

/** How many numbered titles "Task it" tries before giving up on a name. */
const TASK_TITLE_TRIES = 20;

/** The create was refused because a task with that name already exists in the scope (409). */
function isNameTaken(err: unknown): boolean {
  const response = (err as { response?: { status?: number } } | null)?.response;
  return response?.status === 409;
}

/** The longest title "Task it" derives from a message. */
const TASK_TITLE_MAX = 80;

/** A task title from a message: its first non-empty line, cut at a word to {@link TASK_TITLE_MAX}. */
export function taskTitleFromText(text: string): string {
  const first = (text.split('\n').find((l) => l.trim()) ?? '').trim();
  // A title is plain text: markdown's heading marks and emphasis/code markers are dropped, not shown.
  const line = first.replace(/^#+\s*/, '').replace(/\*\*|__|`/g, '').trim().replace(/\s+/g, ' ');
  if (line.length <= TASK_TITLE_MAX) return line;
  const cut = line.slice(0, TASK_TITLE_MAX - 1);
  const space = cut.lastIndexOf(' ');
  return `${(space > TASK_TITLE_MAX / 2 ? cut.slice(0, space) : cut).trimEnd()}…`;
}
