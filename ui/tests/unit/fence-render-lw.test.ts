// The lw (langware) cards: ```statements and ```test_debug fences (docs/lw.md).
import { afterEach, describe, expect, it, vi } from 'vitest';
import { indexBlocks, type PlacedBlock } from '@src/components/tags/block-index';
import { NO_HOST_SERVICES } from '@src/components/milkdown-editor/plugins/fence-render/host-services';
import { getFenceRenderer } from '@src/components/milkdown-editor/plugins/fence-render/registry';
import { keepFocus } from '@src/components/milkdown-editor/plugins/fence-render/renderers/dom';
import { lwChrome, renderLwCard, renderTestDebugCard } from '@src/components/milkdown-editor/plugins/fence-render/renderers/lw';
import { parseLwBlock, type LwBlockKind } from '@src/components/milkdown-editor/plugins/fence-render/renderers/lw-schema';

const STATEMENTS = `tag: machine_access.remote_control
depends_on:
  - machine_access.connected_machine
  - machine_access.privileged_access
statements:
  - text: Remote control is flow connect with a node created locked.
    basis: stated
    issues:
      - Remote control uses only the first half of flow connect.
      - No node carries a "locked" setting.
    about:
      - flow_sdk/core/compute/hub_node.py:46
  - text: A machine may protect its privileged access with a device passkey.
    basis: proven
`;

const WITH_REQUIREMENTS = `${STATEMENTS}requirements:
  - text: Remote control runs the whole flow connect path.
  - text: The machine is the authority for "locked".
`;

function render(
  kind: LwBlockKind,
  source: string,
  overrides: {
    root?: string | null;
    previewFile?: (path: string, options?: { line?: number }) => void;
    view?: string;
    editable?: boolean;
    commit?: (next: string) => void;
    openTag?: (tag: string) => void;
    askChat?: (prompt: string) => Promise<void>;
  } = {},
): HTMLElement {
  const host = document.createElement('div');
  renderLwCard(kind, source, host, {
    theme: 'dark',
    blockId: 'b1',
    editable: overrides.editable ?? false,
    host: {
      openFile: () => {},
      previewFile: overrides.previewFile ?? (() => {}),
      documentProjectRoot: () => ('root' in overrides ? overrides.root! : '/repo'),
      projectRootById: () => null,
      openTag: overrides.openTag,
      askChat: overrides.askChat,
    },
    commit: (next) => {
      overrides.commit?.(next);
      return true;
    },
    view: overrides.view,
  });
  return host;
}

const texts = (host: HTMLElement, testId: string) =>
  [...host.querySelectorAll(`[data-testid="${testId}"]`)].map((node) => node.textContent);

// Every file of the tier shares one document: a card left in it is found by the next file's queries.
afterEach(() => document.body.replaceChildren());

describe('a statements card', () => {
  it('shows what it depends on and one row per statement: the sentence and its basis, nothing else', () => {
    const host = render('statements', STATEMENTS);
    expect(texts(host, 'lw-depends-on')).toEqual(['machine_access.connected_machine', 'machine_access.privileged_access']);
    // Each statement carries its number in the block, then its sentence and its basis.
    expect(texts(host, 'lw-statement')).toEqual([
      '1Remote control is flow connect with a node created locked.stated',
      '2A machine may protect its privileged access with a device passkey.proven',
    ]);
    // The tag is the tab row's (`chrome`); issues and files have tabs of their own.
    for (const gone of ['lw-tag', 'lw-verdict', 'lw-issue', 'lw-file']) {
      expect(host.querySelector(`[data-testid="${gone}"]`)).toBeNull();
    }
  });

  it('opens the tag browser from a tag it depends on; where there is none the tag is a label', () => {
    const openTag = vi.fn();
    const chip = (host: HTMLElement) => host.querySelector<HTMLElement>('[data-testid="lw-depends-on"]')!;
    chip(render('statements', STATEMENTS, { openTag })).click();
    expect(openTag).toHaveBeenCalledWith('machine_access.connected_machine');
    expect(chip(render('statements', STATEMENTS)).tagName).toBe('SPAN');
  });

  describe('beside the other blocks of its project', () => {
    const SELF = 'machine_access.remote_control';
    const placed = (tag: string, depends_on: string[] = []): PlacedBlock => ({
      doc_id: tag,
      doc_title: 'Doc',
      block: { tag, depends_on, statements: [{ text: 'A rule.' }] },
    });
    const PROJECT = [
      placed('machine_access.privileged_access'),
      placed(SELF, ['machine_access.privileged_access']),
      placed('sessions.live', [SELF]),
    ];
    const MISSING = ['machine_access.connected_machine'];

    /** The card in a host that knows the project's blocks. `read` is the host reading them anew. */
    function linked(options: { editable?: boolean; blocks?: PlacedBlock[] | null; source?: string } = {}) {
      const host = document.body.appendChild(document.createElement('div'));
      const [open, openTag, pick, commit] = [vi.fn(), vi.fn(), vi.fn(), vi.fn((_next: string) => true)];
      let index = options.blocks === null ? undefined : indexBlocks(options.blocks ?? PROJECT, MISSING);
      let redraw = () => {};
      renderLwCard('statements', options.source ?? STATEMENTS, host, {
        theme: 'dark',
        blockId: 'b1',
        editable: options.editable ?? false,
        host: { ...NO_HOST_SERVICES, openTag, blocks: { index: () => index, watch: () => () => {}, open, pick } },
        commit,
        onBlocksChange: (next) => (redraw = next),
      });
      const get = (testId: string) => host.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
      const read = (blocks: PlacedBlock[]) => {
        index = indexBlocks(blocks, MISSING);
        redraw();
      };
      return { host, get, read, open, openTag, pick, commit };
    }

    it('shows what it depends on and what uses it, by short names that open the block browser', () => {
      const { host, get, open, openTag } = linked();
      expect(texts(host, 'lw-depends-on')).toEqual(['connected_machine · not found', 'privileged_access']);
      expect(texts(host, 'lw-used-by')).toEqual(['sessions.live']);
      get('lw-used-by')!.click();
      host.querySelectorAll<HTMLElement>('[data-testid="lw-depends-on"]')[1].click();
      get('lw-links-open')!.click();
      expect(open.mock.calls).toEqual([['sessions.live'], ['machine_access.privileged_access'], [SELF]]);

      // Only read: what leads nowhere says so and goes nowhere, and nothing changes a link.
      expect([get('lw-depends-on')!.tagName, get('lw-depends-on')!.title]).toEqual([
        'SPAN',
        'No statement has the tag machine_access.connected_machine',
      ]);
      expect(get('lw-link-add')).toBeNull();

      // Another project's tag is not looked up here: it opens the tag browser.
      const away = linked({ source: STATEMENTS.replace('machine_access.connected_machine', '--other--.x') });
      away.get('lw-depends-on')!.click();
      expect(away.openTag).toHaveBeenCalledWith('--other--.x');
    });

    it('has no row when a block that is only read has no links, and says nothing is missing before they are read', () => {
      const alone = 'tag: a.b\nstatements:\n  - text: x\n';
      expect(linked({ source: alone }).get('lw-links')).toBeNull();
      expect(linked({ source: alone, editable: true }).get('lw-link-add')).not.toBeNull();
      expect(texts(linked({ blocks: null }).host, 'lw-depends-on')).toEqual(['connected_machine', 'privileged_access']);
    });

    it('adds the block picked from the list, takes one off, and puts another in the place of a missing one', () => {
      const { host, get, pick, commit } = linked({ editable: true });
      const chosen = ['machine_access.connected_machine', 'machine_access.privileged_access'];
      get('lw-link-add')!.click();
      expect(pick.mock.calls[0].slice(0, 3)).toEqual([get('lw-link-add'), SELF, chosen]);
      pick.mock.calls[0][3]('sessions.live');
      expect(commit.mock.lastCall![0]).toContain('privileged_access\n  - sessions.live\nstatements:');
      expect(document.activeElement).toBe(host.querySelectorAll('[data-testid="lw-depends-on"]')[2]); // on the new one

      get('lw-link-off-machine_access.privileged_access')!.click();
      expect(commit.mock.lastCall![0]).not.toContain('privileged_access\n');

      get('lw-depends-on')!.click(); // the missing one
      pick.mock.calls[1][3]('machine_access.grant');
      expect(commit.mock.lastCall![0]).toContain('depends_on:\n  - machine_access.grant\n  - sessions.live\n');
      expect(texts(host, 'lw-depends-on')).toEqual(['grant', 'sessions.live']);
    });

    it('redraws the links alone when the blocks are read anew: a sentence being typed stays', () => {
      const { host, get, read } = linked({ editable: true });
      const sentence = get('lw-statement-text-0')!;
      sentence.focus();
      sentence.textContent = 'Half a sen';
      const add = get('lw-link-add');
      read(PROJECT);
      expect(get('lw-link-add')).toBe(add); // nothing new: an open list keeps its button

      read([...PROJECT, placed('machine_access.connected_machine', [SELF])]);
      expect(texts(host, 'lw-used-by')).toEqual(['connected_machine', 'sessions.live']);
      expect(document.activeElement).toBe(sentence);
      expect(sentence.textContent).toBe('Half a sen');
    });
  });

  it('names its tag, and an Issues and a References tab with their counts', () => {
    expect(lwChrome('statements', STATEMENTS)).toEqual({
      tag: 'machine_access.remote_control',
      views: [
        { id: 'issues', label: 'Issues', count: 2, tone: 'warn' },
        { id: 'references', label: 'References', count: 1 },
      ],
    });
  });

  it('has no Issues tab with no issues, and no References tab with no files', () => {
    expect(lwChrome('statements', 'tag: a.b\nstatements:\n  - text: x\n')).toEqual({ tag: 'a.b', views: [] });
    expect(lwChrome('statements', WITH_REQUIREMENTS).views!.at(-1)).toEqual({ id: 'requirements', label: 'Requirements', count: 2 });
  });

  it('lists on the Issues tab each violated statement with its issues', () => {
    const host = render('statements', STATEMENTS, { view: 'issues' });
    expect(texts(host, 'lw-issues-of')).toHaveLength(1);
    expect(texts(host, 'lw-number')).toEqual(['1']); // the statement's number, as on the Statements tab
    expect(host.querySelector('[data-testid="lw-issues-of"] .lw-card-text')!.textContent).toBe(
      'Remote control is flow connect with a node created locked.',
    );
    expect(texts(host, 'lw-verdict')).toEqual(['2 issues']);
    expect(texts(host, 'lw-issue')).toEqual([
      'Remote control uses only the first half of flow connect.',
      'No node carries a "locked" setting.',
    ]);
  });

  it('has the chat analyze the issues, once per click; no button where there is no chat, or on another tab', async () => {
    let done = () => {};
    const askChat = vi.fn((_prompt: string) => new Promise<void>((resolve) => (done = resolve)));
    const button = (host: HTMLElement) => host.querySelector<HTMLButtonElement>('[data-testid="lw-analyze"]');
    const analyze = button(render('statements', STATEMENTS, { view: 'issues', askChat }))!;
    expect(analyze.textContent).toBe('Analyze');
    analyze.click();
    analyze.click();
    expect(askChat).toHaveBeenCalledTimes(1);
    expect(askChat.mock.calls[0][0]).toContain('statements block `machine_access.remote_control`');
    done();
    await vi.waitFor(() => expect(analyze.disabled).toBe(false));

    expect(button(render('statements', STATEMENTS, { view: 'issues' }))).toBeNull();
    expect(button(render('statements', STATEMENTS, { askChat }))).toBeNull();
  });

  it('draws a file location inside an issue as a chip: the file name, the whole path on hover, a click opens it', () => {
    const previewFile = vi.fn();
    const source = `tag: a.b
statements:
  - text: x
    issues:
      - flow_sdk/server/routes/remote_control.py:214 registers the node; only flow_sdk/cli/commands/connect_cmd.py runs e.g. the worker.
`;
    const host = render('statements', source, { view: 'issues', previewFile });
    const chips = [...host.querySelectorAll<HTMLButtonElement>('[data-testid="lw-location"]')];
    expect(chips.map((chip) => [chip.textContent, chip.title])).toEqual([
      ['remote_control.py:214', 'flow_sdk/server/routes/remote_control.py:214'],
      ['connect_cmd.py', 'flow_sdk/cli/commands/connect_cmd.py'],
    ]);
    expect(texts(host, 'lw-issue')).toEqual(['remote_control.py:214 registers the node; only connect_cmd.py runs e.g. the worker.']);
    chips[0].click();
    expect(previewFile).toHaveBeenCalledWith('/repo/flow_sdk/server/routes/remote_control.py', { line: 214 });
  });

  it('lists on the References tab the files of each statement, and opens one at its line', () => {
    const previewFile = vi.fn();
    const host = render('statements', STATEMENTS, { view: 'references', previewFile });
    expect(texts(host, 'lw-references-of')).toHaveLength(1);
    const chip = host.querySelector<HTMLButtonElement>('[data-testid="lw-file"]')!;
    expect(chip.textContent).toBe('flow_sdk/core/compute/hub_node.py:46');
    chip.click();
    expect(previewFile).toHaveBeenCalledWith('/repo/flow_sdk/core/compute/hub_node.py', { line: 46 });
  });

  it('keeps the file chip, disabled with the reason, when the doc has no project', () => {
    const chip = render('statements', STATEMENTS, { root: null, view: 'references' }).querySelector<HTMLButtonElement>(
      '[data-testid="lw-file"]',
    )!;
    expect(chip.disabled).toBe(true);
    expect(chip.title).not.toBe('');
  });

  it('writes a sentence typed in an editable doc into the block, and nothing else', () => {
    const commit = vi.fn();
    const host = render('statements', STATEMENTS, { editable: true, commit });
    const field = host.querySelector<HTMLElement>('[data-testid="lw-statement-text-0"]')!;
    expect(field.getAttribute('contenteditable')).toBe('plaintext-only');
    field.textContent = 'Remote control is flow connect with a node created unlocked.';
    field.dispatchEvent(new FocusEvent('blur'));
    expect(commit).toHaveBeenCalledTimes(1);
    expect(commit.mock.calls[0][0]).toBe(
      STATEMENTS.replace('with a node created locked.', 'with a node created unlocked.'),
    );
    // The card redrew from the new source, so the next edit starts from it.
    expect(host.querySelector('[data-testid="lw-statement-text-0"]')!.textContent).toContain('unlocked');
  });

  it('takes a statement of several lines: Enter is a new line, Cmd+Enter keeps the change', () => {
    const commit = vi.fn();
    const host = render('statements', STATEMENTS, { editable: true, commit });
    const field = host.querySelector<HTMLElement>('[data-testid="lw-statement-text-0"]')!;
    const enter = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
    field.dispatchEvent(enter);
    expect(enter.defaultPrevented).toBe(false);
    field.textContent = 'Remote control is flow connect.\nThe node is created locked.';
    const keep = new KeyboardEvent('keydown', { key: 'Enter', metaKey: true, bubbles: true, cancelable: true });
    field.dispatchEvent(keep);
    field.dispatchEvent(new FocusEvent('blur')); // jsdom does not blur an element that never had focus
    expect(keep.defaultPrevented).toBe(true);
    expect(parseLwBlock('statements', commit.mock.calls[0][0]).statements[0].text).toBe(
      'Remote control is flow connect.\nThe node is created locked.',
    );
  });

  it('keeps select-all inside the field being edited', () => {
    const host = render('statements', STATEMENTS, { editable: true });
    document.body.appendChild(host);
    const field = host.querySelector<HTMLElement>('[data-testid="lw-statement-text-0"]')!;
    const key = new KeyboardEvent('keydown', { key: 'a', metaKey: true, bubbles: true, cancelable: true });
    field.dispatchEvent(key);
    expect(key.defaultPrevented).toBe(true);
    expect(document.getSelection()!.toString()).toBe('Remote control is flow connect with a node created locked.');
    host.remove();
  });

  it('changes a statement\'s basis from its badge, only in an editable card', () => {
    const commit = vi.fn();
    const host = render('statements', STATEMENTS, { editable: true, commit });
    const pick = () => host.querySelectorAll<HTMLSelectElement>('[data-testid="lw-basis"]')[1];
    pick().value = 'proposed';
    pick().dispatchEvent(new Event('change'));
    expect(parseLwBlock('statements', commit.mock.calls[0][0]).statements.map((s) => s.basis)).toEqual(['stated', 'proposed']);
    expect(pick().dataset.basis).toBe('proposed');
    expect(render('statements', STATEMENTS).querySelector('select')).toBeNull();
  });

  it('shows a proposed statement as stated once its sentence is edited', () => {
    const commit = vi.fn();
    const host = render('statements', STATEMENTS.replace('basis: stated', 'basis: proposed'), { editable: true, commit });
    const badge = host.querySelector<HTMLSelectElement>('[data-testid="lw-basis"]')!;
    const field = host.querySelector<HTMLElement>('[data-testid="lw-statement-text-0"]')!;
    field.textContent = 'In my words.';
    field.dispatchEvent(new FocusEvent('blur'));
    expect(parseLwBlock('statements', commit.mock.calls[0][0]).statements[0]).toMatchObject({ text: 'In my words.', basis: 'stated' });
    expect(host.querySelector('[data-testid="lw-basis"]')).toBe(badge); // the card is not drawn anew
    expect([badge.value, badge.dataset.basis]).toEqual(['stated', 'stated']);
  });

  it('adds a statement from the row at the end, ready to be typed over', () => {
    const commit = vi.fn();
    const host = render('statements', STATEMENTS, { editable: true, commit });
    document.body.appendChild(host);
    host.querySelector<HTMLButtonElement>('[data-testid="lw-statement-add"]')!.click();
    expect(parseLwBlock('statements', commit.mock.calls[0][0]).statements.map((s) => [s.text, s.basis])[2]).toEqual([
      'New statement',
      'stated',
    ]);
    expect(texts(host, 'lw-number')).toEqual(['1', '2', '3']);
    expect(document.activeElement).toBe(host.querySelector('[data-testid="lw-statement-text-2"]'));
    expect(document.getSelection()!.toString()).toBe('New statement');
    host.remove();
  });

  it.each([0, 1, 2])('adds a statement on line %i of the list, ready to be typed over', (at) => {
    const commit = vi.fn();
    const host = render('statements', STATEMENTS, { editable: true, commit });
    document.body.appendChild(host);
    expect(host.querySelectorAll('[data-testid^="lw-statement-insert-"]')).toHaveLength(3);
    host.querySelector<HTMLButtonElement>(`[data-testid="lw-statement-insert-${at}"]`)!.click();
    const added = parseLwBlock('statements', commit.mock.calls[0][0]).statements.map((s) => s.text);
    expect([added.length, added.indexOf('New statement')]).toEqual([3, at]);
    expect(document.activeElement).toBe(host.querySelector(`[data-testid="lw-statement-text-${at}"]`));
    host.remove();
  });

  it('deletes a statement from its row, but never the last one', () => {
    const commit = vi.fn();
    const host = render('statements', STATEMENTS, { editable: true, commit });
    host.querySelector<HTMLButtonElement>('[data-testid="lw-statement-delete-0"]')!.click();
    expect(parseLwBlock('statements', commit.mock.calls[0][0]).statements.map((s) => s.text)).toEqual([
      'A machine may protect its privileged access with a device passkey.',
    ]);
    // One statement left on the card: nothing to delete it with.
    expect(host.querySelector('[data-testid^="lw-statement-delete-"]')).toBeNull();
  });

  it('refuses an edit that would leave the block unreadable', () => {
    const commit = vi.fn();
    const anchored = 'tag: a\nstatements:\n  - text: &words One.\n  - text: *words\n';
    const host = render('statements', anchored, { editable: true, commit });
    host.querySelector<HTMLButtonElement>('[data-testid="lw-statement-delete-0"]')!.click();
    expect(commit).not.toHaveBeenCalled();
    expect(texts(host, 'lw-statement')).toHaveLength(2);
  });

  it('offers neither in a read-only doc', () => {
    const host = render('statements', STATEMENTS);
    expect(host.querySelector('[data-testid="lw-statement-add"]')).toBeNull();
    expect(host.querySelector('[data-testid^="lw-statement-delete-"]')).toBeNull();
    expect(host.querySelector('[data-testid^="lw-statement-insert-"]')).toBeNull();
  });

  it('draws the sentence as plain text in a read-only doc', () => {
    const field = render('statements', STATEMENTS).querySelector('[data-testid="lw-statement-text-0"]')!;
    expect(field.hasAttribute('contenteditable')).toBe(false);
  });

  it('shows text as text, never as markup', () => {
    const host = render('statements', 'tag: a\nstatements:\n  - text: "<img src=x onerror=alert(1)> is text"\n');
    expect(host.querySelector('img')).toBeNull();
    expect(texts(host, 'lw-statement')[0]).toContain('<img src=x onerror=alert(1)> is text');
  });

  describe('markdown in a sentence', () => {
    const SOURCE = 'tag: a\nstatements:\n  - text: "The **id** is a *uuid*, see `a*b*c` and docs/**/*.md"\n';
    const RAW = 'The **id** is a *uuid*, see `a*b*c` and docs/**/*.md';
    const READ = 'The <strong>id</strong> is a <em>uuid</em>, see <code>a*b*c</code> and docs/**/*.md';
    /** What is on screen: the hidden marks left out. */
    const seen = (field: HTMLElement) => {
      const copy = field.cloneNode(true) as HTMLElement;
      copy.querySelectorAll('[hidden]').forEach((mark) => mark.remove());
      return copy.innerHTML;
    };
    const field = (editable: boolean, commit?: (next: string) => void) => {
      const host = document.body.appendChild(render('statements', SOURCE, { editable, commit }));
      return host.querySelector<HTMLElement>('[data-testid="lw-statement-text-0"]')!;
    };

    it('is formatted while read, and is the raw text while edited', () => {
      expect(seen(field(false))).toBe(READ);
      const commit = vi.fn();
      const text = field(true, commit);
      expect([seen(text), text.textContent]).toEqual([READ, RAW]);
      text.focus();
      expect(text.innerHTML).toBe(RAW);
      text.blur();
      expect(seen(text)).toBe(READ);
      expect(commit).not.toHaveBeenCalled();

      text.focus();
      text.textContent = 'The `id`';
      text.blur();
      expect(commit.mock.calls[0][0]).toBe('tag: a\nstatements:\n  - text: "The `id`"\n');
      expect(seen(text)).toBe('The <code>id</code>');
    });

    it('becomes raw when the mouse is released, on the word that was clicked; a double click selects that word', () => {
      const text = field(true);
      text.dispatchEvent(new MouseEvent('mousedown', { detail: 1 }));
      text.focus();
      expect(seen(text)).toBe(READ);
      document.getSelection()!.collapse(text.querySelector('em')!.firstChild, 2);
      document.dispatchEvent(new MouseEvent('mouseup'));
      const { anchorNode, anchorOffset } = document.getSelection()!;
      expect([text.innerHTML, anchorNode, anchorOffset]).toEqual([RAW, text.firstChild, RAW.indexOf('uuid') + 2]);
      text.dispatchEvent(new MouseEvent('mousedown', { detail: 2 }));
      expect(document.getSelection()!.toString()).toBe('uuid');
    });
  });

  it('refuses a block that does not match the schema', () => {
    expect(() => render('statements', 'tag: a\nstatements:\n  - id: S1\n    text: x\n')).toThrow(/statements\.0/);
  });
});

describe('the requirements of a statements block', () => {
  it('are listed on the Requirements tab', () => {
    const host = render('statements', WITH_REQUIREMENTS, { view: 'requirements' });
    expect(texts(host, 'lw-requirement')).toEqual([
      'Remote control runs the whole flow connect path.',
      'The machine is the authority for "locked".',
    ]);
    expect(host.querySelector('[data-testid="lw-statement"]')).toBeNull();
  });

  it('are no longer a block of their own', () => {
    expect(getFenceRenderer('requirements')).toBeUndefined();
  });
});

describe('registration', () => {
  it('draws a statements block as a document-width card', () => {
    expect(getFenceRenderer('statements')).toMatchObject({ layout: 'block', tabLabel: 'Statements' });
  });
});

const TEST_DEBUG = `tag: breadcrumb.test.agent_activity_readout.rules
depends_on:
  - breadcrumb.test.live_frame_identity.rules
sites:
  - rel_path: "ui/tests/unit/chat-activity-readout.test.tsx"
    line: 49
    note: "FAILING? read this tag's rules before editing"
  - rel_path: "ui/tests/unit/chat-activity-readout.test.tsx"
    line: 231
proven: "2026-08-13 · FLOWPAD-1980"
statements:
  - text: The activity line takes the process and nothing else.
    about: ["ui/src/components/chat/ChatActivityReadout.tsx"]
  - text: A frame stays on screen for at least 500 ms.
  - text: It renders nothing when the process is idle.
`;

describe('the exceptions of a statement', () => {
  const SOURCE = `tag: a
statements:
  - text: One.
    exceptions:
      - text: A may.
        why: Because.
        about: ["src/x.py:3"]
      - text: B may.
  - text: Two.
`;
  const find = <T extends HTMLElement>(host: HTMLElement, testId: string) => host.querySelector<T>(`[data-testid="${testId}"]`);
  const click = (host: HTMLElement, testId: string) => find(host, testId)!.click();
  const type = (host: HTMLElement, testId: string, value: string) => {
    const field = find<HTMLTextAreaElement>(host, testId)!;
    field.value = value;
    field.dispatchEvent(new Event('input'));
  };
  /** A card with the host's part played: what it writes becomes its source, `redraw` draws a source someone else wrote. */
  function card(source = SOURCE, editable = true) {
    const memory = new Map<string, unknown>();
    const state = { host: document.createElement('div'), source };
    const redraw = (next = state.source) => {
      state.source = next;
      state.host = document.createElement('div');
      renderLwCard('statements', next, state.host, {
        theme: 'dark',
        blockId: 'b1',
        editable,
        host: { openFile: () => {}, previewFile: () => {}, documentProjectRoot: () => '/repo', projectRootById: () => null },
        commit: (written) => {
          state.source = written;
          return true;
        },
        memory,
      });
    };
    redraw();
    return { state, redraw };
  }
  const exceptions = (source: string, at = 0) => parseLwBlock('statements', source).statements[at].exceptions;

  it('counts them on the row, and lists them under the sentence', () => {
    const { state } = card();
    expect(find(state.host, 'lw-exceptions-0')!.dataset.count).toBe('2');
    expect(find(state.host, 'lw-exceptions-1')!.dataset.count).toBeUndefined();
    click(state.host, 'lw-exceptions-0');
    expect(texts(state.host, 'lw-exception')).toEqual(['A may.Because.x.py:3', 'B may.']);
    click(state.host, 'lw-exceptions-0');
    expect(texts(state.host, 'lw-exception')).toEqual([]);
  });

  it('adds the first one from an empty form, edits it and deletes it', () => {
    const { state } = card();
    click(state.host, 'lw-exceptions-1');
    expect(find<HTMLButtonElement>(state.host, 'lw-exception-save-1-new')!.disabled).toBe(true);
    type(state.host, 'lw-exception-text-1-new', 'C may.\n');
    click(state.host, 'lw-exception-save-1-new');
    expect(exceptions(state.source, 1)).toEqual([{ text: 'C may.', about: [] }]);
    click(state.host, 'lw-exception-edit-1-0');
    type(state.host, 'lw-exception-about-1-0', '../out.py');
    click(state.host, 'lw-exception-save-1-0');
    expect(exceptions(state.source, 1)[0].about).toEqual([]);
    type(state.host, 'lw-exception-about-1-0', 'a.py\n b.py:2 ');
    click(state.host, 'lw-exception-save-1-0');
    expect(exceptions(state.source, 1)[0].about).toEqual(['a.py', 'b.py:2']);
    click(state.host, 'lw-exception-delete-1-0');
    expect(state.source).toBe(SOURCE);
  });

  it('keeps the list open and the typed text when the card is drawn again, on the statement it belongs to', () => {
    const { state, redraw } = card();
    click(state.host, 'lw-exceptions-0');
    click(state.host, 'lw-exception-edit-0-1');
    type(state.host, 'lw-exception-text-0-1', 'B may, at night.');
    // Someone else added a statement above, and an exception before this one.
    redraw(SOURCE.replace('  - text: One.', '  - text: Zero.\n  - text: One.').replace('      - text: B', '      - text: New.\n      - text: B'));
    expect(find<HTMLTextAreaElement>(state.host, 'lw-exception-text-1-2')!.value).toBe('B may, at night.');
    click(state.host, 'lw-exception-save-1-2');
    expect(exceptions(state.source, 1).map((e) => e.text)).toEqual(['A may.', 'New.', 'B may, at night.']);
  });

  it('keeps the caret and a half-typed sentence through a redraw, when rows moved', () => {
    const { state, redraw } = card();
    const pane = document.body.appendChild(document.createElement('div'));
    const swap = (source: string) => {
      const old = [...pane.children];
      redraw(source);
      keepFocus(pane, () => pane.replaceChildren(state.host));
      old.forEach((node) => node.remove());
    };
    swap(SOURCE);
    const field = find(state.host, 'lw-statement-text-1')!;
    field.focus();
    field.textContent = 'Two, and mo';
    document.getSelection()!.collapse(field.firstChild, 3);
    swap(SOURCE.replace('  - text: One.', '  - text: Zero.\n  - text: One.'));
    const moved = find(state.host, 'lw-statement-text-2')!;
    expect([document.activeElement, moved.textContent, document.getSelection()!.anchorOffset]).toEqual([moved, 'Two, and mo', 3]);
    expect(state.source).not.toContain('mo\n');

    // A press on a button ends the typing first: the sentence is written, and the button is still there to be clicked.
    const add = find(state.host, 'lw-exceptions-2')!;
    moved.blur();
    expect(state.source).toContain('  - text: Two, and mo\n');
    expect(add.isConnected).toBe(true);
    add.click();
    expect(document.activeElement).toBe(find(state.host, 'lw-exception-text-2-new'));
    swap(state.source.replace('  - text: Zero.\n', ''));
    expect(document.activeElement).toBe(find(state.host, 'lw-exception-text-1-new'));
    pane.remove();
  });

  it('says so when the exception being edited changed elsewhere, and adds it back when it is gone', () => {
    const { state, redraw } = card();
    click(state.host, 'lw-exceptions-0');
    click(state.host, 'lw-exception-edit-0-1');
    type(state.host, 'lw-exception-why-0-1', 'Mine.');
    redraw(SOURCE.replace('      - text: B may.\n', ''));
    expect(state.host.textContent).toContain('This changed elsewhere');
    click(state.host, 'lw-exception-save-0-new');
    expect(exceptions(state.source).map((e) => [e.text, e.why])).toEqual([['A may.', 'Because.'], ['B may.', 'Mine.']]);
  });

  it('only shows them in a read-only doc', () => {
    const { state } = card(SOURCE, false);
    expect(find(state.host, 'lw-exceptions-1')!.style.visibility).toBe('hidden');
    click(state.host, 'lw-exceptions-0');
    expect(texts(state.host, 'lw-exception')).toHaveLength(2);
    expect(state.host.querySelector('.lw-exc-btn, [data-testid^="lw-exception-add"]')).toBeNull();
  });
});

describe('a test-debug card', () => {
  const draw = (previewFile: (path: string, options?: { line?: number }) => void = () => {}) => {
    const host = document.createElement('div');
    renderTestDebugCard(TEST_DEBUG, host, {
      theme: 'dark',
      blockId: 'b1',
      editable: false,
      // No project root: the card draws what the block says and asks no index.
      host: { openFile: () => {}, previewFile, documentProjectRoot: () => null, projectRootById: () => null },
      commit: () => true,
    });
    return host;
  };

  it('shows the tag, when it was proven, what it depends on, the bound tests and the statements', () => {
    const host = draw();
    expect(texts(host, 'lw-tag')).toEqual(['breadcrumb.test.agent_activity_readout.rules']);
    expect(texts(host, 'lw-proven')).toEqual(['proven 2026-08-13 · FLOWPAD-1980']);
    expect(texts(host, 'lw-depends-on')).toEqual(['breadcrumb.test.live_frame_identity.rules']);
    expect(host.querySelector('[data-testid="lw-site-0"]')!.textContent).toBe('ui/tests/unit/chat-activity-readout.test.tsx:49');
    expect(host.querySelector('[data-testid="lw-site-1"]')!.textContent).toBe('ui/tests/unit/chat-activity-readout.test.tsx:231');
    expect(host.textContent).toContain("FAILING? read this tag's rules before editing");
    expect(texts(host, 'lw-statement')).toHaveLength(3);
    expect(texts(host, 'lw-verdict')).toEqual(['pass', 'pass', 'pass']);
    expect(texts(host, 'lw-file')).toEqual(['ui/src/components/chat/ChatActivityReadout.tsx']);
  });

  it('is registered with the tab label the doc shows', () => {
    expect(getFenceRenderer('test_debug')).toMatchObject({ tabLabel: 'Test debug', layout: 'block' });
  });
});
