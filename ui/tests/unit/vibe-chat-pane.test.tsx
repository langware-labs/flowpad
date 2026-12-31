import React from 'react';
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AgenticProcess } from '@sdk';

const mocks = vi.hoisted(() => ({
  openShellProcess: vi.fn(),
  openVibeTabBeside: vi.fn(),
  exitVibe: vi.fn(),
  vibeOnlyAgent: null as { vibe_only: boolean } | null,
  panelProps: null as Record<string, unknown> | null,
  createProcess: vi.fn().mockResolvedValue({}),
  continueProcess: vi.fn().mockResolvedValue('continued-process'),
  startNewSession: vi.fn(),
  sourceProcess: {
    id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
    target_typeid_str: 'markdown-cccccccc-cccc-4ccc-8ccc-cccccccccccc',
    worker_type: 'claude_code',
    session_id: 'session-with-turns',
    cli_config: { model: 'sonnet' },
  },
}));

vi.mock('@src/contexts/agent-context', () => ({
  useAgentContext: () => ({
    project: {
      id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
      fs_storage_mount_path: '/workspace',
    },
  }),
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({
    navigation: {
      openShellProcess: mocks.openShellProcess,
      openVibeTabBeside: mocks.openVibeTabBeside,
      exitVibe: mocks.exitVibe,
    },
  }),
}));
vi.mock('@src/hooks/use-launching-agent', () => ({
  useLaunchingAgent: () => null,
  useVibeOnlyAgent: () => mocks.vibeOnlyAgent,
}));
vi.mock('@src/components/entity-execution-panel', () => ({
  EntityExecutionPanel: (props: Record<string, unknown>) => {
    mocks.panelProps = props;
    const leadingSlot = props.leadingSlot as
      | React.ReactNode
      | ((actions: { startNewSession: () => void }) => React.ReactNode)
      | undefined;
    return (
      <>
        {typeof leadingSlot === 'function' ? leadingSlot({ startNewSession: mocks.startNewSession }) : leadingSlot}
        <button
          data-testid="pick-history"
          onClick={() =>
            (props.onProcessSelected as ((id: string) => void) | undefined)?.('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb')
          }
        />
        <button
          data-testid="switch-worker-empty"
          onClick={() =>
            (props.onActiveWorkerChange as ((args: Record<string, unknown>) => void) | undefined)?.({
              workerType: 'copilot',
              activeProcess: { ...mocks.sourceProcess, session_id: null },
              model: 'sonnet',
              projectId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
              workdir: '/source-workspace',
            })
          }
        />
        <button
          data-testid="switch-worker"
          onClick={() =>
            (props.onActiveWorkerChange as ((args: Record<string, unknown>) => void) | undefined)?.({
              workerType: 'codex',
              activeProcess: mocks.sourceProcess,
              model: 'sonnet',
              projectId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
              workdir: '/source-workspace',
            })
          }
        />
      </>
    );
  },
}));
vi.mock('@src/components/notes/QuickPromptsMenu', () => ({
  QuickPromptsMenu: ({ lastPromptText, onSend }: { lastPromptText: string | null; onSend: (text: string) => void }) => (
    <button data-testid="note" onClick={() => onSend(`run after ${lastPromptText}`)} />
  ),
}));
vi.mock('@src/components/terminal/interactive-terminal/SessionRunsAsSwitch', () => ({
  SessionRunsAsSwitch: () => <div data-testid="runs-as" />,
}));
vi.mock('@src/components/help/AskForHelpButton', () => ({
  AskForHelpButton: () => null,
}));
vi.mock('@src/pages/flow-page/use-start-vibe-session', () => ({
  createVibeProcessForProject: mocks.createProcess,
  continueVibeSessionForProject: mocks.continueProcess,
  embedVibeSubagent: vi.fn().mockResolvedValue(undefined),
}));

import { VibeChatPane } from '@src/pages/flow-page/vibe-chat-pane';
import { useNewBuild } from '@src/pages/flow-page/use-new-build';

afterEach(() => {
  cleanup();
  mocks.openShellProcess.mockReset();
  mocks.openVibeTabBeside.mockReset();
  mocks.exitVibe.mockReset();
  mocks.vibeOnlyAgent = null;
  mocks.createProcess.mockClear();
  mocks.continueProcess.mockClear();
  mocks.startNewSession.mockClear();
  mocks.panelProps = null;
});

describe('VibeChatPane', () => {
  it('binds history to the project chat target and rebinds selection through navigation', () => {
    // Deliberately NOT the project's own id: a runner-minted session's target
    // (e.g. a diagnosis) must not leak into the composer's history key. The
    // panel binds to the PROJECT's chat target (FLOWPAD-2054) regardless of
    // what the open process itself is keyed to.
    const process = {
      id: '5e11aaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
      target_typeid_str: 'markdown-aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
      typeId: null,
    } as AgenticProcess;

    render(<VibeChatPane process={process} />);

    expect(mocks.panelProps?.target).toBe('project-aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa');
    expect(mocks.panelProps?.initialProcessId).toBe(process.id);
    expect(mocks.panelProps).not.toHaveProperty('defaultModel');
    fireEvent.click(screen.getByTestId('pick-history'));
    // Recent resumes the picked session in its saved presentation and position.
    expect(mocks.openVibeTabBeside).not.toHaveBeenCalled();
    expect(mocks.openShellProcess).toHaveBeenCalledWith('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb');
  });

  it('puts the quick prompts note and Chat | Terminal before Send; a quick prompt is sent to this chat', () => {
    render(<VibeChatPane process={hostProcess()} />);
    const slot = mocks.panelProps?.composerTrailingSlot as (session: Record<string, unknown>) => React.ReactNode;
    const send = vi.fn();
    render(<>{slot({ process: hostProcess(), send, lastPrompt: 'commit' })}</>);

    const note = screen.getByTestId('note');
    expect(note.nextElementSibling).toBe(screen.getByTestId('runs-as'));
    fireEvent.click(note);
    expect(send).toHaveBeenCalledWith('run after commit');
  });

  it('FLOWPAD-2027: "New" eagerly creates a fresh session and rebinds navigation', async () => {
    const process = hostProcess();
    const view = render(<VibeChatPane process={process} />);
    // New is the session bar's now (`useNewBuild`); the pane has none of its own.
    expect(screen.queryByTestId('entity-execution-new')).toBeNull();
    expect(mocks.startNewSession).not.toHaveBeenCalled();

    // While the bar's New is creating the build, the host holds the pane pending:
    // instant visual feedback while the real process spins up.
    view.rerender(<VibeChatPane process={process} newSessionPending />);
    expect(mocks.startNewSession).toHaveBeenCalledTimes(1);

    const onPendingChange = vi.fn();
    const { result } = renderHook(() => useNewBuild(process, false, onPendingChange));
    act(() => result.current());

    // The real create+navigate must run — NOT deferred to a later send. This
    // is what keeps a sibling surface (Terminal view mode), which reads the
    // same dock URL, from reusing the old already-used session when the user
    // switches there before typing anything.
    await waitFor(() =>
      expect(mocks.createProcess).toHaveBeenCalledWith(
        expect.objectContaining({
          projectId: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
          workdir: '/workspace',
        }),
      ),
    );
    expect(mocks.createProcess.mock.calls[0][0]).not.toHaveProperty('model');
    expect(mocks.continueProcess).not.toHaveBeenCalled();
    // Pending is held until the process is created and the URL rebound.
    await waitFor(() => expect(onPendingChange.mock.calls).toEqual([[true], [false]]));
  });

  it('New from the terminal pane: the chat that first mounts while New is pending is the new session, left unblanked', () => {
    // On the terminal pane no chat is mounted. New rebinds the URL while still
    // pending, so the chat mounts already bound to the NEW session; blanking it
    // would force the first send into yet another session.
    const view = render(<VibeChatPane process={hostProcess()} newSessionPending />);
    view.rerender(<VibeChatPane process={hostProcess()} newSessionPending={false} />);
    expect(mocks.startNewSession).not.toHaveBeenCalled();
  });

  it('offers the way out of Vibe in its settings only where the bar has no Vibe switch', () => {
    const view = render(<VibeChatPane process={hostProcess()} />);
    expect(mocks.panelProps?.settingsActions).toBeNull();

    mocks.vibeOnlyAgent = { vibe_only: true };
    view.rerender(<VibeChatPane process={hostProcess()} />);
    render(<>{mocks.panelProps?.settingsActions as React.ReactNode}</>);

    const row = screen.getByRole('checkbox', { name: 'Vibe mode' });
    expect(row.getAttribute('aria-checked')).toBe('true');
    fireEvent.click(row);
    expect(mocks.exitVibe).toHaveBeenCalledWith(hostProcess().id);
  });

  it('offers exactly start new, continue, and cancel outcomes', () => {
    render(<VibeChatPane process={hostProcess()} />);
    fireEvent.click(screen.getByTestId('switch-worker'));

    const dialog = screen.getByTestId('vibe-worker-switch-dialog');
    expect(
      within(dialog)
        .getAllByRole('button')
        .map((button) => button.textContent),
    ).toEqual(['Cancel', 'Start new', 'Continue this conversation']);
  });

  it('switches an empty chat straight to the new worker — nothing to continue, no question', async () => {
    render(<VibeChatPane process={hostProcess()} />);
    fireEvent.click(screen.getByTestId('switch-worker-empty'));

    expect(screen.queryByTestId('vibe-worker-switch-dialog')).toBeNull();
    await waitFor(() =>
      expect(mocks.createProcess).toHaveBeenCalledWith(expect.objectContaining({ workerType: 'copilot' })),
    );
    expect(mocks.createProcess.mock.calls[0][0]).not.toHaveProperty('model');
    expect(mocks.continueProcess).not.toHaveBeenCalled();
  });

  it('a worker switch that fails in an empty chat is not tried again by itself', async () => {
    mocks.createProcess.mockRejectedValue(new Error('no worker binary'));
    render(<VibeChatPane process={hostProcess()} />);
    fireEvent.click(screen.getByTestId('switch-worker-empty'));
    await waitFor(() => expect(mocks.createProcess).toHaveBeenCalled());
    await act(() => new Promise((r) => setTimeout(r, 20)));
    expect(mocks.createProcess).toHaveBeenCalledTimes(1);
    mocks.createProcess.mockResolvedValue({});
  });

  it('starts a blank selected-worker chat with the source target', async () => {
    render(<VibeChatPane process={hostProcess()} />);
    fireEvent.click(screen.getByTestId('switch-worker'));
    fireEvent.click(screen.getByRole('button', { name: 'Start new' }));

    await waitFor(() =>
      expect(mocks.createProcess).toHaveBeenCalledWith(
        expect.objectContaining({
          workerType: 'codex',
          targetVfsPath: mocks.sourceProcess.target_typeid_str,
        }),
      ),
    );
    expect(mocks.continueProcess).not.toHaveBeenCalled();
  });

  it('continues from the exact callback source process', async () => {
    render(<VibeChatPane process={hostProcess()} />);
    fireEvent.click(screen.getByTestId('switch-worker'));
    fireEvent.click(screen.getByRole('button', { name: 'Continue this conversation' }));

    await waitFor(() =>
      expect(mocks.continueProcess).toHaveBeenCalledWith(
        expect.objectContaining({
          sourceProcess: mocks.sourceProcess,
          workerType: 'codex',
          targetVfsPath: mocks.sourceProcess.target_typeid_str,
        }),
      ),
    );
    expect(mocks.continueProcess.mock.calls[0][0]).not.toHaveProperty('model');
    expect(mocks.createProcess).not.toHaveBeenCalled();
  });

  it('cancels without creating or continuing a process', () => {
    render(<VibeChatPane process={hostProcess()} />);
    fireEvent.click(screen.getByTestId('switch-worker'));
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    expect(screen.queryByTestId('vibe-worker-switch-dialog')).toBeNull();
    expect(mocks.createProcess).not.toHaveBeenCalled();
    expect(mocks.continueProcess).not.toHaveBeenCalled();
  });
});

function hostProcess(): AgenticProcess {
  return {
    id: '5e11aaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    target_typeid_str: 'markdown-aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
    typeId: null,
  } as AgenticProcess;
}
