import { AgenticProcess, dataManager } from '@sdk';
import { ClaudeSessionRecord } from '@sdk/resource_management/fs_records/claude/claude-session.js';
import { SessionInfoPopover } from '@src/components/terminal/interactive-terminal/SessionInfoPopover';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('observes a native switch without writing the model or pinning a resume command', async () => {
  const process = new AgenticProcess({
    id: 'ecaf8259-7b2a-46c1-a074-e28808ae2546',
    worker_type: 'codex',
    session_id: 'native-session',
    cli_config: { model: 'na' },
  });
  vi.spyOn(ClaudeSessionRecord, 'discover').mockResolvedValue(null);
  const save = vi.spyOn(process, 'save');
  const start = vi.spyOn(process, 'start');
  const read = vi
    .spyOn(dataManager, 'callAction')
    .mockResolvedValueOnce({ model: 'A' })
    .mockResolvedValueOnce({
      model: 'B',
    })
    .mockResolvedValue({ model: null });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SessionInfoPopover open process={process} onOpenChange={vi.fn()}>
        <span />
      </SessionInfoPopover>
    </QueryClientProvider>,
  );
  await screen.findByText('Default(A)');
  act(() => process.emit('status', 'ready.done'));
  await screen.findByText('Default(B)');
  expect(screen.getByText(/codex .*resume native-session/).textContent).not.toContain('-m ');
  act(() => process.emit('restarted'));
  await screen.findByText('Default');
  for (const [action] of read.mock.calls) {
    expect(action).toMatchObject({ name: 'current-model', method: 'GET', targetEntity: { id: process.id } });
  }
  expect(save).not.toHaveBeenCalled();
  expect(start).not.toHaveBeenCalled();
  expect(process.cli_config).toEqual({ model: 'na' });
});
