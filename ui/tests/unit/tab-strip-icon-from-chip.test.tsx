/** A click on the selected tab's own icon opens the icon change; on another tab it only selects it. */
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
    expect(screen.queryByTestId('tab-icon-picker')).toBeNull();

    onSelect.mockClear();
    fireEvent.click(screen.getByTestId('tab-chip-icon-here'));
    screen.getByTestId('tab-icon-picker');
    expect(onSelect).not.toHaveBeenCalled();
  });
});
