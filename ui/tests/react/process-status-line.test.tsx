import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import { SessionStatus, WorkerStatus } from '@sdk';
import { ProcessStatusLine } from '@src/components/agentic-progress/shared/process-status-line';

/**
 * Contract exercised by this file:
 *
 *   The Open-in-Terminal button is enabled iff
 *     interactive PTY worker: the session takes a prompt, or its turn is over
 *     headless chat worker: its turn is over, or an ended session has a session id to resume
 *
 *   The label is the saved session status; while working, the worker's own activity follows it.
 */

function makeProcess(overrides: Partial<Record<string, unknown>> = {}) {
  return {
    status: SessionStatus.READY,
    workerStatus: WorkerStatus.IDLE,
    session_id: 'sess-abc',
    visible: false,
    ...overrides,
  };
}

describe('ProcessStatusLine — labels', () => {
  it('renders the session status, and the worker activity while working', () => {
    render(<ProcessStatusLine process={makeProcess({ status: SessionStatus.WORKING, workerStatus: WorkerStatus.THINKING })} />);
    expect(screen.getByText('Working')).toBeDefined();
    expect(screen.getByTestId('process-status-line-worker').textContent).toBe('Thinking');
  });

  it('renders a finished result as Done', () => {
    render(<ProcessStatusLine process={makeProcess({ status: SessionStatus.READY_DONE })} />);
    expect(screen.getByText('Done')).toBeDefined();
  });

  it('renders secondary text when provided', () => {
    render(<ProcessStatusLine process={makeProcess()} secondary="Run 3" />);
    expect(screen.getByText('Run 3')).toBeDefined();
  });
});

describe('ProcessStatusLine — Open-in-Terminal gate', () => {
  const button = () => screen.getByTestId('process-status-line-open-terminal') as HTMLButtonElement;

  it('is not rendered when onOpenInTerminal is absent', () => {
    render(<ProcessStatusLine process={makeProcess()} />);
    expect(screen.queryByTestId('process-status-line-open-terminal')).toBeNull();
  });

  it('is enabled for a ready interactive worker, even before a session id exists', () => {
    render(<ProcessStatusLine process={makeProcess({ session_id: null, pty_mode: true })} onOpenInTerminal={() => {}} />);
    expect(button().disabled).toBe(false);
  });

  it('is enabled when a headless session ended with a session id to resume', () => {
    render(<ProcessStatusLine process={makeProcess({ status: SessionStatus.CLOSED })} onOpenInTerminal={() => {}} />);
    expect(button().disabled).toBe(false);
  });

  it('is disabled while a turn is working', () => {
    render(
      <ProcessStatusLine process={makeProcess({ status: SessionStatus.WORKING, pty_mode: true })} onOpenInTerminal={() => {}} />,
    );
    expect(button().disabled).toBe(true);
  });

  it('is disabled while the session is starting', () => {
    render(
      <ProcessStatusLine process={makeProcess({ status: SessionStatus.STARTING, pty_mode: true })} onOpenInTerminal={() => {}} />,
    );
    expect(button().disabled).toBe(true);
  });

  it('fires onOpenInTerminal when clicked', () => {
    const spy = vi.fn();
    render(
      <ProcessStatusLine process={makeProcess({ status: SessionStatus.READY_DONE, visible: true })} onOpenInTerminal={spy} />,
    );
    fireEvent.click(button());
    expect(spy).toHaveBeenCalledTimes(1);
  });
});
