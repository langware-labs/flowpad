/** Connecting Flowpad's own bot: leaving the dialog removes a bot nobody linked, and keeps one that was. */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Agent, DataDriver, DataSource, type DriverOffer } from '@sdk';
import { ExitCode } from '@sdk/models/ReturnedValue';
import { AgentConnectDialog } from '@src/components/assets/editor/agent-profile/AgentConnectDialog';
import { TooltipProvider } from '@src/components/ui/tooltip';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const driver = (name: string, title: string, offers: DriverOffer[] = []) =>
  new DataDriver({ name, title, offers } as never);
const bot = driver('our_bot', 'Flow — no setup');
const own = driver('own', 'Chat', [
  { key: 'bot', title: 'Your own bot' },
  { key: 'me', title: 'Me agent' },
]);

/** Opens the dialog and connects; `linked`: what the hub answers once asked whether the bot is linked. */
function connect(linked: boolean) {
  vi.spyOn(window, 'open').mockReturnValue(null);
  vi.spyOn(DataDriver.prototype, 'profile').mockResolvedValue({} as never);
  const save = vi.spyOn(DataSource.prototype, 'save').mockResolvedValue(undefined as never);
  const remove = vi.spyOn(DataSource.prototype, 'delete').mockResolvedValue(undefined as never);
  const step = vi
    .spyOn(DataSource.prototype, 'step')
    .mockImplementation((name) =>
      Promise.resolve(
        name === 'connect'
          ? { exit_code: ExitCode.OK, value: { shown: { code: 'AB12' } } }
          : { exit_code: linked ? ExitCode.OK : ExitCode.NOT_YET },
      ),
    );
  const { unmount } = render(
    <TooltipProvider>
      <AgentConnectDialog
        agent={new Agent({ id: '33333333-3333-4333-8333-333333333333', name: 'crm' })}
        choice={{ key: 'Chat', label: 'Chat', iconName: '', spec: own }}
        bot={bot}
        own={[own]}
        onClose={vi.fn()}
      />
    </TooltipProvider>,
  );
  // The ways are the drivers' own, Flowpad's bot first and picked; a driver connected in several ways has a card each.
  expect(screen.getAllByTestId(/^group-member-(?!icon)/).map((way) => way.textContent)).toEqual([
    bot.title,
    'Your own bot',
    'Me agent',
  ]);
  fireEvent.click(screen.getByTestId('agent-connect-go'));
  return { save, remove, step, leave: unmount };
}

describe('Leaving before the bot was seen linked', () => {
  it('asks once more, and keeps a bot linked since the last look', async () => {
    const { remove, step, leave } = connect(true);
    await screen.findByTestId('first-agent-code');
    leave();
    await waitFor(() => expect(step).toHaveBeenLastCalledWith('connected'));
    await Promise.resolve();
    expect(remove).not.toHaveBeenCalled();
  });

  it('removes one nobody linked', async () => {
    const { remove, leave } = connect(false);
    await screen.findByTestId('first-agent-code');
    leave();
    await waitFor(() => expect(remove).toHaveBeenCalledTimes(1));
  });

  it('removes one that was still being made', async () => {
    const { save, remove, leave } = connect(false);
    expect(save).toHaveBeenCalled();
    leave();
    await waitFor(() => expect(remove).toHaveBeenCalledTimes(1));
  });
});
