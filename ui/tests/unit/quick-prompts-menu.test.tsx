/**
 * The terminal bar's quick prompts: a click sends the prompt (and stamps it last-used), Enter in the
 * inline box saves a "Mine" prompt, the session's last prompt is saved — never sent — and delete removes.
 */
import { act, cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Annotation, Group } from '@sdk';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const USER = '56cb3eae-77ff-5727-8d01-08fce10852e0';
const PROJECT = 'c82a1115-2f20-52e0-aa2a-4658898b5873';
const notes = vi.hoisted(() => ({
  prompts: [] as unknown[],
  add: vi.fn(),
  touch: vi.fn(),
  del: vi.fn(),
  save: vi.fn(),
  glow: vi.fn(),
}));

vi.mock('@src/hooks/useAuth', () => ({ useAuth: () => ({ user: { id: USER, name: 'me' } }) }));
vi.mock('@src/hooks/use-entity-notes', async (orig) => ({
  ...(await orig<typeof import('@src/hooks/use-entity-notes')>()),
  useQuickPrompts: () => notes.prompts,
  addQuickPrompt: notes.add,
  touchQuickPrompt: notes.touch,
  deleteNote: notes.del,
  saveNote: notes.save,
}));

vi.mock('@src/lib/animate-glow', () => ({ animateGlow: notes.glow }));
vi.mock('@src/hooks/useGroupTreeRefresh', () => ({ useGroupTreeRefresh: () => undefined }));
vi.mock('@src/components/vibe-button/open-vibe-task', () => ({
  openVibeTask: async (task: { onReady?: () => Promise<void> }) => task.onReady?.(),
}));

import { refreshNode } from '@src/components/browseable-tree/refresh-store';
import { QUICK_PROMPTS_NAMESPACE, QuickPromptsMenu } from '@src/components/notes/QuickPromptsMenu';

const prompt = (content: string) =>
  new Annotation({
    id: crypto.randomUUID(),
    subkind: 'quick_prompt',
    target_type: 'user',
    target_id: USER,
    content,
    data: { color: 'yellow' },
  });

beforeEach(() => {
  notes.prompts = [prompt('Run the tests')];
  vi.clearAllMocks();
  notes.add.mockImplementation((text: string) => prompt(text));
  // The list is the group tree: its root level is what the SDK lists.
  vi.spyOn(Group, 'listRoot').mockImplementation(async () => ({ groups: [], members: notes.prompts as Annotation[] }));
});
afterEach(() => cleanup());

async function open(lastPromptText: string | null = null) {
  const onSend = vi.fn();
  render(<QuickPromptsMenu projectId={PROJECT} isActive lastPromptText={lastPromptText} onSend={onSend} />, { wrapper: MemoryRouter });
  await userEvent.click(screen.getByTestId('quick-prompts-button'));
  await screen.findByTestId('quick-prompt-row');
  return onSend;
}

describe('QuickPromptsMenu', () => {
  it('a click sends the prompt, stamps it last-used and closes the list', async () => {
    const onSend = await open();
    await userEvent.click(screen.getByTestId('quick-prompt-run'));
    expect(onSend).toHaveBeenCalledWith('Run the tests');
    expect(notes.touch).toHaveBeenCalledWith(notes.prompts[0]);
    expect(screen.queryByTestId('quick-prompts-popover')).toBeNull();
  });

  it('Enter in the inline box saves a Mine prompt and sends nothing', async () => {
    const onSend = await open();
    await userEvent.type(screen.getByTestId('quick-prompt-input'), '  Commit it  {Enter}');
    expect(notes.add).toHaveBeenCalledWith('Commit it', { type: 'user', id: USER, name: 'me' }, notes.prompts);
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.getByTestId<HTMLTextAreaElement>('quick-prompt-input').value).toBe('');
  });

  it('a pasted prompt keeps its line breaks, and Shift+Enter adds one', async () => {
    await open();
    await userEvent.click(screen.getByTestId('quick-prompt-input'));
    await userEvent.paste('Do this:\n1. Plan\n2. Commit');
    await userEvent.keyboard('{Shift>}{Enter}{/Shift}3. Repeat{Enter}');
    expect(notes.add.mock.calls[0][0]).toBe('Do this:\n1. Plan\n2. Commit\n3. Repeat');
  });

  it('a prompt just added scrolls into view and glows once, and no other row does', async () => {
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled;
    await open();
    expect(notes.glow).not.toHaveBeenCalled();
    await userEvent.type(screen.getByTestId('quick-prompt-input'), 'Commit it{Enter}');
    const relist = () => act(() => Promise.resolve(refreshNode(`group-root:${QUICK_PROMPTS_NAMESPACE}`)));
    notes.prompts = [notes.add.mock.results[0].value, ...notes.prompts];
    await relist();
    const row = (await screen.findByText('Commit it')).closest('[role="treeitem"]');
    await relist();
    expect(notes.glow.mock.calls).toEqual([[row]]);
    expect(scrolled.mock.contexts).toEqual([row]);
  });

  it("the session's last prompt is saved, not sent — and is not offered once saved", async () => {
    const onSend = await open('Say hi');
    await userEvent.click(screen.getByTestId('quick-prompt-last'));
    expect(notes.add).toHaveBeenCalledWith('Say hi', { type: 'user', id: USER, name: 'me' }, notes.prompts);
    expect(onSend).not.toHaveBeenCalled();
    cleanup();
    await open('Run the tests');
    expect(screen.queryByTestId('quick-prompt-last')).toBeNull();
  });

  it('delete takes two clicks: the first arms it, the second removes the prompt', async () => {
    await open();
    await userEvent.click(screen.getByTestId('quick-prompt-delete'));
    expect(notes.del).not.toHaveBeenCalled();
    expect(screen.getByTestId('quick-prompt-delete').dataset.armed).toBe('true');
    await userEvent.click(screen.getByTestId('quick-prompt-delete'));
    expect(notes.del).toHaveBeenCalledWith(notes.prompts[0]);
  });

  it("a click on the prompt's icon picks its colour or its icon, resets both, and sends nothing", async () => {
    const onSend = await open();
    await userEvent.click(screen.getByTestId('quick-prompt-icon'));
    await userEvent.click(await screen.findByRole('option', { name: 'blue' }));
    expect(notes.save).toHaveBeenLastCalledWith(notes.prompts[0], { data: { icon: null, color: 'blue' } });
    await userEvent.click(screen.getByRole('option', { name: 'Rocket' }));
    expect(notes.save).toHaveBeenLastCalledWith(notes.prompts[0], { data: { icon: 'Rocket', color: 'yellow' } });
    await userEvent.click(screen.getByTestId('icon-color-reset'));
    expect(notes.save).toHaveBeenLastCalledWith(notes.prompts[0], { data: { icon: null, color: 'yellow' } });
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.getByTestId('quick-prompts-popover')).toBeTruthy();
  });

  it('the X on the icon picker closes the picker and keeps the prompts open', async () => {
    await open();
    await userEvent.click(screen.getByTestId('quick-prompt-icon'));
    await userEvent.click(await screen.findByTestId('icon-color-close'));
    expect(screen.queryByTestId('icon-color-picker')).toBeNull();
    expect(screen.getByTestId('quick-prompts-popover')).toBeTruthy();
  });

  it('making an icon opens a chat in place of this one, so the prompts close too', async () => {
    await open();
    await userEvent.click(screen.getByTestId('quick-prompt-icon'));
    await userEvent.click(await screen.findByTestId('make-icon'));
    expect(screen.queryByTestId('icon-color-picker')).toBeNull();
    expect(screen.queryByTestId('quick-prompts-popover')).toBeNull();
  });

  it.each([
    ['a new icon', 'Star', [{ data: { icon: 'Star', color: 'blue' } }]],
    ['a new colour', 'yellow', [{ data: { icon: 'Rocket', color: 'yellow' } }]],
    ['the icon already picked', 'Rocket', []],
    ['the colour already picked', 'blue', []],
  ])('a double click on %s keeps it picked and closes the picker', async (_what, name, saves) => {
    (notes.prompts[0] as Annotation).data = { icon: 'Rocket', color: 'blue' };
    await open();
    await userEvent.click(screen.getByTestId('quick-prompt-icon'));
    await userEvent.dblClick(await screen.findByRole('option', { name }));
    expect(notes.save.mock.calls.map(([, patch]) => patch)).toEqual(saves);
    expect(screen.queryByTestId('icon-color-picker')).toBeNull();
    expect(screen.getByTestId('quick-prompts-popover')).toBeTruthy();
  });

  it('a prompt with its own icon is drawn as that icon', async () => {
    (notes.prompts[0] as Annotation).data = { icon: 'Rocket', color: 'blue' };
    await open();
    expect(screen.getByTestId('quick-prompt-icon').querySelector('[data-testid="colored-icon"]')).toBeTruthy();
  });

  it('edit changes the text in place and sends nothing', async () => {
    const onSend = await open();
    await userEvent.click(screen.getByTestId('quick-prompt-edit'));
    const box = screen.getByTestId('quick-prompt-edit-input');
    await userEvent.clear(box);
    await userEvent.type(box, 'Run all tests{Enter}');
    expect(notes.save).toHaveBeenCalledWith(notes.prompts[0], { content: 'Run all tests' });
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.queryByTestId('quick-prompt-edit-input')).toBeNull();
  });
});
