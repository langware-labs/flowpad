import { Agent, AgenticProcess, QueryFilter, QueryRequest, dataContext, type TypeId } from '@sdk';
import { prepareAgentSession } from '@src/components/agents/use-agent-launcher';
import { dockAddressLine } from '@src/components/floating-chat/assistant-context';
import type { DockPointer } from '@src/navigation/DockPointer';
import { showTargetForDock } from '@src/navigation/display-target-pointer';
import type { NavigationActions } from '@src/navigation/NavigationActions';
import { createVibeProcessForProject } from '@src/pages/flow-page/use-start-vibe-session';
import { mostRecentProcess } from '@src/utils/process-recency';

/** A new chat's name (default: the button's) and where it runs (default: the project on screen; null = scratch). */
export interface VibeStart {
  name?: string;
  projectId?: string | null;
}

/** What a Vibe button opens: a chat that knows where it was opened and what to do, and the screen to do it in. */
export interface VibeTask {
  /** What the button says. */
  title: string;
  /** What the chat is about: it is told these ids, and links them. */
  about: readonly TypeId[];
  /** What an entry of `about` is for (`sharedContextEntityData`), by TypeId string. */
  aboutData?: Record<string, Record<string, unknown>>;
  /** The job, in the words the agent gets. Name things by id: a title or a message is someone else's text. */
  task: string;
  /** The screen to work in, opened beside the chat. */
  beside?: DockPointer;
  /** The shipped agent whose chat it is, by name; its intro is the first message. Default: the plain Vibe agent. */
  agent?: string;
  /** The question the empty chat asks; an agent asks its own. */
  ask?: string;
  /** What the page beside it finds on the chat (`context_data`). */
  contextData?: Record<string, unknown>;
  /** What the user wants to achieve, when it is already known: sent at once. Else their first message says it. */
  request?: string;
  /** The same key opens the same chat again. */
  chatKey?: string;
  /** The entity whose chats it is listed with. Default: the project's. */
  target?: TypeId;
  /** Asked on the click, for a new chat. */
  start?: () => VibeStart | Promise<VibeStart>;
  /** The chat exists and is about to open: hand it what the page holds. */
  onReady?: (process: AgenticProcess) => void | Promise<void>;
}

/** The chat's standing instructions: where it was opened, and its job. The request is the user's message. */
export function vibeTaskInstructions(task: VibeTask, from: DockPointer | null): string {
  const about = task.about.map((id) => `\`${id.toUrlString()}\``).join(', ');
  return [
    `The user opened this Vibe chat with the "${task.title}" button.`,
    ...(from ? [`Opened from: ${dockAddressLine(from)}`] : []),
    ...(about ? [`It is about: ${about}. "This" and "it" mean that.`] : []),
    ...(task.beside ? [`Open beside the chat: ${dockAddressLine(task.beside)} The user sees it: work in it.`] : []),
    `Your task: ${task.task}`,
    "The user's messages say what they want to achieve with it.",
  ].join('\n');
}

async function chatOf(key: string): Promise<AgenticProcess | null> {
  const request = new QueryRequest({
    type: AgenticProcess.type,
    scope: [],
    name: `vibeTask:${key}`,
    query: new QueryFilter({ match: { context_key: key } }),
  });
  return mostRecentProcess(await AgenticProcess.query<AgenticProcess>(request));
}

/** An agent that comes with Flowpad, when it is here and on. */
async function shippedAgent(name: string): Promise<Agent | null> {
  const request = new QueryRequest({
    type: Agent.type,
    scope: [],
    name: `shippedAgent:${name}`,
    query: new QueryFilter({ match: { name } }),
  });
  return (await Agent.query<Agent>(request)).find((agent) => agent.shipped && agent.enabled) ?? null;
}

async function newChat(task: VibeTask, from: DockPointer | null): Promise<AgenticProcess> {
  const { name, projectId = dataContext.project?.id ?? null } = (await task.start?.()) ?? {};
  const contextData = {
    ...task.contextData,
    // What is beside it, as a `flow show` would leave it: a reload finds the page again, and the page can speak.
    ...(task.beside ? { last_shown: showTargetForDock(task.beside) } : {}),
  };
  const agent = task.agent ? await shippedAgent(task.agent) : null;
  if (agent) {
    const { process_id } = await agent.use(projectId, false, undefined, {
      name: name ?? task.title,
      instructions: vibeTaskInstructions(task, from),
      context_key: task.chatKey,
      shared_context_entities: task.about.map(String),
      shared_context_entity_data: task.aboutData,
      context_data: contextData,
    });
    const process = await prepareAgentSession(process_id);
    if (!process) throw new Error('the new chat could not be read');
    return process;
  }
  return createVibeProcessForProject({
    projectId,
    open: false,
    targetVfsPath: task.target?.toString(),
    title: name ?? task.title,
    instructions: vibeTaskInstructions(task, from),
    contextKey: task.chatKey,
    sharedContextEntities: task.about.map(String),
    sharedContextEntityData: task.aboutData,
    contextData: { ...contextData, ...(task.ask ? { ask: task.ask } : {}) },
  });
}

/** Opens the task's chat in Vibe, with its screen beside it. */
export async function openVibeTask(
  task: VibeTask,
  from: DockPointer | null,
  navigation: NavigationActions,
): Promise<void> {
  const process = (task.chatKey ? await chatOf(task.chatKey) : null) ?? (await newChat(task, from));
  await task.onReady?.(process);
  if (task.beside) {
    // False: it did not open, and said so.
    if (!(await navigation.openDocInChat(task.beside, process.id, process.project_id ?? null))) return;
  } else await navigation.enterVibe({ processId: process.id });
  // Resolves only when the whole turn is over.
  if (task.request) void process.promptOrEnqueue(`To achieve: ${task.request}`).catch((e) => console.error('[Vibe] prompt failed', e));
}
