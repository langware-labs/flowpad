// What the editor shows of a file and writes back (source-text.ts).
import { describe, expect, it } from 'vitest';
import { toDisplay, toSource } from '@src/components/milkdown-editor/source-text';

const FENCES = [
  '```statements\n- text: <!-- c --> [[wiki]]\n```',
  '~~~~\n~~~\n<!-- c -->\n~~~~',
  '```statements\n- text: |\n    a\n    ```\n    <!-- c -->\n```',
  '1. x\n\n    ```\n    [[a]] <!-- c -->\n    ```',
  '```\n[a](/dock/assets/wiki/a) <!-- never closed -->',
];

describe('the editor\'s view of a file', () => {
  it('hides comments and links wikilinks in prose, and writes the links back', () => {
    const shown = toDisplay('a <!-- c\nd --> b [[Page|here]]');
    expect(shown).toBe('a  b [here](/dock/assets/wiki/Page)');
    expect(toSource(shown)).toBe('a  b [[Page|here]]');
  });

  it.each(FENCES)('leaves code as it is: %j', (fence) => {
    expect(toDisplay(`<!-- x -->${'\n'}${fence}`)).toBe(`\n${fence}`);
    expect(toSource(fence)).toBe(fence);
  });

  it('reads a fence inside a comment as the comment, and prose after a fence as prose', () => {
    expect(toDisplay('<!--\n```\n-->b\n```\nx\n```\n[[a]]')).toBe('b\n```\nx\n```\n[a](/dock/assets/wiki/a)');
    expect(toDisplay('```inline``` <!-- c -->')).toBe('```inline``` ');
  });
});
