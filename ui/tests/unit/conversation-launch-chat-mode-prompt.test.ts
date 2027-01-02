import { expect, it, vi } from 'vitest';

import { dataManager, startWorker } from '@sdk';
import { surfaceTransportGate } from '@src/components/terminal/interactive-terminal/use-process-surface';
import { sessionOpenViewMode } from '@src/contexts/view-mode-context';

/**
 * A start that names no transport must run on the one its new session opens
 * in (`sessionOpenViewMode`). Otherwise a chat or vibe surface switches the
 * fresh PTY to headless, and that kill drops the un-run launch prompt (a
 * conversation's worker opened with an empty chat).
 */
it('a start with no stated transport uses the one its session opens in, so no switch kills its prompt', async () => {
  const callAction = vi.spyOn(dataManager, 'callAction').mockResolvedValue({ status: 'started', process_id: 'p1' });
  await startWorker(null, { prompt: 'report the conversation status' });
  const { pty_mode } = callAction.mock.calls[0][0].bodyParameters as { pty_mode: boolean };
  expect(surfaceTransportGate({ isHeadless: !pty_mode } as never, sessionOpenViewMode(null)).needsSwitch).toBe(false);
});
