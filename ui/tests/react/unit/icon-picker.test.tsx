import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import React from 'react';
import { describe, expect, it, vi } from 'vitest';

import { getIconPacks, loadIconPacks, resolveIcon } from '@sdk/icons';
import { IconGrid, IconPicker, ICON_PICKER_EMOJI } from '@src/components/ui/icon-picker';
import { COMMON_ICONS } from '@src/lib/pickable-icons';

describe('IconPicker (generic, lucide + emoji tabs)', () => {
  it('offers only names the shipped icon packs can render', () => {
    for (const name of COMMON_ICONS) {
      expect(resolveIcon(name, getIconPacks()).kind, name).not.toBe('none');
    }
  });

  it('lucide tab: search narrows the grid; selection fires the export name', async () => {
    const onChange = vi.fn();
    render(<IconPicker value={null} onChange={onChange} />);
    await userEvent.type(screen.getByLabelText('Search icons'), 'rocket');
    const rocket = screen.getByRole('option', { name: 'Rocket' });
    await userEvent.click(rocket);
    expect(onChange).toHaveBeenCalledWith('Rocket');
  });

  it('emoji tab: selection fires the character (non-lucide value)', async () => {
    const onChange = vi.fn();
    render(<IconPicker value={null} onChange={onChange} />);
    await userEvent.click(screen.getByRole('tab', { name: 'Emoji' }));
    const emoji = ICON_PICKER_EMOJI[0];
    await userEvent.click(screen.getByRole('option', { name: emoji }));
    expect(onChange).toHaveBeenCalledWith(emoji);
  });

  it('clicking the selected value clears it (toggle off)', async () => {
    const onChange = vi.fn();
    render(<IconPicker value="Rocket" onChange={onChange} />);
    await userEvent.type(screen.getByLabelText('Search icons'), 'rocket');
    await userEvent.click(screen.getByRole('option', { name: 'Rocket' }));
    expect(onChange).toHaveBeenCalledWith(null);
  });
});

describe('IconGrid: every icon pack', () => {
  const search = (text: string) => userEvent.type(screen.getByLabelText('Search icons'), text);

  it('shows a made pack first, and stores the tag of its icon', async () => {
    const shipped = getIconPacks();
    loadIconPacks([...shipped, { kind: 'acme-vendors', base: 'icon-packs/acme-vendors', icons: [{ kind: 'sonos', asset: 'a.svg' }] }]);
    const onChange = vi.fn();
    render(<IconGrid value={null} onChange={onChange} />);

    const first = screen.getAllByRole('option')[0];
    expect(first.title).toBe('Sonos');
    screen.getByText('Acme Vendors');
    screen.getByText('Brands');
    await userEvent.click(first);
    expect(onChange).toHaveBeenCalledWith('acme-vendors.sonos');
    loadIconPacks(shipped);
  });

  it('finds a pack icon once, by its name and by its alias', async () => {
    render(<IconGrid value={null} onChange={vi.fn()} />);
    await search('slack');
    expect(screen.getAllByRole('option').map((o) => o.title)).toEqual(['Slack']);
    await userEvent.clear(screen.getByLabelText('Search icons'));
    await search('gdrive');
    expect(screen.getAllByRole('option').map((o) => o.title)).toEqual(['Google Drive']);
  });

  it.each(['Github', 'brands.github'])('marks the icon a stored %s draws', (value) => {
    render(<IconGrid value={value} onChange={vi.fn()} />);
    expect(screen.getAllByRole('option', { selected: true }).map((o) => o.title)).toEqual(['Github']);
  });

  it.each([
    ['rocket', 'Rocket'],
    ['brands.googledrive', 'Google Drive'],
    ['🚀', '🚀'],
    [null, 'Agentic Process'],
  ])('names the current icon: %s is %s', (value, name) => {
    render(<IconGrid value={value} onChange={vi.fn()} unpicked="Agentic Process" />);
    expect(screen.getByTestId('icon-current').textContent).toBe(`Current${name}`);
  });
});
