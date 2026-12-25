// What the editor shows of a file and writes back (source-text.ts).
import { describe, expect, it } from 'vitest';
import { toDisplay, toSource } from '@src/components/milkdown-editor/source-text';

const FENCES = [
  '```statements\n- text: <!-- c --> [[wiki]]\n```',
  '~~~~\n~~~\n<!-- c -->\n~~~~',
  '```statements\n- text: |\n    a\n    ```\n    <!-- c -->\n```',
  '1. x\n\n    ```\n    [[a]] <!-- c -->\n    ```',
  '```\n[a](/dock/assets/wiki/a) <!-- never closed -->',
  'say `[[a]] <!-- c -->` or ``[[b]] ` ``',
];

describe('the editor\'s view of a file', () => {
  it('hides comments and links wikilinks in prose, and writes the links back', () => {
    const shown = toDisplay('a <!-- c\nd --> b [[Page|here]]');
    expect(shown).toBe('a  b [here](/dock/assets/wiki/Page)');
    expect(toSource(shown)).toBe('a  b [[Page|here]]');
    expect(toSource(toDisplay('[[Page|the `x`]] \\[[no]]'))).toBe('[[Page|the `x`]] \\[[no]]');
  });

  it.each(FENCES)('leaves code as it is: %j', (fence) => {
    expect(toDisplay(`<!-- x -->${'\n'}${fence}`)).toBe(`\n${fence}`);
    expect(toSource(fence)).toBe(fence);
  });

  it('writes a name back as it was, however the editor escapes it', () => {
    const link = (text: string, name = 'crm.new_lead') => toSource(`[${text}](/dock/assets/wiki/${name})`);
    expect(link('crm.new\\_lead')).toBe('[[crm.new_lead]]');
    expect(link('the new\\_lead')).toBe('[[crm.new_lead|the new_lead]]');
    expect(link('crm.new\\_leadcrm.new\\_lead')).toBe('[[crm.new_lead]][[crm.new_lead]]'); // side by side
    expect(toDisplay('a ` b [[c]]\n\n` d')).toBe('a ` b [c](/dock/assets/wiki/c)\n\n` d'); // no code: another paragraph
  });

  it('reads a fence inside a comment as the comment, and prose after a fence as prose', () => {
    expect(toDisplay('<!--\n```\n-->b\n```\nx\n```\n[[a]]')).toBe('b\n```\nx\n```\n[a](/dock/assets/wiki/a)');
    expect(toDisplay('```inline``` <!-- c -->')).toBe('```inline``` ');
  });
});
