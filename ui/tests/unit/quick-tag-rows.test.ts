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

/** One line a row: `tag support`, `  new support.policy`, `  add under support`; `--` is the line between two parts. */
const draw = (place: Omit<Parameters<typeof quickTagRows>[0], 'tags'>) =>
  quickTagRows({ tags, ...place }).rows.map((row) => {
    if (row.kind === 'line') return '--';
    const where = row.kind === 'add' ? (row.parent === row.name ? 'under ' : 'beside ') : '';
    return `${'  '.repeat(row.depth)}${row.kind} ${where}${row.name}`;
  });

describe('nothing typed', () => {
  it('shows the tags around the one that is set and no others, its own branch first, with each place for a new one', () => {
    expect(draw({ value: 'support.billing.refunds' })).toEqual([
      'tag support',
      '  tag support.billing',
      '    tag support.billing.refunds',
      '      add under support.billing.refunds',
      '      tag support.billing.refunds.partial',
      '    add beside support.billing.refunds',
      '    tag support.billing.invoices',
      '  add beside support.billing',
      '  tag support.account',
      '  tag support.shipping',
      'add beside support',
    ]);
  });

  it('starts with the tag and its places where all tags are on one level', () => {
    const flat = ['calendar', 'jira', 'newsletter'].map((name) => ({
      name: `stream_inbox.${name}`,
      count: 1,
      system: false,
    }));
    expect(draw({ tags: flat, value: 'stream_inbox.newsletter', root: 'stream_inbox' } as never)).toEqual([
      'tag stream_inbox.newsletter',
      '  add under stream_inbox.newsletter',
      'add beside stream_inbox.newsletter',
      '--',
      'tag stream_inbox.calendar',
      'tag stream_inbox.jira',
    ]);
  });

  it('has no place under a name only Flowpad may use, nor beside the name of a project', () => {
    expect(draw({ value: 'agent.failed' })).toEqual(['tag agent', '  tag agent.failed', 'add beside agent']);
    expect(draw({ value: '--acme--.returns' })).toEqual([
      'path --acme--',
      '  tag --acme--.returns',
      '    add under --acme--.returns',
      '  add beside --acme--.returns',
    ]);
  });

  it('picks from one branch where the place has one, and from all of them for a tag outside it', () => {
    const picked = (place: Parameters<typeof draw>[0]) => draw(place).filter((row) => row.includes('tag '));
    expect(picked({ value: 'support.shipping', root: 'support' })).toEqual([
      'tag support.shipping',
      'tag support.account',
      'tag support.billing',
    ]);
    expect(picked({ value: 'sales.prices', root: 'support' })).toEqual([
      'tag sales',
      '  tag sales.prices',
      '  tag sales.pricing',
    ]);
  });

  it('shows an untagged thing every tag, the most used branch first, but no event name nobody uses', () => {
    expect(draw({})).toEqual([
      'tag sales',
      '  tag sales.pricing',
      '  tag sales.prices',
      'tag support',
      '  tag support.billing',
      '    tag support.billing.invoices',
      '    tag support.billing.refunds',
      '      tag support.billing.refunds.partial',
      '  tag support.account',
      '    tag support.account.login',
      '  tag support.shipping',
      'tag agent',
      '  tag agent.failed',
      'path --acme--',
      '  tag --acme--.returns',
    ]);
    expect(quickTagRows({ tags }).first).toBeNull();
  });

  it('shows a name that cannot be picked here only as the way to those under it, and never offers to make it', () => {
    const usable = (name: string) => !['sales', 'support.shipping'].includes(name);
    const shown = draw({ usable });
    expect(shown[0]).toBe('path sales');
    expect(shown.join()).not.toContain('support.shipping');
    expect(draw({ usable, text: 'sales' })).toEqual(['path sales', '  tag sales.pricing', '  tag sales.prices']);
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
