/**
 * A conversation has ONE worker session (its header worker). A header launch sends
 * the prompt to it; a new one starts only when there is none, the existing one
 * failed, or a different worker type is asked for. A launch from a message always
 * starts that message's own session, stamped with the message and not the
 * conversation's session.
 *
 * Starting one is four separate steps — resolve the project, start, open the tab,
 * remember — and the last cannot stop the others.
 */
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AgenticProcess, FlowMessage, ProcessKind, TypeId } from '@sdk';
import type { ConversationProject } from '@src/components/conversation/useConversationProject';
import { useConversationSession } from '@src/components/conversation/useConversationSession';
import { sessionMessageIds } from '@src/hooks/conversation/useMessageAutomationSessions';

const openShellProcess = vi.fn();
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openShellProcess } }),
}));
const SAVED_PROJECT = { id: 'proj-1', fs_storage_mount_path: '/work/project' };
vi.mock('@src/components/conversation/apply-project-choice', () => ({
  loadSavedProject: async () => SAVED_PROJECT,
}));
vi.mock('@src/components/conversation/useProjectMapping', () => ({
  loadProjectMapping: async () => ({}),
}));
vi.mock('@src/notifications', () => ({ notify: { error: vi.fn(), success: vi.fn() } }));

const PROC_ID = '550e8400-e29b-41d4-a716-446655440001';
const MSG_ID = '550e8400-e29b-41d4-a716-446655440002';

function existingProcess(over: Record<string, unknown> = {}) {
  return {
    id: PROC_ID,
    process_type: ProcessKind.Conversation,
    worker_type: 'claude_code',
    status: 'ready',
    created_date: '2026-10-30T10:00:00Z',
    shareContextEntities: vi.fn(async () => []),
    promptOrEnqueue: vi.fn(async () => undefined),
    ...over,
  };
}

function conversation(linked: boolean, role?: 'session') {
  return {
    id: '550e8400-e29b-41d4-a716-446655440003',
    project_id: 'proj-1',
    title: 'Chat',
    contextOfType: () => (linked ? [new TypeId(AgenticProcess.type, PROC_ID)] : []),
    getContextEntryData: () => (role ? { role } : undefined),
    shareContextEntities: vi.fn(async () => []),
  } as never;
}

function render(conv: unknown, project?: ConversationProject) {
  return renderHook(() =>
    useConversationSession({ conversation: conv as never, project, buildPrompt: () => 'status prompt' }),
  );
}

const NEW_ID = '550e8400-e29b-41d4-a716-446655440009';
const started = (id = NEW_ID) => ({ id, openTerminalDock: vi.fn() });

describe('a conversation launch reuses its session', () => {
  let launchSpy: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    vi.clearAllMocks();
    launchSpy = vi.spyOn(AgenticProcess, 'launch').mockResolvedValue(started() as never);
  });

  it('a message launch starts the message\'s own session — never the conversation\'s', async () => {
    const proc = existingProcess();
    vi.spyOn(AgenticProcess, 'getByIdFromCache').mockReturnValue(proc as never);
    const conv = conversation(true) as unknown as { shareContextEntities: ReturnType<typeof vi.fn> };
    const { result } = render(conv);
    await waitFor(() => expect(result.current.conversationProcess).not.toBeNull());

    await act(async () => result.current.launch('claude_code', () => 'about this message', MSG_ID));

    expect(proc.promptOrEnqueue).not.toHaveBeenCalled();
    await waitFor(() => expect(launchSpy).toHaveBeenCalledTimes(1));
    expect(launchSpy.mock.calls[0][0]).toMatchObject({
      launchPrompt: 'about this message',
      sharedContextEntities: ['conversation-550e8400-e29b-41d4-a716-446655440003', `flow_message-${MSG_ID}`],
      target: 'conversation-550e8400-e29b-41d4-a716-446655440003',
    });
    expect(conv.shareContextEntities).not.toHaveBeenCalled();
  });

  it('starts a new worker when the conversation has none', async () => {
    const { result } = render(conversation(false));
    await act(async () => result.current.launch('claude_code'));
    await waitFor(() => expect(launchSpy).toHaveBeenCalledTimes(1));
  });

  it('starts a new worker when the existing one failed', async () => {
    vi.spyOn(AgenticProcess, 'getByIdFromCache').mockReturnValue(existingProcess({ status: 'error.crashed' }) as never);
    const { result } = render(conversation(true));
    await waitFor(() => expect(result.current.conversationProcess).not.toBeNull());
    await act(async () => result.current.launch('claude_code'));
    await waitFor(() => expect(launchSpy).toHaveBeenCalledTimes(1));
  });

  it('starts a new worker when a different worker type is asked for', async () => {
    vi.spyOn(AgenticProcess, 'getByIdFromCache').mockReturnValue(existingProcess() as never);
    const { result } = render(conversation(true));
    await waitFor(() => expect(result.current.conversationProcess).not.toBeNull());
    await act(async () => result.current.launch('codex'));
    await waitFor(() => expect(launchSpy).toHaveBeenCalledTimes(1));
  });
});

describe('a session that wrote into the conversation is its session', () => {
  beforeEach(() => vi.clearAllMocks());

  it('a chat session marked by the link is reused — not spawned again', async () => {
    const spy = vi.spyOn(AgenticProcess, 'launch');
    const proc = existingProcess({ process_type: ProcessKind.Chat });
    vi.spyOn(AgenticProcess, 'getByIdFromCache').mockReturnValue(proc as never);
    const { result } = render(conversation(true, 'session'));
    await waitFor(() => expect(result.current.conversationProcess?.id).toBe(PROC_ID));
    await act(async () => result.current.launch('claude_code'));
    expect(spy).not.toHaveBeenCalled();
    expect(proc.promptOrEnqueue).toHaveBeenCalledWith('status prompt');
  });

  it('a chat session linked without the mark (a shared transcript) is not the conversation\'s session', async () => {
    vi.spyOn(AgenticProcess, 'getByIdFromCache').mockReturnValue(existingProcess({ process_type: ProcessKind.Chat }) as never);
    const { result } = render(conversation(true));
    await waitFor(() => expect(AgenticProcess.getByIdFromCache).toHaveBeenCalled());
    expect(result.current.conversationProcess).toBeNull();
  });

  it('a UI launch marks the new session on the conversation', async () => {
    vi.spyOn(AgenticProcess, 'launch').mockResolvedValue(started(PROC_ID) as never);
    const conv = conversation(false) as unknown as { shareContextEntities: ReturnType<typeof vi.fn> };
    const { result } = render(conv);
    await act(async () => result.current.launch('claude_code'));
    await waitFor(() =>
      expect(conv.shareContextEntities).toHaveBeenCalledWith(new TypeId(AgenticProcess.type, PROC_ID), {
        data: { role: 'session' },
      }),
    );
  });
});

describe('a session shows on the messages it was started from', () => {
  it('reads every message stamp, not just the first', () => {
    const a = new TypeId(FlowMessage.type, MSG_ID);
    const b = new TypeId(FlowMessage.type, '550e8400-e29b-41d4-a716-446655440004');
    const conv = new TypeId('conversation', '550e8400-e29b-41d4-a716-446655440003');
    const proc = { sharedContextEntities: [conv, a, b], getContextEntryData: () => undefined } as unknown as AgenticProcess;
    expect(sessionMessageIds(proc)).toEqual([String(a.id), String(b.id)]);
  });

  it('a message the session sent is no chip', () => {
    const sent = new TypeId(FlowMessage.type, MSG_ID);
    const proc = {
      sharedContextEntities: [sent],
      getContextEntryData: () => ({ role: 'sent' }),
    } as unknown as AgenticProcess;
    expect(sessionMessageIds(proc)).toEqual([]);
  });
});

describe('every launch keys the session to the conversation', () => {
  it('a header launch keys the session to the conversation', async () => {
    vi.clearAllMocks();
    const spy = vi.spyOn(AgenticProcess, 'launch').mockResolvedValue(started() as never);
    const { result } = render(conversation(false));
    await act(async () => result.current.launch('claude_code'));
    await waitFor(() => expect(spy).toHaveBeenCalled());
    expect(spy.mock.calls[0][0]).toMatchObject({ target: 'conversation-550e8400-e29b-41d4-a716-446655440003' });
  });
});

describe('the project is chosen, the worker started, its tab opened and the choice remembered — separately', () => {
  const PICKED = { id: 'proj-picked', fs_storage_mount_path: '/picked' } as never;
  let launchSpy: ReturnType<typeof vi.spyOn>;
  let proc: ReturnType<typeof started>;
  beforeEach(() => {
    vi.clearAllMocks();
    proc = started();
    launchSpy = vi.spyOn(AgenticProcess, 'launch').mockResolvedValue(proc as never);
  });

  it('a picked project starts and opens the worker there, even when it could not be remembered', async () => {
    const rememberProject = vi.fn(async () => false);
    const { result } = render(conversation(false), {
      resolveProject: async () => ({ kind: 'project', project: PICKED, picked: true }),
      rememberProject,
    });
    await act(async () => result.current.launch('claude_code', () => 'about this message', MSG_ID));

    await waitFor(() => expect(proc.openTerminalDock).toHaveBeenCalledTimes(1));
    expect(launchSpy.mock.calls[0][0]).toMatchObject({
      workdir: '/picked',
      projectId: 'proj-picked',
      scratch: false,
      open: false,
    });
    expect(rememberProject).toHaveBeenCalledWith(PICKED);
  });

  it('"Run (Skip project)" starts it in the scratch folder and remembers nothing', async () => {
    const rememberProject = vi.fn(async () => true);
    const { result } = render(conversation(false), { resolveProject: async () => ({ kind: 'scratch' }), rememberProject });
    await act(async () => result.current.launch('claude_code'));

    await waitFor(() => expect(proc.openTerminalDock).toHaveBeenCalledTimes(1));
    expect(launchSpy.mock.calls[0][0]).toMatchObject({ workdir: undefined, scratch: true });
    expect(rememberProject).not.toHaveBeenCalled();
  });

  it('closing the picker starts nothing', async () => {
    const resolveProject = vi.fn(async () => ({ kind: 'cancelled' as const }));
    const { result } = render(conversation(false), { resolveProject, rememberProject: vi.fn(async () => false) });
    await act(async () => result.current.launch('claude_code'));

    await waitFor(() => expect(resolveProject).toHaveBeenCalled());
    expect(launchSpy).not.toHaveBeenCalled();
  });
});
