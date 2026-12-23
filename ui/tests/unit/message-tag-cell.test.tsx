/**
 * A Stream Inbox row's tag cell: no tags → the crossed tag alone, one → its chip, more → the first + count;
 * every form opens the same quick menu through the URL (`message_tags=<id>:picker`).
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const { openDock, dock } = vi.hoisted(() => {
  const dock = { options: {} as Record<string, string>, withOption: vi.fn((key: string, value: string) => ({ key, value })) };
  return { openDock: vi.fn(), dock };
});
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: { openDock }, currentDock: dock }) }));
vi.mock('@src/hooks/entity-hooks', () => ({
  useEntitiesQuery: () => ({ data: [{ name: 'stream_inbox.support.billing', color: '#8b5cf6' }] }),
}));
vi.mock('@tanstack/react-query', () => ({
  useQuery: () => ({ data: undefined }),
  useMutation: () => ({ mutateAsync: vi.fn() }),
}));
const { rules } = vi.hoisted(() => ({ rules: [] as Array<{ id: string; enabled: boolean; when: { event: { message_tags: string[] } } }> }));
vi.mock('@src/hooks/automations/useAutomations', () => ({ useAutomations: () => ({ data: rules }) }));

import { AutomationRunList, MessageTags, treeRows } from '@src/components/tags/MessageTags';
import type { FlowMessage } from '@sdk';

const cell = (tags: string[]) => {
  render(<MessageTags message={{ id: 'm1', tags } as unknown as FlowMessage} compact />);
  return screen.getByTestId('message-tags-menu');
};

describe('MessageTags compact cell', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    rules.length = 0;
  });

  it('shows ⚡ when an automation runs on its tags, and the count when more than one', () => {
    const rule = (id: string, enabled = true) => ({ id, enabled, when: { event: { message_tags: ['stream_inbox.support'] } } });
    expect(cell(['stream_inbox.support.billing']).querySelector('[data-testid=message-tags-automations-count]')).toBeNull();
    cleanup();
    rules.push(rule('r1'), rule('r2', false));
    expect(screen.queryByTestId('message-tags-automations-count')).toBeNull();
    expect(cell(['stream_inbox.support.billing']).textContent).toBe('billing');
    expect(screen.getByTestId('message-tags-automations-count')).toBeTruthy();
    cleanup();
    rules.push(rule('r3'));
    expect(cell(['stream_inbox.support.billing']).textContent).toBe('billing2');
  });

  it('shows the crossed tag alone when there are no tags', () => {
    const button = cell([]);
    expect(button.textContent).toBe('');
    expect(button.getAttribute('aria-label')).toBe('No tags — add one');
  });

  it('shows one tag by its last segment, in its colour', () => {
    const button = cell(['stream_inbox.support.billing']);
    expect(button.textContent).toBe('billing');
    expect(button.getAttribute('style')).toContain('#8b5cf6');
  });

  it('shows the first tag and a count, and opens the quick menu through the URL', () => {
    const button = cell(['stream_inbox.support.billing', 'stream_inbox.urgent', 'stream_inbox.customer.vip']);
    expect(button.textContent).toBe('billing+2');
    fireEvent.click(button);
    expect(dock.withOption).toHaveBeenCalledWith('message_tags', 'm1:picker');
    expect(openDock).toHaveBeenCalled();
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

describe('MessageTags on a message bubble', () => {
  afterEach(() => {
    cleanup();
    openDock.mockClear();
  });

  it('opens an unregistered tag by its full name from the keyboard and the hover card', async () => {
    const user = userEvent.setup();
    const name = '--demo--.mail.inbox';
    const message = { id: 'm1', tags: [name], removeTag: vi.fn() };
    render(<MessageTags message={message as unknown as FlowMessage} />);
    const chip = screen.getByRole('button', { name: 'inbox' });
    chip.focus();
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
  afterEach(cleanup);

  it('groups automations under each tag with its own +; a ran one opens its run', () => {
    const entries = [
      { id: 'e1', trigger_id: 't1', automation_name: 'Newsletter digest', tag: 'stream_inbox.newsletter', status: 'succeeded', run_id: 'r1' },
      { id: 'e2', trigger_id: 't2', automation_name: 'Archive later', tag: 'stream_inbox.newsletter', status: 'queued' },
    ] as const;
    render(<AutomationRunList entries={[...entries]} context={{ message: 'm1' }} tags={['stream_inbox.newsletter', 'stream_inbox.receipts']} />);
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

  it('an automation that never ran says so and runs on one click', () => {
    const run = vi.fn(() => Promise.resolve());
    const row = { id: 'm1:t1', trigger_id: 't1', automation_name: 'Archive later', tag: 'stream_inbox.newsletter', status: 'not_run' } as const;
    render(<AutomationRunList entries={[row]} context={{}} onRun={run} />);
    expect(screen.getByTestId('conversation-automation-m1:t1').textContent).toContain('Not run');
    fireEvent.click(screen.getByTestId('automation-run'));
    expect(run).toHaveBeenCalledTimes(1);
  });
});

describe('treeRows', () => {
  it('walks the root subtree depth-first, intermediates included', () => {
    expect(treeRows(['stream_inbox.support.billing', 'stream_inbox.sales', 'other.x'], 'stream_inbox')).toEqual([
      { name: 'stream_inbox.sales', depth: 0 },
      { name: 'stream_inbox.support', depth: 0 },
      { name: 'stream_inbox.support.billing', depth: 1 },
    ]);
  });
});
