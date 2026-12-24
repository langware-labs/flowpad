// An edit made on a statements card, written into the block's YAML (docs/lw.md).
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { parse as parseYaml } from 'yaml';
import { applyCardEdit } from '@src/components/milkdown-editor/plugins/fence-render/renderers/card-edit';
import { applyLwEdit } from '@src/components/milkdown-editor/plugins/fence-render/renderers/lw-edit';

const BLOCK = `tag: machine_access.model # the model
statements:
  - text: 'A connected machine is a connected machine. Single model: a compute node represents a machine.'
    basis: stated # stated | proven
    issues:
      - "No worker is started."
    about: ["flow_sdk/core/compute/hub_node.py:158"]
  - text: A machine has one id.
`;

const TEXTS = (
  JSON.parse(readFileSync(resolve(__dirname, '../../../tests/fixtures/lw_text_contract.json'), 'utf-8')) as {
    cases: { text: string; app: string; flow?: string }[];
  }
).cases;

describe('text both readers of a block agree on', () => {
  it.each(TEXTS)('$text', ({ text, app, flow }) => {
    expect(applyLwEdit('statements:\n  - text: x\n', { kind: 'text', statement: 0, text })).toBe(app);
    for (const written of [app, flow]) if (written) expect(parseYaml(written).statements[0].text).toBe(text);
  });

  it('drops what cannot be seen and keeps one kind of line end', () => {
    const next = applyLwEdit(BLOCK, { kind: 'text', statement: 1, text: 'A\u0000 machine\u0007\r\nhas\ud800 one id.' });
    expect(parseYaml(next).statements[1].text).toBe('A machine\nhas one id.');
  });
});

describe('a statement\'s exceptions', () => {
  const WITH = `tag: a # the tag
statements:
  - text: One.
    exceptions:
      - text: A may. # since March
        why: 'Because.'
        about: ["x.py:3", y.py]
      - text: B may.
  - text: Two.
`;
  const save = (source: string, statement: number, at: number | null, text: string, why?: string, about: string[] = []) =>
    applyLwEdit(source, { kind: 'exception', statement, at, value: { text, why, about } });

  it('changes only what was changed, comments and quotes included', () => {
    expect(save(WITH, 0, 0, 'A may.', 'Since it must.', ['x.py:3', 'y.py'])).toBe(WITH.replace('Because.', 'Since it must.'));
    expect(save(WITH, 0, 0, 'A may.', 'Because.', ['y.py', 'z.py'])).toBe(WITH.replace('["x.py:3", y.py]', '[y.py, z.py]'));
    expect(save(WITH, 0, 0, 'A may.')).toBe(WITH.replace(/ {8}why.*\n {8}about.*\n/, ''));
  });

  it('adds the first one and one more, and removes the list with its last one', () => {
    const first = save(WITH, 1, null, 'C may.', undefined, ['c.py']);
    expect(first).toBe(`${WITH}    exceptions:\n      - text: C may.\n        about:\n          - c.py\n`);
    expect(save(first, 1, null, 'D may.')).toBe(`${first}      - text: D may.\n`);
    expect(applyLwEdit(first, { kind: 'exception-delete', statement: 1, at: 0 })).toBe(WITH);
  });

  it('does nothing to one that is not there', () => {
    expect(save(WITH, 0, 5, 'X.')).toBe(WITH);
    expect(save(WITH, 7, null, 'X.')).toBe(WITH);
    expect(applyLwEdit(WITH, { kind: 'exception-delete', statement: 1, at: 0 })).toBe(WITH);
  });
});

describe('editing a statement on its card', () => {
  it('changes that sentence and leaves the rest of the block as it was, comments included', () => {
    const next = applyLwEdit(BLOCK, { kind: 'text', statement: 1, text: 'A machine has exactly one id.' });
    expect(next).toBe(BLOCK.replace('A machine has one id.', 'A machine has exactly one id.'));
  });

  it('makes a proposed statement stated when its sentence is edited, and leaves any other basis', () => {
    const edit = (basis: string) =>
      applyLwEdit(BLOCK.replace('basis: stated #', `basis: ${basis} #`), { kind: 'text', statement: 0, text: 'Mine.' });
    expect(edit('proposed')).toBe(edit('stated'));
    expect(parseYaml(edit('proven')).statements[0].basis).toBe('proven');
  });

  it('changes a statement\'s basis and nothing else, comments included', () => {
    const next = applyLwEdit(BLOCK, { kind: 'basis', statement: 0, basis: 'proposed' });
    expect(next).toBe(BLOCK.replace('basis: stated #', 'basis: proposed #'));
  });

  it('changes the tag of the block and nothing else, comments included', () => {
    const next = applyCardEdit(BLOCK, 'tag', 'machine_access.remote');
    expect(next).toBe(BLOCK.replace('tag: machine_access.model #', 'tag: machine_access.remote #'));
  });

  it('writes a long sentence on one line, as typed', () => {
    const text = `A connected machine ${'is a connected machine, '.repeat(12)}and nothing else: one model.`;
    const next = applyLwEdit(BLOCK, { kind: 'text', statement: 1, text });
    expect(next.split('\n').filter((line) => line.includes('one model.'))).toHaveLength(1);
    expect(next).toContain('# stated | proven');
  });

  it('writes a statement of several lines one line under the other, and back to one line', () => {
    const two = applyLwEdit(BLOCK, { kind: 'text', statement: 1, text: 'A machine has one id.\nThe SDK may override it.' });
    expect(two).toContain('  - text: |-\n      A machine has one id.\n      The SDK may override it.\n');
    expect(parseYaml(two).statements[1].text).toBe('A machine has one id.\nThe SDK may override it.');
    expect(applyLwEdit(two, { kind: 'text', statement: 1, text: 'A machine has one id.' })).toBe(BLOCK);
  });

  it('adds a statement at the end of the list, marked as stated', () => {
    const next = applyLwEdit(BLOCK, { kind: 'add', text: 'New statement' });
    expect(next).toBe(`${BLOCK}  - text: New statement\n    basis: stated\n`);
  });

  it('deletes a statement with its issues and files, and keeps the last one', () => {
    const one = applyLwEdit(BLOCK, { kind: 'delete', statement: 0 });
    expect(parseYaml(one).statements).toEqual([{ text: 'A machine has one id.' }]);
    expect(one).toContain('tag: machine_access.model # the model');
    expect(applyLwEdit(one, { kind: 'delete', statement: 0 })).toBe(one);
  });

  it('moves a statement with its issues and files, and nothing for a move out of range', () => {
    const moved = applyLwEdit(BLOCK, { kind: 'move', from: 0, to: 1 });
    const statements = parseYaml(moved).statements;
    expect(statements.map((s: { text: string }) => s.text)).toEqual([
      'A machine has one id.',
      'A connected machine is a connected machine. Single model: a compute node represents a machine.',
    ]);
    expect(statements[1].issues).toEqual(['No worker is started.']);
    expect(moved).toContain('tag: machine_access.model # the model');
    expect(applyLwEdit(BLOCK, { kind: 'move', from: 0, to: 5 })).toBe(BLOCK);
  });

  it('adds, replaces and takes off a tag the block depends on, and leaves the rest as it is written', () => {
    const link = (source: string, was: string | null, now: string | null) =>
      applyLwEdit(source, { kind: 'link', was, now });
    const [tag, rest] = [BLOCK.slice(0, BLOCK.indexOf('statements:')), BLOCK.slice(BLOCK.indexOf('statements:'))];

    const one = link(BLOCK, null, 'machine_access.grant');
    expect(one).toBe(`${tag}depends_on:\n  - machine_access.grant\n${rest}`);
    expect(link(`${tag}depends_on:\n${rest}`, null, 'machine_access.grant')).toBe(one); // an empty list
    const noted = `${tag}depends_on:\n  - machine_access.grant # who may\n  - b.c\n${rest}`;
    expect(link(noted, 'machine_access.grant', 'x.y')).toBe(noted.replace('machine_access.grant', 'x.y'));
    expect(link(link(one, null, 'b.c'), 'machine_access.grant', null)).toBe(one.replace('machine_access.grant', 'b.c'));
    expect(link(one, 'machine_access.grant', null)).toBe(BLOCK);

    // Already there, or no longer there: nothing to change.
    expect(link(noted, null, 'b.c')).toBe(noted);
    expect(link(noted, 'b.c', 'machine_access.grant')).toBe(noted);
    expect(link(noted, 'gone', null)).toBe(noted);
  });

  it('does nothing for a statement that is not there, or a block that does not parse', () => {
    expect(applyLwEdit(BLOCK, { kind: 'text', statement: 7, text: 'x' })).toBe(BLOCK);
    expect(applyLwEdit('tag: [a\nstatements:', { kind: 'text', statement: 0, text: 'x' })).toBe('tag: [a\nstatements:');
  });
});
