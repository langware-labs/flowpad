/**
 * A help task's page shows the request it came from: who asked, the one way to its conversation, the
 * diagnosis as its context, and the request's files. All of it is found through the task's conversation —
 * which the asker's task names itself and the helper's received copy reaches through the request's message.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ diagnosis: vi.fn(), openDock: vi.fn(), message: null as unknown }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: h.openDock }, currentDock: null }),
}));
vi.mock('@sdk', async (orig) => ({ ...(await orig<typeof import('@sdk')>()), helpRequestDiagnosis: h.diagnosis }));
vi.mock('@sdk/react/hooks', async (orig) => ({
  ...(await orig<typeof import('@sdk/react/hooks')>()),
  useEntity: () => ({ data: h.message }),
}));
vi.mock('@src/components/conversation/useMessageAttachments', () => ({
  useFlowMessageAttachments: () => [{ name: 'diagnosis.value.json', value_kind: 'diagnosis' }],
}));

import { AttachmentType, type FlowMessage, HELP_REQUEST_FILE, Task, TaskKind } from '@sdk';
import {
  AskedByChip,
  HelpTaskContextSection,
  OpenConversationButton,
  RequestFiles,
} from '@src/components/assets/editor/task/HelpTaskContext';
import { useTaskConversation } from '@src/hooks/use-task-conversation';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  h.message = null;
});

const helpTask = (over: Record<string, unknown> = {}) =>
  new Task({ id: crypto.randomUUID(), type: 'task', title: 'Gmail keeps failing', kind: TaskKind.VIBE, ...over });

describe("a help task's conversation", () => {
  const CONV = 'c0000001-0000-4000-8000-000000000001';
  const linked = { shared_context_entities: [`conversation-${CONV}`] };

  it('is the one its shared context names, on both machines', () => {
    expect(renderHook(() => useTaskConversation(helpTask(linked))).result.current.conversationId).toBe(CONV);
  });

  it("is not guessed from the request's message: a task with no link has no conversation", () => {
    h.message = { id: 'm1', conversation_id: 'conv-2' };
    const unlinked = helpTask({ shared_context_entities: ['flow_message-11111111-1111-4111-8111-111111111111'] });
    expect(renderHook(() => useTaskConversation(unlinked)).result.current.conversationId).toBeNull();
  });

  it('is none for a task nothing links to one; any task made in a conversation lives there', () => {
    expect(renderHook(() => useTaskConversation(helpTask())).result.current.conversationId).toBeNull();
    const standard = helpTask({ kind: 'standard', ...linked });
    expect(renderHook(() => useTaskConversation(standard)).result.current.conversationId).toBe(CONV);
  });
});

describe("a help task's context", () => {
  const state = {
    state: 'help_requested',
    availability: 'ready',
    finding: '',
    issue: 'Gmail keeps failing',
    request: 'Gmail keeps failing',
    diagnosing: false,
    diagnosis: {
      status: 'informational',
      cause: 'user',
      title: 'App password rejected',
      summary: 's',
      rca: 'Google refuses it.',
      fix: 'Create a new app password.',
      findings: [],
    },
  };

  const renderSection = () =>
    render(<HelpTaskContextSection conversationId="c0000001-0000-4000-8000-000000000001" fallback={<span>plain description</span>} />);

  it('says the issue, the root cause and the fix, folds the rest under Details, and has no buttons', async () => {
    h.diagnosis.mockResolvedValue(state);
    renderSection();

    const context = await screen.findByTestId('task-context');
    expect(context).toHaveTextContent('App password rejected');
    expect(context).toHaveTextContent('Create a new app password.');
    expect(screen.queryByText('plain description')).toBeNull();
    expect(context.querySelectorAll('button')).toHaveLength(1); // the Details toggle, nothing else

    fireEvent.click(screen.getByTestId('diagnosis-details-toggle'));
    expect(screen.getByTestId('diagnosis-details')).toHaveTextContent('What happened');
    expect(screen.getByTestId('diagnosis-details')).toHaveTextContent('Google refuses it.');
  });

  it.each([
    ['on_its_way', 'On its way'],
    ['not_requested', 'Not requested'],
  ])('keeps the plain description while there is no diagnosis here, and says so: %s', async (availability, label) => {
    h.diagnosis.mockResolvedValue({ ...state, diagnosis: null, availability });
    renderSection();

    expect(await screen.findByTestId('diagnosis-availability')).toHaveTextContent(label);

    expect(await screen.findByText('plain description')).toBeInTheDocument();
    expect(screen.queryByTestId('task-context')).toBeNull();
  });

  it('opens the conversation with its one action, and names who asked', () => {
    render(
      <>
        <AskedByChip task={helpTask({ reporter: 'ami@x.com' })} />
        <OpenConversationButton conversationId="conv-1" />
      </>,
    );

    expect(screen.getByTestId('task-asked-by')).toHaveTextContent('Asked by: Ami');
    fireEvent.click(screen.getByTestId('task-open-conversation'));
    expect(h.openDock).toHaveBeenCalledTimes(1);
    expect(h.openDock.mock.calls[0][0].tabHash).toContain('conv-1');
  });

  it("names the request's files, the screen and the session apart, without its carrier file", () => {
    const file = (name: string) => ({ attachment_type: AttachmentType.FILE, data: `data/${name}` });
    const message = { id: 'm1', attachment: [HELP_REQUEST_FILE, 'diagnosis.value.json', 'screen.value.json', 'session.value.json', 'logs.txt'].map(file) };
    render(<RequestFiles message={message as unknown as FlowMessage} conversationId="conv-1" />);

    const files = screen.getByTestId('task-request-files');
    expect(files).toHaveTextContent('Diagnosis');
    expect(files).toHaveTextContent('Screen');
    expect(files).toHaveTextContent('Session');
    expect(files).toHaveTextContent('logs.txt');
    expect(files).not.toHaveTextContent(HELP_REQUEST_FILE);
  });
});
