/** A project's chip: its own icon in its own colour, and two places to press, the icon and the name. */
import '@testing-library/jest-dom/vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { dataContext, dataManager, Project } from '@sdk';

const ID = '3f2b8c1e-7a4d-4e9b-9c6a-1d2e3f4a5b6c';
const h = vi.hoisted(() => ({ project: null as unknown, own: null as unknown }));
vi.mock('@src/hooks/use-project-name', () => ({ useProject: (id: string | null) => (id ? h.project : null) }));
vi.mock('@src/hooks/entity-hooks', () => ({ useEntity: () => ({ data: h.project }) }));
vi.mock('@src/hooks/use-shown-types', () => ({
  iconFieldOf: () => 'icon',
  iconColorFieldOf: () => 'icon_color',
  useOwnIcon: () => () => h.own,
  useShownType: () => (type: string) => type,
}));

const { ProjectIconChip } = await import('@src/components/project/ProjectIconChip');
const { NOTE_PALETTE } = await import('@src/components/notes/note-palette');
const show = (chip: React.ReactNode, onRow = vi.fn()) => {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <div onClick={onRow} onKeyDown={onRow}>
          {chip}
        </div>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return onRow;
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(dataManager, 'iconForType').mockReturnValue('Briefcase');
  vi.spyOn(dataContext, 'caps', 'get').mockReturnValue({ ...dataContext.caps, localFiles: true });
  h.project = new Project({ id: ID, name: 'shop-api' });
  h.own = null;
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('ProjectIconChip', () => {
  it('without a project is the default icon alone, or beside what it offers', () => {
    show(<ProjectIconChip projectId={null} />);
    const chip = screen.getByTestId('project-icon-chip');
    expect([chip.textContent, !!chip.querySelector('svg'), within(chip).queryByRole('button')]).toEqual(['', true, null]);
    cleanup();
    const onClick = vi.fn();
    show(<ProjectIconChip projectId={null} empty="Set project" onClick={onClick} />);
    screen.getByRole('button', { name: 'Set project' }).click();
    expect(onClick).toHaveBeenCalledOnce();
  });

  it('draws its own icon in its colour, and its name is what the caller says', async () => {
    h.own = { id: ID, icon: 'Rocket', color: 'pink' };
    const onClick = vi.fn();
    show(<ProjectIconChip projectId={ID} onClick={onClick} />);
    const icon = screen.getByTestId('project-chip-icon').querySelector('svg')!;
    expect(icon.getAttribute('class')).toContain('lucide-rocket');
    expect(icon).toHaveStyle({ color: NOTE_PALETTE.pink.face[1] });
    await userEvent.click(screen.getByRole('button', { name: 'shop-api' }));
    expect(onClick).toHaveBeenCalledOnce();
  });

  it('opens the picker on its icon, not the row, and a colour alone colours the icon it has', async () => {
    const save = vi.spyOn(dataManager, 'callAction').mockResolvedValue({} as never);
    const onRow = show(<ProjectIconChip projectId={ID} />);
    await userEvent.click(screen.getByTestId('project-chip-icon'));
    await userEvent.click(await screen.findByTitle(/pink/i));
    const saved = () => save.mock.calls.map(([info]) => info).find((info) => info.name === 'icon-set');
    await waitFor(() => expect(saved()?.bodyParameters).toEqual({ icon: 'Briefcase', color: 'pink' }));
    await userEvent.keyboard('{Enter}');
    expect(onRow).not.toHaveBeenCalled();
  });

  it('is only a picture when the project came with Flowpad', () => {
    (h.project as Project).hidden = true;
    show(<ProjectIconChip projectId={ID} />);
    const chip = screen.getByTestId('project-icon-chip');
    expect([chip.textContent, within(chip).queryByRole('button')]).toEqual(['shop-api', null]);
  });
});
