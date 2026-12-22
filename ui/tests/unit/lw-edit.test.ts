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

describe('editing a statement on its card', () => {
  it('changes that sentence and leaves the rest of the block as it was, comments included', () => {
    const next = applyLwEdit(BLOCK, { kind: 'text', statement: 1, text: 'A machine has exactly one id.' });
    expect(next).toBe(BLOCK.replace('A machine has one id.', 'A machine has exactly one id.'));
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

  it('does nothing for a statement that is not there, or a block that does not parse', () => {
    expect(applyLwEdit(BLOCK, { kind: 'text', statement: 7, text: 'x' })).toBe(BLOCK);
    expect(applyLwEdit('tag: [a\nstatements:', { kind: 'text', statement: 0, text: 'x' })).toBe('tag: [a\nstatements:');
  });
});
