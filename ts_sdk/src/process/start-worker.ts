import { dataManager } from '../APIEntity';
import type { SessionStart } from '../entities/agent';
import { ActionInfo } from '../models/ActionInfo';
import type { TypeId } from '../models/TypeId';
import { hostTerminalTheme } from '../utils/runtime';
import { AgenticProcess } from './agentic-process';
import type { WorkerType } from './agentic-types';
import { launchSurfaceField } from './launch-surface';
import type { ProcessKind } from './process-types';

/** "Start a worker on this": one click (Python `WorkerStartSpec`). The backend decides the project and the session. */
export interface WorkerStart {
  /** The first prompt. Without one, the session waits for it. */
  prompt?: string;
  worker?: WorkerType;
  /** A shipped agent the session runs as, by name. */
  agent?: string;
  session?: SessionStart;
  kind?: ProcessKind;
  /** The list the session shows in, when that is not its item's; empty for none. */
  target?: string;
  /** Run in this folder: work on a folder, not on an item (a Git review). */
  folder?: string;
  /** Start another session although the item has one. */
  fresh?: boolean;
  /** A terminal or a headless chat. Default: `AgenticProcess.defaultPtyMode`. */
  pty_mode?: boolean;
}

/** The person's answer to "which project?": one of theirs, or none, for this run only. */
export type ProjectChoice = { project_id: string } | { skip_project: true };

/** What something that runs in a project answers when it has none: ask, then send it again with the choice. */
export interface NeedsProject {
  status: 'needs_project';
  /** The project it comes from on the sender's computer, for the question's words. */
  sender_project_id?: string | null;
  sender_project_name?: string | null;
}

/** `exists` is the session the item already has, running or ended. */
export type WorkerStarted = { status: 'started' | 'exists'; process_id: string } | NeedsProject;

/** Start a worker on `item`, or answer the session it already has. `null`: on something not saved yet. */
export async function startWorker(
  item: TypeId | null,
  start: WorkerStart,
  choice?: ProjectChoice,
): Promise<WorkerStarted> {
  const action = new ActionInfo('start-worker', item?.type ?? null, item?.id ?? null, 'POST');
  const theme = hostTerminalTheme();
  action.bodyParameters = {
    pty_mode: AgenticProcess.defaultPtyMode(),
    ...start,
    ...choice,
    ...(theme ? { theme } : {}),
    ...launchSurfaceField(),
  };
  return (await dataManager.callAction<unknown, WorkerStarted>(action))!;
}

/** The session `item` comes back to, by id; `key` names one kept apart from it (`SessionStart.context_key`). */
export async function startedWorker(item: TypeId, key = ''): Promise<string | null> {
  const action = new ActionInfo('started-worker', item.type, item.id, 'GET');
  if (key) action.queryParameters = { key };
  const found = await dataManager.callAction<null, { process_id: string }>(action);
  return found?.process_id || null;
}
