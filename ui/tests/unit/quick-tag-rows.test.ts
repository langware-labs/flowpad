/** Which rows the quick tag menu shows, and what Enter takes. */
import { describe, expect, it } from 'vitest';
import { quickTagRows } from '@src/components/tags/quick/quick-tag-rows';

const COUNTS: Record<string, number> = {
  support: 0,
  'support.account': 1,
  'support.account.login': 0,
  'support.billing': 0,
  'support.billing.invoices': 9,
  'support.billing.refunds': 2,
  'support.billing.refunds.partial': 0,
  'support.shipping': 1,
  'sales.pricing': 20,
  'sales.prices': 1,
  '--acme--.returns': 1,
};
const tags = Object.entries(COUNTS).map(([name, count]) => ({ name, count, system: false }));
tags.push({ name: 'agent.done', count: 0, system: true }, { name: 'agent.failed', count: 3, system: true });

/** One line a row: `tag support`, `  new support.policy`; `--` is the line between the two parts. */
const draw = (place: Omit<Parameters<typeof quickTagRows>[0], 'tags'>) =>
  quickTagRows({ tags, ...place }).rows.map((row) =>
    row.kind === 'line' ? '--' : `${'  '.repeat(row.depth)}${row.kind} ${row.name}`,
  );

describe('nothing typed', () => {
  it('shows the tags around the one that is set, and no others', () => {
    expect(draw({ value: 'support.billing.refunds' })).toEqual([
      'tag support',
      '  tag support.account',
      '  tag support.billing',
      '    tag support.billing.invoices',
      '    tag support.billing.refunds',
      '      tag support.billing.refunds.partial',
      '  tag support.shipping',
    ]);
  });

  it('picks from one branch where the place has one, and from all of them for a tag outside it', () => {
    expect(draw({ value: 'support.shipping', root: 'support' })).toEqual([
      'tag support.account',
      'tag support.billing',
      'tag support.shipping',
    ]);
    expect(draw({ value: 'sales.prices', root: 'support' })).toEqual([
      'tag sales',
      '  tag sales.prices',
      '  tag sales.pricing',
    ]);
  });

  it('starts an untagged thing at the top level, the most used first, with no event name nobody uses', () => {
    expect(draw({})).toEqual(['tag sales', 'tag support', 'tag agent']);
    expect(quickTagRows({ tags }).first).toBeNull();
  });
});

describe('typed', () => {
  it('offers a new name under the tag, beside it, beside its parent, and on its own', () => {
    const list = { value: 'support.billing.refunds', text: 'Policy' };
    expect(draw(list)).toEqual([
      'path support',
      '  path support.billing',
      '    path support.billing.refunds',
      '      new support.billing.refunds.policy',
      '    new support.billing.policy',
      '  new support.policy',
      'new policy',
    ]);
    expect(quickTagRows({ tags, ...list }).first).toBe('support.billing.refunds.policy');
  });

  it('puts the tags that match first, best and most used first, and Enter takes the best', () => {
    const list = { value: 'support.shipping', text: 'pri' };
    expect(draw(list).slice(0, 4)).toEqual(['path sales', '  tag sales.pricing', '  tag sales.prices', '--']);
    expect(quickTagRows({ tags, ...list }).first).toBe('sales.pricing');
  });

  it('does not offer a new tag where that name is taken, nor to take one the thing already has', () => {
    const list = { value: 'support.billing', others: ['support.shipping'], text: 'shipping' };
    expect(draw(list)).toContain('  tag support.shipping');
    expect(draw(list)).not.toContain('  new support.shipping');
    expect(quickTagRows({ tags, ...list }).first).toBe('support.billing.shipping');
  });

  it('takes a name written in full at its word, and makes none under a name only Flowpad may use', () => {
    expect(draw({ value: 'support.billing', text: 'sales.offers' })).toEqual(['new sales.offers']);
    expect(draw({ value: 'support.billing', root: 'support', text: 'support.legal' })).toEqual(['new support.legal']);
    expect(draw({ value: 'agent.failed', text: 'mine' })).toEqual(['new mine']);
  });

  it('says how many matches it left out, and shows nothing for text with no tag in it', () => {
    const many = Array.from({ length: 11 }, (_, n) => ({ name: `web.page-${n}`, count: 0, system: false }));
    expect(quickTagRows({ tags: many, text: 'page' }).more).toBe(3);
    expect(quickTagRows({ tags, text: '!!' }).rows).toEqual([]);
  });
});
