/**
 * A tab's tip, shown under the chip: the strip's own header — the tab's full
 * title, which the chip may cut — over the body that kind of tab defines. The
 * chip itself never widens or moves.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TabStrip, type TabStripItem } from '@src/components/tabs/TabStrip';
import { TabTooltipName } from '@src/components/tabs/TabTooltipName';

afterEach(cleanup);

function openTip(item: TabStripItem, onSelect: (key: string) => void = () => {}) {
  render(
    <MemoryRouter>
      <TabStrip items={[item]} activeKey="other" onSelect={onSelect} onClose={() => {}} />
    </MemoryRouter>,
  );
  // Focus opens a Radix tooltip without the hover delay.
  fireEvent.focusIn(screen.getByTestId('chip'));
}

// Radix renders the content twice (once for screen readers): compare the set.
const names = () => [...new Set(screen.queryAllByTestId('tab-tooltip-name').map((el) => el.textContent))];

describe('tab tip', () => {
  it('a tab with no body shows its full title', () => {
    openTip({ key: 'a', title: 'Message channel setup states for every provider', testId: 'chip' });
    expect(names()).toEqual(['Message channel setup states for every provider']);
  });

  it('a body sits under the header, and its own name line drops out', () => {
    openTip({
      key: 'a',
      title: 'Message channel setup states for every provider',
      testId: 'chip',
      card: (
        <div data-testid="body">
          <TabTooltipName name="the same card names itself on a breadcrumb" />
          <p>Claude · running</p>
        </div>
      ),
    });
    expect(names()).toEqual(['Message channel setup states for every provider']);
    expect(screen.getAllByTestId('body')[0].textContent).toBe('Claude · running');
  });

  it('a disabled tab says why under its title', () => {
    openTip({ key: 'a', title: 'session', isDisabled: true, statusReason: 'Closing...', testId: 'chip' });
    expect(names()).toEqual(['session']);
    expect(screen.getAllByText('Closing...').length).toBeGreaterThan(0);
  });

  it('names the parent tab, and a click opens it, closes the card and leaves the chip alone', () => {
    const open = vi.fn();
    const onSelect = vi.fn();
    openTip(
      { key: 'a', title: 'pricing', testId: 'chip', parentTab: () => ({ key: 'p', title: 'Checkout', open }) },
      onSelect,
    );
    expect(screen.getAllByTestId('tab-card-parent')[0].textContent).toBe('Parent tabCheckout');
    expect(screen.queryByTestId('tab-card-children')).toBeNull();
    fireEvent.click(screen.getAllByTestId('tab-card-link')[0]);
    expect(open).toHaveBeenCalledOnce();
    expect(onSelect).not.toHaveBeenCalled();
    expect(screen.queryByTestId('tab-card-parent')).toBeNull();
  });

  it('lists the child tabs with their count, and a click opens the one clicked', () => {
    const child = (title: string) => ({ key: title, title, open: vi.fn() });
    const childTabs = [child('review'), child('pricing')];
    openTip({ key: 'a', title: 'Checkout', testId: 'chip', childTabs: () => childTabs });
    expect(screen.getAllByTestId('tab-card-children')[0].textContent).toBe('2 child tabsreviewpricing');
    fireEvent.click(screen.getAllByTestId('tab-card-link')[1]);
    expect(childTabs.map((c) => c.open.mock.calls.length)).toEqual([0, 1]);
    cleanup();
    openTip({ key: 'a', title: 'Checkout', testId: 'chip', childTabs: () => [child('review')] });
    expect(screen.getAllByTestId('tab-card-children')[0].textContent).toBe('1 child tabreview');
    cleanup();
    openTip({ key: 'a', title: 'Checkout', testId: 'chip', childTabs: () => [] });
    expect(screen.queryByTestId('tab-card-children')).toBeNull();
  });
});
