/**
 * A Stream Inbox row's tag cell: no tags → the crossed tag alone, one → its chip, more → the first + count;
 * every form opens the same quick menu through the URL (`message_tags=<id>:picker`).
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const { openDock, dock } = vi.hoisted(() => {
  const dock = { options: {} as Record<string, string>, withOption: vi.fn((key: string, value: string) => ({ key, value, toUrl: () => `/dock/stream_inbox?${key}=${value}` })) };
  return { openDock: vi.fn(), dock };
});
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock }, currentDock: dock }),
  useNavigationActions: () => ({ openDock }),
}));
const openAgenticProcess = vi.hoisted(() => vi.fn());
vi.mock('@src/navigation/agentic-process-open', () => ({ openAgenticProcess }));
// The menu's live read of the message's sessions; the list takes them as a prop.
vi.mock('@src/hooks/conversation/useMessageAutomationSessions', async (original) => ({ ...(await original<object>()), useRunSessions: () => new Map() }));
const { conversation } = vi.hoisted(() => ({ conversation: [] as unknown[] }));
vi.mock('@src/hooks/entity-hooks', () => ({
  // Only the conversation's messages are read with `enabled`; every other read is the tags.
  useEntitiesQuery: (_request: unknown, options?: { enabled?: boolean }) => ({
    data: options?.enabled ? conversation : [{ name: 'stream_inbox.support.billing', color: '#8b5cf6' }],
  }),
}));
vi.mock('@tanstack/react-query', () => ({
  useQuery: ({ queryKey }: { queryKey: string[] }) => ({
    data:
      queryKey[1] === 'tree'
        ? ['stream_inbox', 'stream_inbox.refunds', 'stream_inbox.urgent', 'stream_inbox.sales'].map((name) => ({ name, count: 0 }))
        : undefined,
    refetch: vi.fn(),
  }),
  useMutation: ({ mutationFn }: { mutationFn: (value?: unknown) => Promise<unknown> }) => ({ mutate: (value?: unknown) => void mutationFn(value), mutateAsync: vi.fn() }),
}));
const { rules } = vi.hoisted(() => ({ rules: [] as Array<{ id: string; enabled: boolean; when: { event: { message_tags: string[] } }; then?: { kind: string; target?: string; prompt?: string }[] }> }));
vi.mock('@src/hooks/automations/useAutomations', () => ({ useAutomations: () => ({ data: rules }) }));

import { AutomationRunList, MessageTags } from '@src/components/tags/MessageTags';
import { AgenticProcess, FlowMessage, TypeId } from '@sdk';

const M1 = '0b2f0c0e-6a3b-4a57-9d8e-5b6c7d8e9f01';
const cell = (tags: string[]) => {
  render(<MessageTags message={{ id: 'm1', tags } as unknown as FlowMessage} compact />);
  return screen.getByTestId('message-tags-menu');
};

/** The whole tag the row's button is in: its name, the pencil, and what comes after. */
const pill = (tags: string[]) => cell(tags).closest<HTMLElement>('.tag-pill')!;

describe('MessageTags compact cell', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    rules.length = 0;
  });

  it('shows ⚡ when an automation runs on its tags, and the count when more than one', () => {
    const rule = (id: string, enabled = true) => ({ id, enabled, when: { event: { message_tags: ['stream_inbox.support'] } } });
    expect(pill(['stream_inbox.support.billing']).querySelector('[data-testid=message-tags-automations-count]')).toBeNull();
    cleanup();
    rules.push(rule('r1'), rule('r2', false));
    expect(screen.queryByTestId('message-tags-automations-count')).toBeNull();
    expect(pill(['stream_inbox.support.billing']).textContent).toBe('billing');
    expect(screen.getByTestId('message-tags-automations-count')).toBeTruthy();
    cleanup();
    rules.push(rule('r3'));
    expect(pill(['stream_inbox.support.billing']).textContent).toBe('billing2');
  });

  it('shows the crossed tag alone when there are no tags', () => {
    const button = cell([]);
    expect(button.textContent).toBe('');
    expect(button.getAttribute('aria-label')).toBe('No tags — add one');
  });

  it('shows one tag by its last segment, in its colour', () => {
    const tag = pill(['stream_inbox.support.billing']);
    expect(tag.textContent).toBe('billing');
    expect(tag.getAttribute('style')).toContain('#8b5cf6');
  });

  it('shows the first tag and a count, and opens the quick menu through the URL', () => {
    const tag = pill(['stream_inbox.support.billing', 'stream_inbox.urgent', 'stream_inbox.customer.vip']);
    expect(tag.textContent).toBe('billing+2');
    // The name opens it, and so does the count after the pencil.
    for (const part of [screen.getByTestId('message-tags-menu'), within(tag).getByText('+2')]) {
      vi.clearAllMocks();
      fireEvent.click(part);
      expect(dock.withOption).toHaveBeenCalledWith('message_tags', 'm1:picker');
      expect(openDock).toHaveBeenCalledTimes(1);
    }
  });

  it('changes the first tag from its pencil, without opening the menu', async () => {
    const [refunds, urgent] = ['stream_inbox.refunds', 'stream_inbox.urgent'];
    const message = { id: 'm1', tags: [refunds, urgent], replaceTag: vi.fn().mockResolvedValue(undefined) };
    render(<MessageTags message={message as unknown as FlowMessage} compact />);
    fireEvent.click(screen.getByTestId(`tag-pen-${refunds}`));
    const menu = within(screen.getByTestId('quick-tag-menu'));
    // The tags are the message's own tree: its root is not one of them, and what it already has is ticked.
    expect(menu.queryByText('stream_inbox')).toBeNull();
    fireEvent.click(menu.getByTestId('quick-tag-tag-stream_inbox.sales'));
    await waitFor(() => expect(message.replaceTag.mock.calls).toEqual([[refunds, 'stream_inbox.sales']]));
    expect(openDock).not.toHaveBeenCalled();
  });

  it('says a failed automation on the row, only when one failed', () => {
    cell(['stream_inbox.support.bug']);
    expect(screen.queryByTestId('stream-inbox-row-failed')).toBeNull();
    cleanup();
    const queue = [{ id: 'e1', trigger_id: 't1', automation_name: 'Bug → open a ticket', tag: 'stream_inbox.support.bug', status: 'failed' }];
    const message = { id: 'm1', conversation_id: 'c1', tags: ['stream_inbox.support.bug'], message_processing: { queue } };
    render(<MessageTags message={message as unknown as FlowMessage} compact />);
    expect(screen.getByTestId('stream-inbox-row-failed').getAttribute('title')).toBe('Bug → open a ticket failed');
  });
});

describe('the quick menu', () => {
  const rule = (id: string) => ({ id, enabled: true, when: { event: { message_tags: ['stream_inbox.support'] } } });
  const open = (tags: string[], section = '', actions = {}) => {
    cleanup();
    dock.options = { message_tags: `${M1}:picker${section}` };
    render(<MessageTags message={{ id: M1, conversation_id: 'c82a1115-2f20-42e0-aa2a-4658898b5873', tags, ...actions } as unknown as FlowMessage} compact />);
    return within(screen.getByTestId('message-tags-picker'));
  };
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    rules.length = 0;
    dock.options = {};
  });

  it('is for creating an automation, and lists the ones there are under a title, with nothing to open', () => {
    const none = open(['stream_inbox.support']);
    expect(none.queryByTestId('message-tags-automations')).toBeNull();
    fireEvent.click(none.getByTestId('message-tags-create-automation'));
    expect(openDock.mock.calls[0][0].options).toMatchObject({ creating: 'message', tag: 'stream_inbox.support', message: M1 });
    rules.push(rule('r1'));
    const some = open(['stream_inbox.support']);
    expect(some.getByTestId('message-tags-automations').textContent).toBe('Automations');
    expect(some.getByTestId('automation-run')).toBeTruthy();   // the list is there without a click
    const untagged = open([]);
    expect(untagged.getByText('No tags yet')).toBeTruthy();
    expect(untagged.queryByTestId('message-tags-automations')).toBeNull();
  });

  it('lists the automations of its own message, not each run in the conversation', () => {
    rules.push(rule('r1'));
    const mail = (id: string, ran: boolean) => ({
      id,
      tags: ['stream_inbox.support'],
      message_processing: { queue: ran ? [{ id: `run-${id}`, trigger_id: 'r1', tag: 'stream_inbox.support', status: 'succeeded' }] : [] },
    });
    const rows = (ran: boolean) => {
      const own = mail(M1, ran);
      conversation.splice(0, conversation.length, mail('m2', true), own);
      const { message_processing } = own;
      return open(['stream_inbox.support'], '', { message_processing }).getAllByTestId(/^conversation-automation-/).map((row) => row.dataset.testid);
    };
    expect(rows(true)).toEqual([`conversation-automation-run-${M1}`]);
    // Not run on this one yet: it runs here, whatever it did on the other.
    expect(rows(false)).toEqual([`conversation-automation-${M1}:r1`]);
    expect(screen.getByTestId('automation-run')).toBeTruthy();
  });

  it('runs the classifier on a message with no tags, and gives it the tag it lands on', async () => {
    expect(open(['stream_inbox.support']).queryByTestId('message-tags-run')).toBeNull();
    const run = async (tag: string) => {
      const classify = vi.fn().mockResolvedValue({ exit_code: 0, detail: '', value: { tag, confidence: 1 } });
      const applyClassification = vi.fn().mockResolvedValue(undefined);
      fireEvent.click(open([], '', { classify, applyClassification }).getByTestId('message-tags-run'));
      await waitFor(() => expect(classify).toHaveResolved());
      return applyClassification;
    };
    expect(await run('stream_inbox.sales')).toHaveBeenCalledWith('stream_inbox.sales');
    expect(await run('')).not.toHaveBeenCalled(); // no tag fits
  });

  it('keeps everything about the tags under Advanced, closed every time it opens', () => {
    const menu = open(['stream_inbox.support']);
    expect(menu.queryByTestId('message-tags-manage')).toBeNull();
    fireEvent.click(menu.getByTestId('message-tags-advanced'));
    expect(dock.withOption).toHaveBeenLastCalledWith('message_tags', `${M1}:picker:advanced`);
    const advanced = open(['stream_inbox.support'], ':advanced');
    expect(advanced.getByTestId('message-tags-manage')).toBeTruthy();
    expect(advanced.getByTestId('message-tags-classify')).toBeTruthy();
    // Changing the tags is the pencil and the +, not a second field here.
    expect(advanced.queryByRole('checkbox')).toBeNull();
    expect(advanced.queryByRole('textbox')).toBeNull();
    // The tag opens the menu with no part of it open.
    cleanup();
    dock.options = {};
    fireEvent.click(cell(['stream_inbox.support']));
    expect(dock.withOption).toHaveBeenLastCalledWith('message_tags', 'm1:picker');
  });

  it('adds a tag with the +', async () => {
    const addTag = vi.fn().mockResolvedValue(undefined);
    fireEvent.click(open(['stream_inbox.support'], '', { addTag }).getByTestId('tag-add'));
    fireEvent.click(within(screen.getByTestId('quick-tag-menu')).getByTestId('quick-tag-tag-stream_inbox.sales'));
    await waitFor(() => expect(addTag.mock.calls).toEqual([['stream_inbox.sales']]));
  });

  it('has the Vibe button for automating messages like this one', () => {
    expect(open(['stream_inbox.support']).getByTestId('message-tags-automate').getAttribute('aria-label')).toBe('Automate messages like this');
  });

  it('shows the session that automates the message beside its tag, until the automation is made', () => {
    const asked = new TypeId(FlowMessage.type, 'f669e1a9-572c-4fd2-9fd8-292c7838c7e1');
    const session = (status: string, made: TypeId[] = []) =>
      ({
        id: 'p1', status, worker_status: 'complete', sharedContextEntities: [asked, ...made],
        getContextEntryData: (tid: TypeId) => (tid.type === FlowMessage.type ? { role: 'automate' } : undefined),
      }) as unknown as AgenticProcess;
    const chip = (automate: AgenticProcess, id: string = asked.id) => {
      cleanup();
      render(<MessageTags message={{ id, tags: ['stream_inbox.sales'] } as unknown as FlowMessage} compact automate={automate} />);
      return screen.queryByTestId('message-automate-chip')?.getAttribute('data-status') ?? null;
    };
    expect(chip(session('working'))).toBe('working');
    expect(chip(session('ready.done', [new TypeId('trigger', asked.id)]))).toBeNull();
    expect(chip(session('working'), 'a-newer-message')).toBeNull();
  });
});

describe('MessageTags on a message bubble', () => {
  afterEach(() => {
    cleanup();
    openDock.mockClear();
  });

  it('opens an unregistered tag by its full name from the keyboard and the hover card', async () => {
    const user = userEvent.setup();
    const name = '--demo--.mail.incoming';
    const message = { id: 'm1', tags: [name], removeTag: vi.fn() };
    render(<MessageTags message={message as unknown as FlowMessage} />);
    const chip = screen.getByRole('button', { name: 'incoming' });
    chip.focus();
    await user.tab(); // its pencil
    await user.tab();
    await user.keyboard('{Enter}');
    expect(openDock.mock.calls[0][0].toUrl()).toBe(`/dock/tag/browse/${name}`);
    await user.hover(chip);
    const card = await screen.findByTestId(`tag-card-${name}`);
    await user.click(within(card).getByTitle('Open in Tag Browser'));
    expect(openDock).toHaveBeenCalledTimes(2);
    expect(openDock.mock.calls[1][0].toUrl()).toBe(`/dock/tag/browse/${name}`);
    expect(message.removeTag).not.toHaveBeenCalled();
  });

  it('shows ⚡ only when it asks for something: yellow on a failure, counted while automations wait', () => {
    const strip = (...statuses: string[]) => {
      cleanup();
      const queue = statuses.map((status, i) => ({ id: `e${i}`, trigger_id: `t${i}`, automation_name: `Rule ${i}`, tag: 'a', status }));
      render(<MessageTags message={{ id: 'm1', tags: ['a'], message_processing: { queue } } as unknown as FlowMessage} />);
      return screen.queryByTestId('message-automation-queue');
    };
    expect(strip()).toBeNull();
    expect(strip('succeeded', 'skipped', 'cancelled')).toBeNull();
    const failed = strip('succeeded', 'failed')!;
    expect(failed.textContent).toBe('');
    expect(failed.hasAttribute('data-failed')).toBe(true);
    expect(failed.getAttribute('title')).toBe('Rule 1 failed');
    const pending = strip('succeeded', 'running', 'queued')!;
    expect(pending.textContent).toBe('2');
    expect(pending.hasAttribute('data-failed')).toBe(false);
    const both = strip('interrupted', 'queued')!;
    expect(both.textContent).toBe('1');
    expect(both.hasAttribute('data-failed')).toBe(true);
  });
});

describe('AutomationRunList', () => {
  afterEach(() => {
    cleanup();
    rules.length = 0;
  });

  it('groups automations under each tag with its own +; a ran one opens its run', () => {
    const entries = [
      { id: 'e1', trigger_id: 't1', automation_name: 'Newsletter digest', tag: 'stream_inbox.newsletter', status: 'succeeded', run_id: 'r1' },
      { id: 'e2', trigger_id: 't2', automation_name: 'Archive later', tag: 'stream_inbox.newsletter', status: 'queued' },
    ] as const;
    render(<AutomationRunList entries={[...entries]} context={{ message: M1 }} tags={['stream_inbox.newsletter', 'stream_inbox.receipts']} />);
    const group = screen.getByTestId('automation-tag-group-stream_inbox.newsletter');
    expect(group.textContent).toBe('newsletter');
    expect(screen.getByTestId('automation-tag-group-stream_inbox.receipts')).toBeTruthy();   // a tag with none still has its +
    const done = screen.getByTestId('conversation-automation-e1');
    expect(done.textContent).toBe('Newsletter digestDone');
    expect(screen.getByTestId('conversation-automation-e2').textContent).toContain('Scheduled');
    fireEvent.click(done.querySelector('button')!);
    expect(openDock).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByTestId('automation-tag-add-stream_inbox.newsletter'));
    expect(openDock).toHaveBeenCalledTimes(2);
  });

  it('an automation that never ran says so, and what it ends up doing, and runs on one click', () => {
    const run = vi.fn(() => Promise.resolve());
    const event = { message_tags: ['stream_inbox.newsletter'] };
    rules.push({ id: 't1', enabled: true, when: { event }, then: [{ kind: 'mark_read' }, { kind: 'archive' }] });
    rules.push({ id: 't2', enabled: true, when: { event }, then: [{ kind: 'run_agent', target: 'prompt-runner', prompt: 'Sum it up' }] });
    const row = { id: 'm1:t1', trigger_id: 't1', automation_name: 'Archive later', tag: 'stream_inbox.newsletter', status: 'not_run' } as const;
    render(<AutomationRunList entries={[row, { ...row, id: 'e2', trigger_id: 't2', status: 'queued' }]} context={{}} onRun={run} />);
    expect(screen.getByText('Sum it up')).toBeTruthy();
    expect(screen.getByTestId('conversation-automation-m1:t1').textContent).toContain('Not run');
    expect(screen.getByText('archive the conversation').closest<HTMLElement>('[title]')?.title).toBe('Archive later');
    fireEvent.click(screen.getByTestId('automation-run'));
    expect(run).toHaveBeenCalledTimes(1);
  });

  it('a run that has a session shows the session instead of its status, and an ended one runs again', () => {
    const again = vi.fn(() => Promise.resolve());
    const entry = { id: 'e1', trigger_id: 't1', automation_name: 'Review', tag: 'stream_inbox.newsletter', status: 'succeeded', run_id: 'r1' } as const;
    const session = new AgenticProcess({ id: 'p-1', name: 'prompt-runner', status: 'ready.done', context_data: { automation: { run_id: 'r1' } } } as never);
    const other = new AgenticProcess({ id: 'p-2', status: 'working', context_data: { automation: { run_id: 'r9' } } } as never);
    render(<AutomationRunList entries={[entry, { ...entry, id: 'e2', run_id: undefined, status: 'queued' }]} context={{}} sessions={new Map([['r9', other], ['r1', session]])} onRunAgain={again} />);
    const row = screen.getByTestId('conversation-automation-e1');
    expect(row.textContent).toBe('ReviewOpen');
    fireEvent.click(within(row).getByTestId('automation-session'));
    expect(openAgenticProcess.mock.calls[0][0]).toBe('p-1');
    // Queued: no session yet, nothing to run again.
    expect(screen.getByTestId('conversation-automation-e2').textContent).toBe('ReviewScheduled');
    expect(screen.getAllByTestId('automation-run-again')).toHaveLength(1);
    fireEvent.click(screen.getByTestId('automation-run-again'));
    expect(again).toHaveBeenCalledWith(entry);
  });
});
