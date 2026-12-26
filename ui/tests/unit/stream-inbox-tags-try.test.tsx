/**
 * The tag editor's Try pane: the answer is shown where the run was started — the tag it lands on, or "No tag
 * fits" with Suggest a new tag, which starts the classifier run on the message's conversation (its proposal
 * arrives as a message; nobody waits here).
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { i18n } from '@lingui/core';
import { I18nProvider } from '@lingui/react';
import '@src/i18n-init';

const SUPPORT = 'stream_inbox.support';
const { openDock, dock, message } = vi.hoisted(() => {
  const [id, conversation_id] = ['11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222'];
  const dock = {
    options: { message: id, conversation: conversation_id } as Record<string, string>,
    withOption: vi.fn((key: string, value: string | null) => ({ key, value })),
  };
  const message = {
    id,
    conversation_id,
    tags: [] as string[],
    sender_name: 'Skyline Air',
    text: 'Boarding pass',
    classify: vi.fn(),
  };
  return { openDock: vi.fn(), dock, message };
});
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock, replaceDock: vi.fn() }, currentDock: dock }),
}));
vi.mock('@src/hooks/entity-hooks', () => ({
  useEntitiesQuery: () => ({
    data: [
      { name: 'stream_inbox.support', color: '#22c55e', description: 'Asks for help' },
      { id: 'n1', name: 'stream_inbox.newsletter.pitchbook', description: '' },
      { id: 's1', name: 'stream_inbox', description: '' },
    ],
    refetch: vi.fn(),
  }),
}));
vi.mock('@src/hooks/entity-hooks/useEntity', () => ({
  useEntity: () => ({ data: { ...message, id: dock.options.message } }),
}));
vi.mock('@src/hooks/automations/useAutomations', () => ({ useAutomations: () => ({ data: [] }) }));
vi.mock('@src/components/conversation/ConversationPanel', () => ({ ConversationPanel: () => null }));
vi.mock('@src/components/value-viewer/KindValue', () => ({ KindValue: () => null }));

import { FlowMessage, Tag } from '@sdk';
import { StreamInboxTags } from '@src/components/tags/StreamInboxTags';

function mountStreamInbox() {
  vi.spyOn(FlowMessage, 'classificationSettings').mockResolvedValue(undefined as never);
  vi.spyOn(Tag, 'definitions').mockResolvedValue([]);
  const client = new QueryClient();
  const page = () => (
    <I18nProvider i18n={i18n}>
      <QueryClientProvider client={client}>
        <StreamInboxTags />
      </QueryClientProvider>
    </I18nProvider>
  );
  const { rerender } = render(page());
  return () => rerender(page());
}

async function tryIt(answer: Record<string, unknown>) {
  message.classify.mockResolvedValue(answer);
  mountStreamInbox();
  fireEvent.click(screen.getByTestId('stream-inbox-tag-try-run'));
  return await screen.findByTestId('stream-inbox-tag-try-result');
}

describe('StreamInboxTags — Try', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.restoreAllMocks();
  });

  it('keeps a late answer from replacing the next message’s result', async () => {
    const first = dock.options.message;
    let resolve!: (answer: unknown) => void;
    const pending = new Promise<unknown>((done) => {
      resolve = done;
    });
    message.classify.mockReturnValueOnce(pending).mockResolvedValueOnce({
      exit_code: 0,
      value: { tag: SUPPORT, confidence: 1 },
      detail: 'Second message',
    });
    const nextMessage = mountStreamInbox();
    const run = () => fireEvent.click(screen.getByTestId('stream-inbox-tag-try-run'));
    run();
    await waitFor(() => expect(message.classify).toHaveBeenCalledOnce());
    try {
      dock.options.message = '33333333-3333-4333-8333-333333333333';
      nextMessage();
      run();
      await screen.findByText('Second message');
      await act(async () => {
        resolve({ exit_code: 0, value: { tag: 'stream_inbox.old' }, detail: 'Old answer' });
        await pending;
      });
      expect(screen.getByTestId('stream-inbox-tag-try-landed').textContent).toBe('support');
    } finally {
      dock.options.message = first;
    }
  });

  it('offers Suggest a new tag when no tag fits, and starts the run on the conversation', async () => {
    const start = vi.spyOn(FlowMessage, 'classifyConversations').mockResolvedValue({ call_id: 'run-1' } as never);
    const result = await tryIt({ exit_code: 0, value: { tag: '', confidence: 0.87 }, detail: 'No tag fits.' });
    expect(result.textContent).toContain('No tag fits.');
    expect(screen.getByTestId('stream-inbox-tag-try-sure').textContent).toBe('87% sure');
    fireEvent.click(screen.getByTestId('stream-inbox-tag-try-suggest'));
    expect(start).toHaveBeenCalledWith([message.conversation_id]);
    await waitFor(() => expect(openDock).toHaveBeenCalledWith({ key: 'classify', value: 'run-1' }));
  });

  it('shows the tag it lands on beside Run, and the tree carries no mark', async () => {
    await tryIt({ exit_code: 0, value: { tag: SUPPORT, confidence: 1 }, detail: `Lands on ${SUPPORT}.` });
    const landed = screen.getByTestId('stream-inbox-tag-try-landed');
    expect(landed.textContent).toBe('support');
    expect(screen.getByTestId('stream-inbox-tag-try-sure').textContent).toBe('100% sure');
    expect(screen.queryByTestId('stream-inbox-tag-try-suggest')).toBeNull();
    expect(screen.queryByTestId('stream-inbox-tag-lands')).toBeNull();
    const row = screen.getByTestId(`stream-inbox-tag-row-${SUPPORT}`);
    expect(row.querySelector('input')).toBeNull(); // the editor's rows are picked, not ticked
    fireEvent.click(landed);
    expect(openDock).toHaveBeenLastCalledWith({ key: 'node', value: SUPPORT });
  });

  it('warns on the name of a tag with no description, in the tree and on its page, until one is written', () => {
    const pitchbook = 'stream_inbox.newsletter.pitchbook';
    const { options } = dock;
    dock.options = { ...options, node: pitchbook };
    const rerender = mountStreamInbox();
    const warnings = () => screen.queryAllByLabelText('Tags without a description have more errors');
    // Not on one that has a description, the level only its sub tag defines, nor the root.
    const row = screen.getByTestId(`stream-inbox-tag-row-${pitchbook}`);
    const page = screen.getByTestId('stream-inbox-tag-editor');
    expect(warnings().map((el) => row.contains(el) || page.contains(el))).toEqual([true, true]);
    fireEvent.change(screen.getByTestId('stream-inbox-tag-description'), { target: { value: 'Mail from PitchBook' } });
    expect(warnings()).toEqual([]);
    dock.options = { ...options, node: 'stream_inbox' };
    rerender();
    expect(warnings().map((el) => row.contains(el))).toEqual([true]);
    dock.options = options;
  });

  it('does not offer a suggestion for an answer the classifier could not give', async () => {
    const result = await tryIt({
      exit_code: 1,
      value: null,
      detail: 'No decision service.',
      unavailable: 'no_endpoint',
    });
    expect(result.textContent).toContain('No decision service.');
    expect(screen.queryByTestId('stream-inbox-tag-try-suggest')).toBeNull();
    expect(screen.queryByTestId('stream-inbox-tag-try-sure')).toBeNull();
  });
});
