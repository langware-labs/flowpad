import { describe, expect, it } from 'vitest';
import { Terminal as HeadlessTerminal } from '@xterm/headless';
import type { Terminal, ILink } from '@xterm/xterm';
import { TerminalLinkProvider, linkAtCell, selectionText } from '@src/components/terminal/interactive-terminal/terminal-links';
import { visualToLogical } from '@src/components/terminal/interactive-terminal/terminalConfig';
import { dockForDisplayTarget } from '@src/navigation/display-target-pointer';
import { DockPointer } from '@src/navigation/DockPointer';

describe('terminal links', () => {
  it('keeps each cell of an ASCII table its own link, never joining rows', async () => {
    const sep = '  +-----------+--------+--------+';
    const row = (k: string, v: string) => `  | ${k.padEnd(9)} | ${v.padEnd(6)} | ${v.padEnd(6)} |`;
    const rows = [sep, row('git/html', 'PASS'), row('git/skill', '·'), row('plain/md', '·'), sep];
    const terminal = new HeadlessTerminal({ cols: 140, rows: 8, allowProposedApi: true });
    try {
      await new Promise<void>((resolve) => terminal.write(rows.map((r, i) => `\x1b[${i + 1};1H${r}`).join(''), resolve));
      for (const [y, name] of [[2, 'git/html'], [3, 'git/skill'], [4, 'plain/md']] as const) {
        let links: ILink[] | undefined;
        new TerminalLinkProvider(terminal as unknown as Terminal, () => {}).provideLinks(y, (value) => { links = value; });
        expect(links?.map((link) => [link.text, link.range.start.y, link.range.end.y])).toEqual([[name, y, y]]);
      }
    } finally {
      terminal.dispose();
    }
  });

  it("links Claude Code's colored inline code path with spaces in its name as one file", async () => {
    // How Claude Code draws "saved to `docs/reports/Markdown card format standards.md`.": no backticks, fg 153.
    const terminal = new HeadlessTerminal({ cols: 120, rows: 4, allowProposedApi: true });
    try {
      await new Promise<void>((resolve) =>
        terminal.write('saved to \x1b[38;5;153mdocs/reports/Markdown card format standards.md\x1b[39m.', resolve),
      );
      let links: ILink[] | undefined;
      new TerminalLinkProvider(terminal as unknown as Terminal, () => {}).provideLinks(1, (value) => { links = value; });
      expect(links?.map((link) => link.text)).toEqual(['docs/reports/Markdown card format standards.md']);
    } finally {
      terminal.dispose();
    }
  });

  describe('a command a TUI word-wrapped at a space', () => {
    // Claude Code wraps `! gcloud ... --role=...` at a space, so the row stops short of the edge.
    const c = (text: string) => `\x1b[94m${text}\x1b[0m`;
    const command = (n: number) => `! gcloud projects add-iam-policy-binding p --member=user:eran@langware.ai --role=roles/r${n}`;
    const rows = [
      '1. Paste these:',
      ...[1, 2, 3].flatMap((n) => [c(command(n).slice(0, 73)), c(command(n).slice(74))]),
      '2. Say "a".',
    ];
    const withTerminal = async (run: (term: Terminal) => void) => {
      const terminal = new HeadlessTerminal({ cols: 80, rows: 10, allowProposedApi: true });
      try {
        await new Promise<void>((resolve) => terminal.write(rows.map((r, i) => `\x1b[${i + 1};1H${r}`).join(''), resolve));
        run(terminal as unknown as Terminal);
      } finally {
        terminal.dispose();
      }
    };
    const links = (term: Terminal, y: number) => {
      let found: ILink[] | undefined;
      new TerminalLinkProvider(term, () => {}).provideLinks(y, (value) => { found = value; });
      return (found ?? []).map((link) => link.text).filter((text) => text.startsWith('!'));
    };

    it('links the whole command from either row, and nothing past it', () =>
      withTerminal((term) => {
        expect(links(term, 2)).toEqual([command(1)]);
        expect(links(term, 3)).toEqual([command(1)]);
        expect(links(term, 4)).toEqual([command(2)]);
        expect(links(term, 8)).toEqual([]);
      }));

    it('copies each command as one line, the prose around it as drawn', () =>
      withTerminal((term) => {
        const all = { start: { x: 0, y: 0 }, end: { x: 80, y: 7 } };
        expect(selectionText(term, all)).toBe(['1. Paste these:', command(1), command(2), command(3), '2. Say "a".'].join('\n'));
      }));

    it('clips a copy that starts and ends mid-row', () =>
      withTerminal((term) => {
        expect(selectionText(term, { start: { x: 2, y: 1 }, end: { x: 10, y: 2 } })).toBe(
          `${command(1).slice(2, 73)} ${command(1).slice(74, 84)}`,
        );
      }));
  });

  it('copies a URL a TUI broke at the edge as one, and keeps an ASCII table\'s rows', async () => {
    const url = 'https://example.com/a/very/long/path?x=1';
    const terminal = new HeadlessTerminal({ cols: 29, rows: 8, allowProposedApi: true });
    try {
      const table = ['+----+----+', '| a  | b  |', '+----+----+'];
      await new Promise<void>((resolve) =>
        terminal.write(`\x1b[1;1H  ${url.slice(0, 27)}\x1b[2;1H  ${url.slice(27)}` + table.map((r, i) => `\x1b[${i + 3};1H${r}`).join(''), resolve),
      );
      const term = terminal as unknown as Terminal;
      expect(selectionText(term, { start: { x: 0, y: 0 }, end: { x: 29, y: 4 } })).toBe([`  ${url}`, ...table].join('\n'));
    } finally {
      terminal.dispose();
    }
  });

  it('finds the file reference or web URL under a buffer cell, without relying on hover', async () => {
    const terminal = new HeadlessTerminal({ cols: 80, rows: 5, allowProposedApi: true });
    try {
      await new Promise<void>((resolve) => terminal.write('see ui/a.ts:3 and https://example.com/x?y=1. ok', resolve));
      const term = terminal as unknown as Terminal;
      expect(linkAtCell(term, 5, 1)).toBe('ui/a.ts:3');
      expect(linkAtCell(term, 13, 1)).toBe('ui/a.ts:3');
      expect(linkAtCell(term, 19, 1)).toBe('https://example.com/x?y=1');
      expect(linkAtCell(term, 1, 1)).toBeNull();
      expect(linkAtCell(term, 15, 1)).toBeNull();
    } finally {
      terminal.dispose();
    }
  });

  it('links a path in a Claude Code reply whose prose has contractions on both sides of it', async () => {
    const terminal = new HeadlessTerminal({ cols: 120, rows: 5, allowProposedApi: true });
    try {
      const row = "⏺ I've written docs/navigation/navigation_medium.md with all 200 sentences. It isn't committed";
      await new Promise<void>((resolve) => terminal.write(row, resolve));
      expect(linkAtCell(terminal as unknown as Terminal, 20, 1)).toBe('docs/navigation/navigation_medium.md');
    } finally {
      terminal.dispose();
    }
  });

  it('maps wrapped paths after wide characters to actual terminal cells', async () => {
    const terminal = new HeadlessTerminal({ cols: 20, rows: 5, allowProposedApi: true });
    try {
      await new Promise<void>((resolve) => terminal.write('界 /tmp/long-directory/file.py:12:3', resolve));
      const provider = new TerminalLinkProvider(terminal as unknown as Terminal, () => {});
      let links: ILink[] | undefined;
      provider.provideLinks(2, (value) => { links = value; });
      expect(links?.[0].text).toBe('/tmp/long-directory/file.py:12:3');
      expect(links?.[0].range.start).toEqual({ x: 4, y: 1 });
      expect(links?.[0].range.end).toEqual({ x: 15, y: 2 });
    } finally {
      terminal.dispose();
    }
  });

  // What Claude Code writes at 40 cols: it fills each row from col 3 to the edge and
  // positions the cursor on the next row; no row is soft-wrapped. Its question dialog
  // prefixes every row with the box's left border instead of indentation.
  it.each([
    ['indented rest', '⏺ ', '  '],
    ['bordered box', '│ ', '│ '],
  ])('joins a URL a TUI broke across rows itself (full row, cursor move, %s)', async (_, first, rest) => {
    const url = 'http://localhost:9007/dock/shell/agentic_process-aeb31b55?scope-mode=project&viewMode=advanced';
    const terminal = new HeadlessTerminal({ cols: 40, rows: 6, allowProposedApi: true });
    try {
      const rows = [first + url.slice(0, 38), rest + url.slice(38, 76), rest + url.slice(76)];
      await new Promise<void>((resolve) => terminal.write(rows.map((row, i) => `\x1b[${i + 1};1H${row}`).join('') + '\x1b[5;1Hnext', resolve));
      expect(terminal.buffer.active.getLine(1)?.isWrapped).toBe(false);
      const term = terminal as unknown as Terminal;
      for (const y of [1, 2, 3]) {
        const provider = new TerminalLinkProvider(term, () => {});
        let links: ILink[] | undefined;
        provider.provideLinks(y, (value) => { links = value; });
        expect(links?.map((link) => link.text)).toEqual([url]);
        expect(links?.[0].range).toEqual({ start: { x: 3, y: 1 }, end: { x: 2 + url.length - 76, y: 3 } });
      }
      expect(linkAtCell(term, 10, 2)).toBe(url);
      // A row that stops short of the edge ends the line.
      expect(linkAtCell(term, 1, 5)).toBeNull();
    } finally {
      terminal.dispose();
    }
  });

  it('joins across the one blank margin cell Claude Code leaves when echoing the prompt', async () => {
    const url = 'https://example.com/a-long/path?with=query&and=more';
    const terminal = new HeadlessTerminal({ cols: 30, rows: 4, allowProposedApi: true });
    try {
      await new Promise<void>((resolve) => terminal.write(`\x1b[1;1H  ${url.slice(0, 27)}\x1b[2;1H  ${url.slice(27)}`, resolve));
      expect(linkAtCell(terminal as unknown as Terminal, 5, 2)).toBe(url);
    } finally {
      terminal.dispose();
    }
  });

  it('keeps a printed path its own link when the shell prompt below it no longer fits after the terminal narrows', async () => {
    const path = '/private/var/folders/t7/2q_q73bj7y740q9rd1j62tm40000gn/T/flowpad-links-UkDPIf/abs.txt';
    const terminal = new HeadlessTerminal({ cols: 111, rows: 6, allowProposedApi: true });
    try {
      // zsh: the output line, its end-of-line mark row (`%` + spaces, then CR), and the prompt drawn over it.
      const mark = '\x1b[1m\x1b[7m%\x1b[27m\x1b[1m\x1b[0m' + ' '.repeat(110) + '\r \r';
      await new Promise<void>((resolve) => terminal.write(`${path}\r\n${mark}\rshlom@MacBook-Pro-2 flowpad-links-UkDPIf % `, resolve));
      terminal.resize(100, 6);
      expect(linkAtCell(terminal as unknown as Terminal, 10, 1)).toBe(path);
    } finally {
      terminal.dispose();
    }
  });

  it('links a colored command whose spaces a TUI skipped, broken across rows by its word wrap', async () => {
    // Claude Code draws `` `! sh mark.sh inline` `` in its own color, moves the cursor over the
    // spaces instead of writing them, and wraps the sentence inside the command.
    const color = (s: string) => `\x1b[38;2;177;185;249m${s}\x1b[39m`;
    const terminal = new HeadlessTerminal({ cols: 80, rows: 4, allowProposedApi: true });
    try {
      const row1 = '  Then the recap: you run "! sh mark.sh quoted" in the prompt, or ';
      await new Promise<void>((resolve) =>
        terminal.write(`${row1}${color('!')}\x1b[1C${color('sh')}\x1b[1C${color('mark.sh')}\r\n  ${color('inline')}, and tell me.`, resolve),
      );
      const term = terminal as unknown as Terminal;
      expect(linkAtCell(term, row1.length + 1, 1)).toBe('! sh mark.sh inline');
      expect(linkAtCell(term, 4, 2)).toBe('! sh mark.sh inline');
    } finally {
      terminal.dispose();
    }
  });

  it('does not join a row that ends before the last column', async () => {
    const terminal = new HeadlessTerminal({ cols: 40, rows: 4, allowProposedApi: true });
    try {
      await new Promise<void>((resolve) => terminal.write('see https://example.com/a\r\n  b/c.ts:3', resolve));
      const term = terminal as unknown as Terminal;
      expect(linkAtCell(term, 6, 1)).toBe('https://example.com/a');
      expect(linkAtCell(term, 4, 2)).toBe('b/c.ts:3');
    } finally {
      terminal.dispose();
    }
  });

  /** Rows drawn the way a TUI draws them: each at its own cursor position, never soft-wrapped. */
  async function drawn(cols: number, rows: string[]): Promise<HeadlessTerminal> {
    const terminal = new HeadlessTerminal({ cols, rows: 8, allowProposedApi: true });
    await new Promise<void>((resolve) => terminal.write(rows.map((row, i) => `\x1b[${i + 1};1H${row}`).join(''), resolve));
    return terminal;
  }

  it('keeps the space of a path a TUI word-wrapped at a space in a folder name', async () => {
    const path = '/Users/alice/Flowpad workspace/ai-course/class-4-report.html';
    const first = `● The report is open in a new tab next to this session. The file is ${path.slice(0, 20)}`;
    const terminal = await drawn(first.length + 6, [first, `  ${path.slice(21)}.`, '', '✻ Worked for 8s']);
    try {
      expect(linkAtCell(terminal as unknown as Terminal, first.length - 3, 1)).toBe(path);
      expect(linkAtCell(terminal as unknown as Terminal, 10, 2)).toBe(path);
    } finally {
      terminal.dispose();
    }
  });

  it('joins a path a fullscreen TUI broke across rows after the terminal was narrowed', async () => {
    const path = '/private/tmp/claude-501/43be7b79-ac3c/scratchpad/memory_todo.md';
    const terminal = new HeadlessTerminal({ cols: 42, rows: 8, allowProposedApi: true });
    try {
      // The alternate screen keeps a row at its old length through a shrink; the edge is the terminal's width.
      await new Promise<void>((resolve) => terminal.write('\x1b[?1049h' + 'x'.repeat(42), resolve));
      terminal.resize(40, 8);
      const rows = ['  ' + path.slice(0, 38), '  ' + path.slice(38)];
      await new Promise<void>((resolve) => terminal.write('\x1b[2J' + rows.map((row, i) => `\x1b[${i + 1};1H${row}`).join(''), resolve));
      expect(terminal.buffer.active.getLine(0)?.length).toBe(42);
      expect(linkAtCell(terminal as unknown as Terminal, 10, 1)).toBe(path);
      expect(linkAtCell(terminal as unknown as Terminal, 4, 2)).toBe(path);
    } finally {
      terminal.dispose();
    }
  });

  it.each([
    ['a box with a right border too', (piece: string) => `│ ${piece} │`, 4],
    ['an ascii bar', (piece: string) => `| ${piece}`, 2],
    ['two blank cells before the edge', (piece: string) => `  ${piece}`, 4],
  ])('joins a URL broken across rows inside %s', async (_, frame, layout) => {
    const url = 'https://example.com/a-long/path/that/does-not/fit/in-two-rows?with=query&and=more#end';
    const room = 40 - layout;
    const terminal = await drawn(40, [frame(url.slice(0, room)), frame(url.slice(room, 2 * room)), frame(url.slice(2 * room))]);
    try {
      for (const y of [1, 2, 3]) expect(linkAtCell(terminal as unknown as Terminal, 3, y)).toBe(url);
    } finally {
      terminal.dispose();
    }
  });

  it.each([
    ['prose that ends at the edge, then a row starting with a path', ['  lorem ipsum dolor sit amet consectetur', '  src/app/main.ts is it'], 5, 2],
    ['a full-width rule above an indented path', ['─'.repeat(40), '  src/app/main.ts'], 5, 2],
  ])('keeps a row that merely happens to be full apart from the next: %s', async (_, rows, x, y) => {
    const terminal = await drawn(40, rows);
    try {
      expect(linkAtCell(terminal as unknown as Terminal, x, y)).toBe('src/app/main.ts');
    } finally {
      terminal.dispose();
    }
  });

  /** A path of exactly `length` characters. */
  const pathOf = (length: number, end = '.md') => `docs/navigation/${'x'.repeat(length - 16 - end.length)}${end}`;
  it.each([
    ['a word a sentence goes on with', pathOf(76), '', 'for details.'],
    ['a short one, after a file extension', pathOf(76), '', 'is the file'],
    ['the other script', pathOf(76), '', 'לפרטים נוספים'],
    ['a plain word, after a closing bracket', pathOf(75), ')', 'worked'],
    ['a capital, after a full stop', pathOf(75), '.', 'It worked'],
    ['a plain word, after a line position', pathOf(76, '.md:49'), '', 'worked'],
    ['a plain word, after an id', pathOf(76, '/96a2122d-8f4a-4e39-a6ad-55e372a8b82b'), '', 'worked'],
  ])('ends a long reference that stops exactly at the edge when the next row resumes the prose with %s', async (_, path, after, prose) => {
    const written = path + after;
    const terminal = await drawn(40, ['  ' + written.slice(0, 38), '  ' + written.slice(38), '  ' + prose]);
    try {
      expect(written).toHaveLength(76);
      for (const y of [1, 2]) expect(linkAtCell(terminal as unknown as Terminal, 5, y)).toBe(path);
      expect(linkAtCell(terminal as unknown as Terminal, 3, 3)).toBeNull();
    } finally {
      terminal.dispose();
    }
  });

  // A wrapper that stops short of the edge: its own wrap width, padding in a box, or a
  // right-hand column it keeps for a size, a timing or a count.
  describe('a path or URL broken short of the edge', () => {
    const cols = 80;
    const P = 'src/components/terminal/interactive-terminal/very-long-folder-name/another-level/terminal-links.ts';
    const U = 'https://github.com/langware-labs/flowpad/pull/1234/files#diff-abcdef0123456789abcdef';
    /** The link under a cell of a terminal showing `rows`, one per buffer row. */
    const linksIn = async (rows: string[], width = cols) => {
      const terminal = new HeadlessTerminal({ cols: width, rows: 6, allowProposedApi: true });
      await new Promise<void>((resolve) => terminal.write(rows.map((row, i) => `\x1b[${i + 1};1H${row}`).join(''), resolve));
      const at = (x: number, y: number) => linkAtCell(terminal as unknown as Terminal, x, y);
      return { at, dispose: () => terminal.dispose() };
    };
    const [p1, p2] = [P.slice(0, 60), P.slice(60)];
    const [t1, t2] = [P.slice(0, 50), P.slice(50)];
    const [u1, u2] = [U.slice(0, 55), U.slice(55)];
    it.each<[string, string[], string]>([
      ['a timing on the right', [`  ⎿ ${p1}`.padEnd(cols - 6) + '(2.3s)', `    ${p2}`], P],
      ['padding inside a box', [`│ ${p1}`.padEnd(cols - 1) + '│', `│ ${p2}`.padEnd(cols - 1) + '│'], P],
      ['a table cell', [`│ ${t1} │ ok`.padEnd(cols - 1) + '│', `│ ${t2}`.padEnd(55) + '│'.padEnd(cols - 56) + '│'], P],
      ['a wrap width under the terminal width', [`  ${t1}`, `  ${t2}`], P],
      ['a hanging list indent', [`  - ${u1}`, `    ${u2}`], U],
      ['counts on the right', [` ${u1}`.padEnd(cols - 8) + '| 12 ++-', `   ${u2}`], U],
      ['a right margin', [`  ${u1}`.padEnd(cols - 6), `  ${u2}`], U],
    ])('joins across %s', async (_, rows, want) => {
      const { at, dispose } = await linksIn(rows);
      try {
        expect(at(rows[0].indexOf(want.slice(0, 5)) + 2, 1)).toBe(want);
        expect(at(rows[1].indexOf(want.slice(-5)) + 2, 2)).toBe(want);
      } finally {
        dispose();
      }
    });

    // What Claude Code prints for a pasted image: the path broken ten cells early, its size on the right below.
    it.each([
      ['', '/scratchpad/e2e/fail-docker-html-1-mvdd6e48-sender.png', '(106.5KB)'],
      ['/s', 'cratchpad/e2e/fail-docker-chart-1-mvdd7izj-sender.png', '(105KB)'],
    ])('joins a Claude Code image attachment broken before its size (%s)', async (cut, rest, size) => {
      const dir = '/private/tmp/claude-501/-Users-shlom-Documents-dev-flowpad-oss/dc014c58-fb92-4421-b334-69321848cbf8';
      const width = 121;
      const { at, dispose } = await linksIn([`  › [image]${dir}${cut}`, `    ${rest}`.padEnd(width - size.length) + size], width);
      try {
        expect(at(20, 1)).toBe(dir + cut + rest);
        expect(at(10, 2)).toBe(dir + cut + rest);
      } finally {
        dispose();
      }
    });

    it.each<[string, string[], Array<[number, number, string | null]>]>([
      ['a list of files, one per row', ['  src/components/terminal/one-long-name/a.ts', '  src/components/terminal/one-long-name/b.ts'],
        [[5, 1, 'src/components/terminal/one-long-name/a.ts'], [5, 2, 'src/components/terminal/one-long-name/b.ts']]],
      ['a path a sentence goes on after', ['  see src/components/terminal/folder/a-long-file-name.ts', '  and then the next thing happens'],
        [[10, 1, 'src/components/terminal/folder/a-long-file-name.ts'], [5, 2, null]]],
      ['a short path followed by another path that fits', ['  src/a/b', '  docs/c.md'], [[4, 1, 'src/a/b'], [4, 2, 'docs/c.md']]],
      ['prose with a slash, then prose', ['  this and/or that', '  something else entirely here'], [[5, 2, null]]],
    ])('keeps rows apart: %s', async (_, rows, probes) => {
      const { at, dispose } = await linksIn(rows);
      try {
        for (const [x, y, want] of probes) expect(at(x, y)).toBe(want);
      } finally {
        dispose();
      }
    });
  });

  it('preserves URL identity and query/fragment across URL and persisted-tab round trips', () => {
    const url = 'https://example.org/a%20b?next=%2Fdocs#section';
    const dock = dockForDisplayTarget({ kind: 'url', url })!;
    expect(dock.webUrl).toBe(url);
    expect(DockPointer.fromUrl(dock.toUrl())?.webUrl).toBe(url);
    expect(DockPointer.fromJSON(dock.toJSON())?.webUrl).toBe(url);
    expect(dock.tabHash).not.toBe(DockPointer.forWebUrl('https://example.org/other').tabHash);
    expect(dock.targetTypeId).toBeNull();
    expect(() => DockPointer.forWebUrl('javascript:alert(1)')).toThrow();
  });

  it('carries file positions through the shared dock mapper', () => {
    expect(dockForDisplayTarget({ kind: 'vfs', path: '/tmp/a.py', line: 12, column: 3 })?.options).toMatchObject({ line: '12', column: '3' });
    expect(dockForDisplayTarget({ kind: 'vfs', path: '/tmp/a.md', line: 12 })?.options).toMatchObject({ initialLine: '12' });
  });
});

/**
 * On Windows, Claude Code writes RTL lines pre-reversed into VISUAL order, so a sentence's
 * trailing `.`/`:` lands in front of the path and a Hebrew prefix (`ב-`) is glued to its end.
 * These rows are the buffer cells of a real Claude Code 2.1.289 reply, captured through a
 * Windows PTY and replayed into xterm.
 */
describe('terminal links in pre-reversed RTL rows', () => {
  async function linksOnRow(row: string): Promise<string[]> {
    const terminal = new HeadlessTerminal({ cols: 200, rows: 3, allowProposedApi: true });
    try {
      await new Promise<void>((resolve) => terminal.write(row, resolve));
      let links: ILink[] | undefined;
      new TerminalLinkProvider(terminal as unknown as Terminal, () => {}).provideLinks(1, (value) => { links = value; });
      return (links ?? []).map((link) => link.text);
    } finally {
      terminal.dispose();
    }
  }

  it.each([
    ['plain path, sentence period moved in front',
      '● 1. .Notepad-ב םג ותוא חותפל רשפא .lectures/02-web-basics/docs/README.md :׳א ץבוק תא םיחתופ הז ירחא :שרושהמ אלמ ביתנ',
      'lectures/02-web-basics/docs/README.md'],
    ['backticked path (not drawn), sentence period moved in front',
      '  2. .git-ה תודוקפ לכ תא ללוכ אוה .lectures/05-git-basics/docs/git-basics.md :ןאכ אצמנ ׳ב ץבוק :backticks ךותב אלמ ביתנ',
      'lectures/05-git-basics/docs/git-basics.md'],
    ['Hebrew prefix glued by a hyphen',
      '  3. .ותוא ךל חתפא .docs/git-basics.md-ב אצמנ ץבוקה :)ךלש םוליצב ומכ( האצרהה תייקית ילב /docs-ב ליחתמש ביתנ',
      'docs/git-basics.md'],
    ['colon moved in front',
      '  4. .2 האצרה לש ץבוקה הז :docs/README.md :הרושה תליחתב ביתנ',
      'docs/README.md'],
  ])('case: %s', async (_name, row, path) => {
    expect(await linksOnRow(row)).toEqual(expect.arrayContaining([path]));
  });
});

describe('a command or path a TUI wrapped, clicked anywhere', () => {
  const c = (text: string) => `\x1b[94m${text}\x1b[0m`;
  const dir = '/private/tmp/claude-501/-Users-a-dev/ed381ceb-1a16-45f7-9ad1-deb9b5a2ed71/scratchpad';
  // Each case: the rows as drawn, the cells clicked as [x, y], and what every one of them opens.
  it.each([
    ['a colored command cut mid-word at the edge keeps no space at the cut', 60,
      [c(`! bash ${dir}`.slice(0, 60)), c(`${`! bash ${dir}`.slice(60)}/run.sh "op://v/i/f"`)],
      [[1, 1], [60, 1], [3, 2]], `! bash ${dir}/run.sh "op://v/i/f"`],
    ['a plain command alone on its line keeps the space it was word-wrapped at', 40,
      ['! bash /tmp/a/vertex_root.sh', '"op://vault/item/field"'],
      [[1, 1], [5, 2]], '! bash /tmp/a/vertex_root.sh "op://vault/item/field"'],
    ['a colored command whose last row fills the edge keeps its last character', 46,
      [`  ${c('! gcloud')}`, `  ${c('/a/62e5c824-da4a-4e1e-ab12-391a02a6db86/x.sh')}`],
      [[3, 1], [46, 2]], '! gcloud /a/62e5c824-da4a-4e1e-ab12-391a02a6db86/x.sh'],
    ['a path ending in a position is whole before a row starting with /', 30,
      ['  /tmp/private/src/x.json:12', '  /a_b.c/src/tmp.md'],
      [[3, 1]], '/tmp/private/src/x.json:12'],
  ] as const)('%s', async (_name, cols, rows, cells, want) => {
    const terminal = new HeadlessTerminal({ cols, rows: rows.length + 1, allowProposedApi: true });
    try {
      await new Promise<void>((resolve) => terminal.write(rows.map((r, i) => `\x1b[${i + 1};1H${r}`).join(''), resolve));
      for (const [x, y] of cells) expect(linkAtCell(terminal as unknown as Terminal, x, y)).toBe(want);
    } finally {
      terminal.dispose();
    }
  });
});

describe('visualToLogical (a Claude Code row on Windows, copied)', () => {
  it.each([
    ['ריוואה גזמ יפל זאו', 'ואז לפי מזג האוויר'],
    ['השקבב https://open-meteo.com/en/docs הזה API ה תא הצור', 'רוצה את ה API הזה https://open-meteo.com/en/docs בבקשה'],
    ['תולעמב °26 וישכע', 'עכשיו 26° במעלות'],
    ['תדבוע (הטושפ) היצקנופה', 'הפונקציה (פשוטה) עובדת'],
    ['npm run build (prod)', 'npm run build (prod)'],
  ])('%s → %s', (visual, logical) => {
    expect(visualToLogical(visual)).toBe(logical);
  });

  it('turns back each row of a wrapped line on its own, in a .xterm-rtl-grid terminal', async () => {
    const terminal = new HeadlessTerminal({ cols: 10, rows: 4, allowProposedApi: true });
    try {
      // Two soft-wrapped rows, each pre-reversed on its own: "אבגדה ושזח" then "טי".
      await new Promise<void>((resolve) => terminal.write('חזשו הדגבאיט', resolve));
      Object.defineProperty(terminal, 'element', { value: { closest: (s: string) => (s === '.xterm-rtl-grid' ? {} : null) } });
      const all = { start: { x: 0, y: 0 }, end: { x: 2, y: 1 } };
      expect(selectionText(terminal as unknown as Terminal, all)).toBe('אבגדה ושזחטי');
    } finally {
      terminal.dispose();
    }
  });
});
