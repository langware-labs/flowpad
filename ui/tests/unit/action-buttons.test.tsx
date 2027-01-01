/** Buttons that are data: what their colour says, and that a button with none is the plain one it always was. */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ActionButton } from '@sdk/models/ChannelSpec';
import { ActionButtons } from '@src/components/action-buttons/ActionButtons';

afterEach(cleanup);

const drawn = (action: Partial<ActionButton>) => {
  render(<ActionButtons actions={[{ id: 'a', label: 'Approve', ...action }]} run={vi.fn()} testId="button" />);
  const button = screen.getByTestId('button-a');
  const look = [button.dataset.tone, button.style.getPropertyValue('--tone'), button.className] as const;
  cleanup();
  return look;
};

it.each(['good', 'warn', 'bad', 'info'] as const)('draws %s as a tint and an edge, and its words in the text colour', (tone) => {
  const [says, colour, classes] = drawn({ tone });
  expect([says, colour]).toEqual([tone, `var(--tone-${tone})`]);
  expect(classes).toContain('text-foreground');
  expect(classes).not.toContain('bg-background');
});

it('draws a destructive action as bad unless it says its own colour', () => {
  expect(drawn({ destructive: true })[0]).toBe('bad');
  expect(drawn({ destructive: true, tone: 'warn' })[0]).toBe('warn');
});

it('draws an action with no colour, or one it does not know, as the plain button', () => {
  const plain = drawn({});
  expect(plain.slice(0, 2)).toEqual([undefined, '']);
  expect(plain[2]).toContain('bg-background');
  expect(drawn({ tone: 'purple' as never })).toEqual(plain);
});
