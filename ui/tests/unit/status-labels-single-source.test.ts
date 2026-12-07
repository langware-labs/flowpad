import { describe, it, expect } from 'vitest';
import { sessionStatusLabel, WORKER_STATUS_LABEL, WorkerStatus } from '@sdk';
import { sessionStatusConfig, workerStatusConfig } from '@src/components/agentic-progress/shared/status-indicator';

/**
 * Single-source guarantee for user-facing status labels: the status indicator's look tables take
 * every label from the SDK's tables, so no surface keeps wording of its own.
 */
describe('status labels — single source of truth', () => {
  it('the status indicator sources every worker label from WORKER_STATUS_LABEL', () => {
    for (const s of Object.values(WorkerStatus)) {
      expect(workerStatusConfig[s].label).toBe(WORKER_STATUS_LABEL[s]);
    }
  });

  it.each(['starting', 'working', 'waiting.question', 'ready.done', 'error.turn.limit', 'error.crashed', 'closed'])(
    'the status indicator labels %s with sessionStatusLabel',
    (status) => {
      expect(sessionStatusConfig(status).label).toBe(sessionStatusLabel(status));
      expect(sessionStatusConfig(status, { dismissed: true }).label).toBe(sessionStatusLabel(status, { dismissed: true }));
    },
  );
});
