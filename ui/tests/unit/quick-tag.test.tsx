/** The quick tag menu, on a pill: everything it can do to one tag, from the mouse and from the keyboard. */
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { dataManager } from '@sdk';
import { Tag, type TagNode, type TagRename } from '@sdk/entities/tag';
import { QuickTagAt, QuickTagMenu, type TypedTag } from '@src/components/tags/quick/QuickTag';
import { TagField } from '@src/components/tags/quick/TagField';
import { TagCard } from '@src/components/tags/TagCard';
import { indexTags } from '@src/components/tags/tag-browser-model';

const node = (name: string, more: Partial<TagNode> = {}): TagNode => ({
  name,
  id: `id-${name}`,
  title: null,
  description: null,
  color: null,
  icon_key: null,
  status: null,
  system: false,
  stream_inbox: false,
  count: 0,
  was: [],
  ...more,
});
const REFUNDS = 'support.billing.refunds';
const TREE = [
  node('support'),
  node('support.billing'),
  node(REFUNDS, { status: 'stated', title: 'Refunds', count: 3 }),
  node(`${REFUNDS}.partial`, { status: 'proposed' }),
  node('support.shipping'),
  node('sales.pricing'),
];

/** A thing with tags, holding them the way a page does. */
function mount(tags = [REFUNDS], more: Partial<Parameters<typeof TagField>[0]> = {}) {
  const calls = { onAdd: vi.fn(), onReplace: vi.fn(), onRemove: vi.fn(), onRenamed: vi.fn() };
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TagField tags={tags} project="p1" {...calls} {...more} />
    </QueryClientProvider>,
  );
  return { user: userEvent.setup(), ...calls };
}
const openPencil = async (user: ReturnType<typeof userEvent.setup>, name = REFUNDS) => {
  await user.click(screen.getByTestId(`tag-pen-${name}`));
  await screen.findByTestId(`quick-tag-tag-${name}`);
};
const closed = () => waitFor(() => expect(screen.queryByTestId('quick-tag-menu')).toBeNull());

const stubs = () => ({
  tree: vi.spyOn(Tag, 'tree').mockResolvedValue(TREE),
  define: vi.spyOn(Tag, 'define').mockResolvedValue({} as never),
  edit: vi.spyOn(Tag, 'edit').mockResolvedValue({} as never),
  usage: vi.spyOn(Tag, 'usage').mockResolvedValue({ name: REFUNDS, count: 14, places: { message: 14 } }),
});
let api: ReturnType<typeof stubs>;
beforeEach(() => {
  vi.spyOn(dataManager, 'getAllTypeInfos').mockReturnValue([]);
  api = stubs();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('keeps a tag’s own buttons when another is taken off, so a quick second click never lands on a third', () => {
  const field = (tags: string[]) => (
    <QueryClientProvider client={new QueryClient()}>
      <TagField tags={tags} onAdd={vi.fn()} onReplace={vi.fn()} onRemove={vi.fn()} />
    </QueryClientProvider>
  );
  const { rerender } = render(field(['a', 'b', 'c']));
  const off = (tag: string) => screen.getByRole('button', { name: `Remove tag ${tag}` });
  const [b, c] = [off('b'), off('c')];
  rerender(field(['b', 'c']));
  expect([off('b'), off('c')]).toEqual([b, c]);
  expect(b.isConnected && c.isConnected).toBe(true);
});

it('offers nothing to pick or edit until the tags are read, and then takes the Enter that came first', async () => {
  let read!: (tags: TagNode[]) => void;
  api.tree.mockReturnValue(new Promise((resolve) => (read = resolve)));
  const { user, onReplace } = mount();
  await user.click(screen.getByTestId(`tag-pen-${REFUNDS}`));
  await user.type(await screen.findByTestId('quick-tag-field'), 'shipping{Enter}');
  expect(screen.queryByRole('option')).toBeNull();
  expect(screen.queryByTestId('quick-tag-edit')).toBeNull();
  read(TREE);
  await closed();
  expect(onReplace.mock.calls).toEqual([[REFUNDS, 'support.shipping']]);
});

describe('another tag', () => {
  it.each([
    ['its child', `${REFUNDS}.partial`],
    ['its parent', 'support.billing'],
    ['a sibling of the parent', 'support.shipping'],
  ])('sets %s with one click, and defines nothing', async (_what, name) => {
    const { user, onReplace } = mount();
    await openPencil(user);
    await user.click(await screen.findByTestId(`quick-tag-tag-${name}`));
    await closed();
    expect(onReplace.mock.calls).toEqual([[REFUNDS, name]]);
    expect(api.define).not.toHaveBeenCalled();
  });

  it.each([
    ['under it', `${REFUNDS}.policy`],
    ['beside it', 'support.billing.policy'],
    ['beside its parent', 'support.policy'],
    ['on its own', 'policy'],
  ])('makes a new one %s, in the project the thing is in', async (_what, name) => {
    const { user, onReplace } = mount();
    await openPencil(user);
    await user.keyboard('Policy');
    await user.click(screen.getByTestId(`quick-tag-new-${name}`));
    await closed();
    expect(api.define).toHaveBeenCalledWith(name, undefined, 'p1');
    expect(onReplace.mock.calls).toEqual([[REFUNDS, name]]);
  });

  it('makes a new one where it is written: one click or arrow to the place, its name, Enter', async () => {
    const { user, onReplace } = mount([REFUNDS, 'support.shipping']);
    await openPencil(user);
    await user.click(screen.getByLabelText('New tag beside billing'));
    await user.keyboard('{Enter}!!{Enter}'); // no name yet, then none that can be one
    expect(screen.getByText('Use letters, numbers, - and _.')).toBeTruthy();
    await user.keyboard('{Backspace}{Backspace}shipping{Enter}'); // the thing has it
    expect(api.define).not.toHaveBeenCalled();
    await user.click(screen.getByLabelText('New tag beside refunds')); // another place after all
    await user.keyboard('Policy{Enter}');
    await closed();
    await openPencil(user);
    await user.keyboard('{ArrowDown}partial{Enter}'); // right under the tag, and there is one
    await closed();
    expect(api.define.mock.calls).toEqual([['support.billing.policy', undefined, 'p1']]);
    expect(onReplace.mock.calls).toEqual([
      [REFUNDS, 'support.billing.policy'],
      [REFUNDS, `${REFUNDS}.partial`],
    ]);
    await openPencil(user);
    await user.keyboard('{ArrowDown}{ArrowDown}{Enter}'); // the arrows go on, past the place
    await closed();
    expect(onReplace).toHaveBeenLastCalledWith(REFUNDS, `${REFUNDS}.partial`);
  });

  it('is all there from the keyboard: Enter takes the match, the arrows go on, Escape changes nothing', async () => {
    const { user, onReplace } = mount();
    await openPencil(user);
    await user.keyboard('{Enter}'); // nothing typed, nothing chosen
    expect(screen.getByTestId('quick-tag-menu')).toBeTruthy();
    await user.keyboard('pri{Enter}');
    await closed();
    await openPencil(user);
    await user.keyboard('pri{ArrowDown}{Enter}');
    await closed();
    await openPencil(user);
    await user.keyboard('pri{Escape}');
    await closed();
    expect(onReplace.mock.calls).toEqual([
      [REFUNDS, 'sales.pricing'],
      [REFUNDS, `${REFUNDS}.pri`],
    ]);
  });

  it('waits for a slow answer without a second one, and stays open with the reason when it fails', async () => {
    let fail!: (e: Error) => void;
    const onReplace = vi.fn(() => new Promise((_done, reject) => (fail = reject)));
    const { user } = mount([REFUNDS, 'support.shipping'], { onReplace });
    await openPencil(user);
    await user.click(screen.getByTestId('quick-tag-tag-support.shipping')); // already on it
    expect(onReplace).not.toHaveBeenCalled();
    await user.click(screen.getByTestId('quick-tag-tag-support.billing'));
    await user.click(screen.getByTestId('quick-tag-tag-support'));
    expect(onReplace).toHaveBeenCalledTimes(1);
    fail(new Error('The file is read only.'));
    expect((await screen.findByRole('alert')).textContent).toContain('The file is read only.');
    await user.click(screen.getByTestId('quick-tag-tag-support'));
    expect(onReplace).toHaveBeenCalledTimes(2);
  });

  it('adds with the +, or right where the thing is when it has no tag', async () => {
    const first = mount();
    await first.user.click(screen.getByTestId('tag-add'));
    await first.user.click(await screen.findByTestId('quick-tag-tag-sales'));
    await closed();
    expect(first.onAdd.mock.calls).toEqual([['sales']]);
    cleanup();
    const { user, onAdd } = mount([], { openWhenEmpty: true });
    await user.click(await screen.findByTestId('quick-tag-tag-support'));
    expect(onAdd.mock.calls).toEqual([['support']]);
  });
});

describe('in the text of a document', () => {
  /** The menu at a place in the text; `press` is a key in the document. */
  function at(more: Partial<Parameters<typeof QuickTagAt>[0]>) {
    const keys: TypedTag['keys'] = { current: null };
    const onPick = vi.fn();
    const anchor = { getBoundingClientRect: () => new DOMRect(), contextElement: document.body };
    const menu = (typed?: string, now: typeof more = {}) => (
      <QueryClientProvider client={client}>
        <QuickTagAt
          {...{ anchor, onPick, onClose: vi.fn(), project: 'p1', ...more, ...now }}
          typed={typed ? { text: typed, keys } : undefined}
        />
      </QueryClientProvider>
    );
    const client = new QueryClient();
    const { rerender } = render(menu());
    const press = (key: string) => {
      let taken = false;
      act(() => void (taken = keys.current!(new KeyboardEvent('keydown', { key }))));
      return taken;
    };
    const show = (now: typeof more) => rerender(menu(undefined, now));
    return { onPick, press, show, type: (typed: string) => rerender(menu(typed)) };
  }

  it('takes the keys of what is typed there: Enter only for a tag that exists, a new one only by an arrow', async () => {
    const { onPick, press, type } = at({});
    type('pri');
    await screen.findByTestId('quick-tag-tag-sales.pricing');
    expect(screen.queryByTestId('quick-tag-field')).toBeNull();
    expect(press('Enter')).toBe(true);
    await waitFor(() => expect(onPick.mock.calls).toEqual([['sales.pricing']]));
    type('policy');
    expect(press('Enter')).toBe(false); // the document's: a new line
    expect(api.define).not.toHaveBeenCalled();
    press('ArrowDown');
    expect(press('Enter')).toBe(true);
    await waitFor(() => expect(onPick).toHaveBeenLastCalledWith('policy'));
    expect(api.define.mock.calls).toEqual([['policy', undefined, 'p1']]);
  });

  it('makes a level nobody made when it is picked: until then it is only a name, which in a text is no tag', async () => {
    const { onPick } = at({ usable: new Set(['sales.pricing']) });
    await userEvent.setup().click(await screen.findByTestId('quick-tag-tag-sales'));
    await waitFor(() => expect(onPick.mock.calls).toEqual([['sales']]));
    expect(api.define.mock.calls).toEqual([['sales', undefined, 'p1']]);
  });

  it('starts with the words that were selected, and one key shows all the tags again', async () => {
    const { show } = at({ startWith: 'Shipping', usable: null });
    const user = userEvent.setup();
    await act(async () => {});
    expect(screen.queryByRole('option')).toBeNull(); // it is not known yet what a page has the name of
    show({ usable: new Set(['support.shipping', REFUNDS]) });
    await screen.findByTestId('quick-tag-tag-support.shipping');
    await user.keyboard('{Backspace}');
    expect(screen.getByTestId<HTMLInputElement>('quick-tag-field').value).toBe('');
    expect(screen.getByTestId(`quick-tag-tag-${REFUNDS}`)).toBeTruthy();
    expect(screen.queryByTestId('quick-tag-tag-sales.pricing')).toBeNull(); // a page has its name
  });

  it('leaves out the tags for messages; the same name can still be made', async () => {
    api.tree.mockResolvedValue([...TREE, node('jira', { stream_inbox: true, count: 9 })]);
    const { type } = at({ noMessageTags: true });
    await screen.findByTestId('quick-tag-tag-support');
    expect(screen.queryByTestId('quick-tag-tag-jira')).toBeNull();
    type('jira');
    expect(await screen.findByTestId('quick-tag-new-jira')).toBeTruthy();
  });
});

it('finds things by the tags of all projects, and makes none', async () => {
  const everywhere = vi.spyOn(Tag, 'everywhere').mockResolvedValue(TREE);
  const onPick = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <QuickTagMenu everywhere others={['support']} onPick={onPick} trigger={<button>Filter</button>} />
    </QueryClientProvider>,
  );
  expect(everywhere).not.toHaveBeenCalled(); // read when it opens
  const user = userEvent.setup();
  await user.click(screen.getByText('Filter'));
  await screen.findByTestId('quick-tag-tag-sales.pricing');
  await user.keyboard('policy{Enter}');
  expect(screen.getByText('No matching tags')).toBeTruthy();
  await user.keyboard('{Control>}a{/Control}pri{Enter}');
  await closed();
  expect(onPick.mock.calls).toEqual([['sales.pricing']]);
  expect(api.define).not.toHaveBeenCalled();
  expect(api.tree).not.toHaveBeenCalled();
});

describe('the tag itself', () => {
  const openForm = async (user: ReturnType<typeof userEvent.setup>) => {
    await openPencil(user);
    await user.click(await screen.findByTestId('quick-tag-edit'));
  };
  const answer = (failed: TagRename['failed'] = []): TagRename => ({
    name: 'support.billing.returns',
    was: REFUNDS,
    changed: 14,
    failed,
  });

  it('changes what it says, and says nothing of a rename until the name is another one', async () => {
    const rename = vi.spyOn(Tag, 'rename');
    const { user, onRenamed } = mount();
    await openForm(user);
    expect(screen.queryByLabelText('Title')).toBeNull();
    expect(screen.queryByLabelText('Description')).toBeNull();
    await user.selectOptions(screen.getByTestId('tag-status'), 'proposed');
    expect(api.usage).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await closed();
    expect(api.edit).toHaveBeenCalledWith(
      REFUNDS,
      { title: 'Refunds', description: null, color: null, icon_key: null, status: 'proposed' },
      'p1',
    );
    expect(rename).not.toHaveBeenCalled();
    expect(onRenamed).not.toHaveBeenCalled();
  });

  it('renames it: what is unsaved first, then everywhere, then the rest of the form', async () => {
    const steps: string[] = [];
    vi.spyOn(Tag, 'rename').mockImplementation(
      (was, to) => (steps.push(`rename ${was} ${to}`), Promise.resolve(answer())),
    );
    api.edit.mockImplementation((name) => (steps.push(`edit ${name}`), Promise.resolve({} as never)));
    const { user, onRenamed } = mount([REFUNDS], { beforeRename: () => Promise.resolve(steps.push('save')) });
    await openForm(user);
    const name = screen.getByTestId('tag-edit-name');
    await user.clear(name);
    expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Save' }).disabled).toBe(true);
    await user.type(name, 'Returns');
    expect((await screen.findByTestId('tag-edit-places')).textContent).toBe('Renames it in 14 places');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await closed();
    expect(steps).toEqual(['save', `rename ${REFUNDS} support.billing.returns`, 'edit support.billing.returns']);
    expect(onRenamed).toHaveBeenCalledWith(REFUNDS, 'support.billing.returns');
  });

  it('names a file it could not change, and the next Save finishes it', async () => {
    const rename = vi
      .spyOn(Tag, 'rename')
      .mockResolvedValueOnce(answer([{ path: 'docs/a.md', reason: 'read only' }]))
      .mockResolvedValueOnce(answer());
    const { user } = mount();
    await openForm(user);
    await user.type(screen.getByTestId('tag-edit-name'), 's{Enter}');
    expect((await screen.findByRole('alert')).textContent).toContain('docs/a.md: read only');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await closed();
    expect(rename.mock.calls[1]).toEqual(rename.mock.calls[0]);
  });

  it('is saved under its whole name from the view of all projects, where its project is left out', async () => {
    const properties = { entity_id: 't1', full: `--acme--.${REFUNDS}`, title: 'Refunds' };
    const { tags } = indexTags({ nodes: [{ id: REFUNDS, type: 'tag', properties }], edges: [] } as never);
    render(
      <QueryClientProvider client={new QueryClient()}>
        <TagCard tag={tags.get(REFUNDS)!} type="tag" />
      </QueryClientProvider>,
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Edit' }));
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.edit.mock.calls[0]?.[0]).toBe(`--acme--.${REFUNDS}`));
  });

  it('goes back to the tags on Cancel and on Escape, and has no pencil for a tag that is not to be changed', async () => {
    const { user } = mount();
    await openForm(user);
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    await user.click(await screen.findByTestId('quick-tag-edit'));
    await user.keyboard('{Escape}');
    expect(await screen.findByTestId('quick-tag-field')).toBeTruthy();
    expect(api.edit).not.toHaveBeenCalled();
    cleanup();
    api.tree.mockResolvedValue([node('agent.done', { system: true, count: 1 }), node('team', { status: 'agreed' })]);
    const second = mount(['agent.done', 'team']);
    for (const name of ['agent.done', 'team']) {
      await openPencil(second.user, name);
      await waitFor(() => expect(screen.getByTestId(`quick-tag-tag-${name}`).querySelector('.italic')).toBeNull()); // read
      expect(screen.queryByTestId('quick-tag-edit')).toBeNull();
      await second.user.keyboard('{Escape}');
      await closed();
    }
  });
});
