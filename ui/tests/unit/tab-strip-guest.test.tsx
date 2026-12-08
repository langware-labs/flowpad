/** A guest tab (content of another project) names that project on its chip and opens it there from its card. */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TabStrip, type TabStripItem } from '@src/components/tabs/TabStrip';

const HOME = '3a6b1c5e-2f7a-4b8c-9d0e-1f2a3b4c5d6e';
const AWAY = '4a6b1c5e-2f7a-4b8c-9d0e-1f2a3b4c5d6e';
const NAMES: Record<string, string> = { [HOME]: 'flowpad-oss', [AWAY]: 'sapora-streams' };
vi.mock('@sdk/react/hooks', async (orig) => ({
  ...(await orig<object>()),
  useEntity: (ref: { id?: string } | null) => ({ data: ref?.id ? { displayName: NAMES[ref.id] } : null }),
}));

afterEach(cleanup);

describe('guest tab', () => {
  it('shows the content project on the chip, and its card opens the content there', () => {
    const open = vi.fn();
    const items: TabStripItem[] = [
      { key: 'own', title: 'tab-notes' },
      { key: 'g', title: 'Markdown card format standards', guest: { projectId: AWAY, homeProjectId: HOME, open } },
    ];
    render(
      <MemoryRouter>
        <TabStrip items={items} activeKey="own" onSelect={() => {}} onClose={() => {}} />
      </MemoryRouter>,
    );
    const chip = document.querySelector<HTMLElement>('[data-terminal-target="g"]')!;
    expect(chip.querySelector('[data-testid="tab-guest-project"]')?.textContent).toBe('sapora-streams');
    expect(chip.style.background).toContain('var(--guest)');
    expect(document.querySelector('[data-terminal-target="own"] [data-testid="tab-guest-project"]')).toBeNull();

    fireEvent.pointerEnter(chip);
    fireEvent.mouseEnter(chip);
    fireEvent.focus(chip);
    expect(screen.getAllByTestId('tab-guest-note')[0].textContent).toContain('not in flowpad-oss');
    fireEvent.click(screen.getAllByTestId('tab-guest-open')[0]);
    expect(open).toHaveBeenCalledOnce();
  });
});
