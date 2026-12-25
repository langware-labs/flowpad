/** The icon change: opened from the selected tab's own icon or from the hover card, which it replaces. */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import React from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TypeId } from '@sdk/models/TypeId';
import { TabStrip, type TabStripItem } from '@src/components/tabs/TabStrip';

afterEach(cleanup);

const tab = (key: string, id: string): TabStripItem => ({
  key,
  title: key,
  notes: { typeId: new TypeId('agentic_process', id), name: key },
});

describe('tab icon', () => {
  it('opens the icon change from the selected tab only', () => {
    const onSelect = vi.fn();
    const items = [tab('here', '3a6b1c5e-2f7a-4b8c-9d0e-1f2a3b4c5d6e'), tab('other', '4a6b1c5e-2f7a-4b8c-9d0e-1f2a3b4c5d6e')];
    render(
      <MemoryRouter>
        <TabStrip items={items} activeKey="here" onSelect={onSelect} onClose={() => {}} />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByTestId('tab-chip-icon-other'));
    expect(onSelect).toHaveBeenCalledWith('other');
    expect(screen.queryByTestId('icon-color-picker')).toBeNull();

    onSelect.mockClear();
    fireEvent.click(screen.getByTestId('tab-chip-icon-here'));
    screen.getByTestId('icon-color-picker');
    expect(onSelect).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('icon-color-close'));
    expect(screen.queryByTestId('icon-color-picker')).toBeNull();
  });

  it('closes the hover card when the icon change opens from it', () => {
    render(
      <MemoryRouter>
        <TabStrip
          items={[{ ...tab('here', '3a6b1c5e-2f7a-4b8c-9d0e-1f2a3b4c5d6e'), testId: 'chip' }]}
          activeKey="here"
          onSelect={() => {}}
          onClose={() => {}}
        />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByTestId('chip'));
    fireEvent.click(screen.getAllByTestId('tab-change-icon-here')[0]);

    screen.getByTestId('icon-color-picker');
    expect(screen.queryAllByTestId('tab-change-icon-here')).toHaveLength(0);
  });
});
