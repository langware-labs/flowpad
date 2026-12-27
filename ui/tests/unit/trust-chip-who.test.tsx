/** Pointing at a row's "N untrusted" chip says who they are, read only then. */
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { TrustChip } from '@src/components/conversation/trust-marks';
import { TooltipProvider } from '@src/components/ui/tooltip';

const person = (name: string | null, address: string) => ({ channel: 'gmail', name, address });

const point = async (people: ReturnType<typeof person>[]) => {
  const who = vi.fn().mockResolvedValue(people);
  render(
    <TooltipProvider>
      <TrustChip count={people.length} who={who} onTrust={vi.fn()} onBlock={vi.fn()} />
    </TooltipProvider>,
  );
  expect(who).not.toHaveBeenCalled();
  fireEvent.focus(screen.getByTestId('trust-button'));
  const tip = await screen.findByRole('tooltip');
  expect(who).toHaveBeenCalledTimes(1);
  return [...tip.children].map((line) => line.textContent);
};

afterEach(cleanup);

it('names each person with their address, one per line, and never draws an id', async () => {
  const people = [person('Adam', 'adam@northwind.test'), person(null, '+15550100'), person('Shay', crypto.randomUUID())];
  expect((await point(people)).map((line) => line?.trim())).toEqual(['Adam adam@northwind.test', '+15550100', 'Shay']);
});

it('counts the people past the tenth', async () => {
  const lines = await point(Array.from({ length: 13 }, (_, i) => person(`P${i}`, `p${i}@x.test`)));
  expect(lines).toHaveLength(11);
  expect(lines[10]).toBe('+3 more');
});
