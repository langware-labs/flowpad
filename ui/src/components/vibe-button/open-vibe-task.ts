import { AgenticProcess, ProcessKind, startedWorker, type TypeId } from '@sdk';
import { prepareAgentSession } from '@src/components/agents/use-agent-launcher';
import { dockAddressLine } from '@src/components/floating-chat/assistant-context';
import type { DockPointer } from '@src/navigation/DockPointer';
import { showTargetForDock } from '@src/navigation/display-target-pointer';
import type { NavigationActions } from '@src/navigation/NavigationActions';
import { startContextWorker } from '@src/components/workers/context-worker';
import { appendUploadedFileRefs } from '@src/utils/upload-to-input-dir';

/** What a Vibe button opens: a chat that knows where it was opened and what to do, and the screen to do it in. */
export interface VibeTask {
  /** What the button says. */
  title: string;
  /** What the chat is about: it is told these ids, and links them. The first says which project it runs in, and is
   *  what it is found by; with none, the person is asked. */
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
  /** What a new chat is told first, and the files it reads, written on the click: the button is the whole request. */
  firstMessage?: () => Promise<{ message: string; files: File[] }>;
  /** The same key opens the same chat again. */
  chatKey?: string;
  /** The entity whose chats it is listed with. Default: the project's. */
  target?: TypeId;
  /** A new chat's name, asked on the click. Default: the button's title. */
  name?: () => string | undefined | Promise<string | undefined>;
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

/** Opens the task's chat in Vibe, with its screen beside it. */
export async function openVibeTask(
  task: VibeTask,
  from: DockPointer | null,
  navigation: NavigationActions,
): Promise<void> {
  const { about, beside } = task;
  // Costly to write, and only a new chat is told it.
  const has = task.firstMessage && task.chatKey && about[0] ? await startedWorker(about[0], task.chatKey) : null;
  const first = has ? undefined : await task.firstMessage?.();
  const done = await startContextWorker(about[0] ?? null, {
    kind: ProcessKind.Chat,
    pty_mode: false,
    agent: task.agent,
    target: task.target?.toString(),
    session: {
      name: (await task.name?.()) ?? task.title,
      instructions: vibeTaskInstructions(task, from),
      context_key: task.chatKey,
      shared_context_entities: about.map(String),
      shared_context_entity_data: task.aboutData,
      context_data: {
        ...task.contextData,
        ...(task.ask ? { ask: task.ask } : {}),
        // What is beside it, as a `flow show` would leave it: a reload finds the page again, and the page can speak.
        ...(beside ? { last_shown: showTargetForDock(beside) } : {}),
      },
    },
  });
  if (!done) return;
  const process =
    done.status === 'started'
      ? await prepareAgentSession(done.process_id)
      : await AgenticProcess.getById<AgenticProcess>(done.process_id);
  if (!process) throw new Error('the chat could not be read');
  await task.onReady?.(process);
  if (beside) {
    // False: it did not open, and said so.
    if (!(await navigation.openDocInChat(beside, process.id, process.project_id ?? null))) return;
  } else await navigation.enterVibe({ processId: process.id });
  const said =
    first && done.status === 'started'
      ? await appendUploadedFileRefs(process.id, first.message, first.files)
      : task.request && `To achieve: ${task.request}`;
  // Resolves only when the whole turn is over.
  if (said) void process.promptOrEnqueue(said).catch((e) => console.error('[Vibe] prompt failed', e));
}
