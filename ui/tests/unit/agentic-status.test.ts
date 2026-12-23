import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import {
  acceptsPrompt,
  ExecutionMode,
  hasWorker,
  isStartable,
  isWorking,
  needsYou,
  sessionStatusLabel,
  supportedExecutionModes,
  workerUp,
  WorkerStatus,
} from '@sdk';

/**
 * The one saved session status, TS side: every lookup in the shared truth table
 * `test_fixtures/session_status_cases.json` — the same rows the Python tests check — so the
 * two halves cannot drift. Transitions are the backend's alone; the frontend only reads.
 */

interface LookupRow {
  status: string;
  working: boolean;
  needs_you: boolean;
  worker_up: boolean;
  startable: boolean;
  accepts_prompt_pty: boolean;
  accepts_prompt_chat: boolean;
}

const CASES = JSON.parse(
  readFileSync(resolve(__dirname, '../../../test_fixtures/session_status_cases.json'), 'utf-8'),
) as { lookups: LookupRow[] };

describe('session status lookups (vs test_fixtures/session_status_cases.json)', () => {
  it.each(CASES.lookups)('$status', (row) => {
    expect(isWorking(row.status)).toBe(row.working);
    expect(needsYou(row.status)).toBe(row.needs_you);
    expect(workerUp(row.status)).toBe(row.worker_up);
    expect(isStartable(row.status)).toBe(row.startable);
    expect(acceptsPrompt({ status: row.status, pty_mode: true })).toBe(row.accepts_prompt_pty);
    expect(acceptsPrompt({ status: row.status, pty_mode: false, session_id: 's1' })).toBe(row.accepts_prompt_chat);
  });

  it('a chat session has a worker only during a turn; a terminal one while it is up', () => {
    expect(hasWorker({ status: 'ready.done', pty_mode: false })).toBe(false);
    expect(hasWorker({ status: 'ready.done', pty_mode: true })).toBe(true);
    expect(hasWorker({ status: 'working', pty_mode: false })).toBe(true);
  });
});

describe('sessionStatusLabel', () => {
  it.each([
    ['waiting.question', 'Question'],
    ['ready.done', 'Done'],
    ['ready.interrupted', 'Interrupted'],
    ['ready.interrupted.user', 'Stopped'],
    ['error.turn.limit', 'Limit reached'],
    ['error.turn.something_new', 'Turn failed'],
    ['error.some_launch_code', 'Error'],
    ['closed', 'Closed'],
  ])('%s reads %s', (status, label) => {
    expect(sessionStatusLabel(status)).toBe(label);
  });

  it('a dismissed result reads Reviewed; a dismissed error keeps its words', () => {
    expect(sessionStatusLabel('ready.done', { dismissed: true })).toBe('Reviewed');
    expect(sessionStatusLabel('error.turn.limit', { dismissed: true })).toBe('Limit reached');
  });
});

describe('turn_cut', () => {
  it('changes only a closed session', () => {
    expect(sessionStatusLabel('closed', { turn_cut: true })).toBe('Closed mid-turn');
    expect(sessionStatusLabel('working', { turn_cut: true })).toBe('Working');
  });
});

describe('WorkerStatus — the raw diagnostic', () => {
  it('has exactly 15 values', () => {
    expect(Object.values(WorkerStatus).sort()).toEqual(
      [
        'initializing', 'idle', 'working', 'thinking', 'tool_call', 'tool_running', 'complete', 'interrupted',
        'inactive', 'pending_user', 'background_work', 'error', 'api_error', 'api_timeout', 'unknown',
      ].sort(),
    );
  });
});

describe('supportedExecutionModes', () => {
  it('standard hides error + external; advanced adds them', () => {
    expect(supportedExecutionModes(false)).toEqual([ExecutionMode.Interactive, ExecutionMode.Background]);
    expect(supportedExecutionModes(true)).toEqual([
      ExecutionMode.Interactive,
      ExecutionMode.Background,
      ExecutionMode.Error,
      ExecutionMode.External,
    ]);
  });
});
