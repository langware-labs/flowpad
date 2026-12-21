/**
 * A help request and its diagnosis are one card: a status chip, the issue in full, the root cause and the fix,
 * and only the actions that apply -- Fix when the diagnosis can apply its fix here, Ask for help, Done.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const sdk = vi.hoisted(() => ({
  diagnosis: vi.fn(),
  held: vi.fn(),
  report: vi.fn(),
  fix: vi.fn(),
  archive: vi.fn(),
  landed: [] as unknown[],
}));
vi.mock('@sdk/react/hooks', async (orig) => ({
  ...(await orig<typeof import('@sdk/react/hooks')>()),
  useEntitiesQuery: () => ({ data: sdk.landed }),
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openShellProcess: vi.fn() }, currentDock: null }),
}));
vi.mock('@sdk', async (orig) => ({
  ...(await orig<typeof import('@sdk')>()),
  helpRequestDiagnosis: sdk.diagnosis,
  helpRequestHeld: sdk.held,
  helpRequestReport: sdk.report,
  helpRequestFix: sdk.fix,
  archiveConversation: sdk.archive,
}));
import { DiagnosisCard } from '@src/components/conversation/DiagnosisCard';
import { useDiagnosisLinks } from '@src/notifications/alerts-store';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  sdk.landed = [];
});

const CONV = 'c0000001-0000-4000-8000-000000000001';
const answer = (over: Record<string, unknown> = {}, diagnosis: Record<string, unknown> = {}) => ({
  state: 'open',
  availability: 'ready',
  finding: '',
  issue: '1 project without a folder',
  request: '1 project without a folder\nTheir folders were deleted or moved.',
  diagnosing: false,
  diagnosis: {
    status: 'needs_action',
    cause: 'project',
    cause_asset: '',
    title: 'The folder of demo was deleted',
    summary: 's',
    rca: 'Its path is gone.',
    fix: 'Remove the entry.',
    local_fix: false,
    bug: null,
    findings: [],
    ...diagnosis,
  },
  reportable: false,
  reported: false,
  desk: 'Flowpad support',
  pass_on: '',
  worker_process_id: 'p1',
  worker_process_name: 'flow diagnose · 1 project',
  ...over,
});

describe('DiagnosisCard', () => {
  it('says the status, the whole issue, the root cause and the fix, and folds the rest', async () => {
    sdk.held.mockResolvedValue({ items: [], private: true });
    sdk.diagnosis.mockResolvedValue(answer());
    render(<DiagnosisCard conversationId={CONV} isMine />);

    expect(await screen.findByTestId('diagnosis-status')).toHaveTextContent('Open');
    expect(screen.getByTestId('diagnosis-issue').textContent).toBe(
      '1 project without a folder\nTheir folders were deleted or moved.',
    );
    expect(screen.getByText('The folder of demo was deleted')).toBeInTheDocument();
    expect(screen.getByText('Suggested fix').nextSibling).toHaveTextContent('Remove the entry.');
    expect(screen.getByTestId('diagnosis-open-session')).toHaveTextContent('flow diagnose · 1 project');
    expect(screen.queryByTestId('diagnosis-details')).toBeNull();
    expect(screen.queryByTestId('diagnosis-fix')).toBeNull(); // no local fix: no Fix

    fireEvent.click(screen.getByTestId('diagnosis-details-toggle'));
    expect(screen.getByTestId('diagnosis-details')).toHaveTextContent('Its path is gone.');
    expect(screen.getAllByText('Remove the entry.')).toHaveLength(1); // said once, not again under Details
  });

  it('says no status once someone was asked: the conversation says whose turn it is', async () => {
    sdk.diagnosis.mockResolvedValue(answer({ state: 'help_requested', reported: true }));
    render(<DiagnosisCard conversationId={CONV} isMine />);

    expect(await screen.findByText('Suggested fix')).toBeInTheDocument();
    expect(screen.queryByTestId('diagnosis-status')).toBeNull();
  });

  it('offers Fix only when the diagnosis can apply its fix here, and Ask for help opens the support request', async () => {
    sdk.held.mockResolvedValue({ items: [], private: true });
    sdk.diagnosis.mockResolvedValue(answer({}, { local_fix: true }));
    sdk.fix.mockResolvedValue(undefined);
    sdk.report.mockResolvedValue({});
    render(<DiagnosisCard conversationId={CONV} isMine />);

    fireEvent.click(await screen.findByTestId('diagnosis-fix'));
    await waitFor(() => expect(sdk.fix).toHaveBeenCalledWith(CONV));
    fireEvent.click(screen.getByTestId('diagnosis-ask'));
    await waitFor(() => expect(sdk.report).toHaveBeenCalledWith(CONV));
  });

  it('Done archives the conversation and settles the entry it was started from', async () => {
    sdk.held.mockResolvedValue({ items: [], private: true });
    sdk.diagnosis.mockResolvedValue(answer());
    sdk.archive.mockResolvedValue({});
    render(<DiagnosisCard conversationId={CONV} isMine />);

    fireEvent.click(await screen.findByTestId('diagnosis-done'));

    await waitFor(() => expect(sdk.archive).toHaveBeenCalledWith({ conversation_id: CONV }));
    expect(useDiagnosisLinks.getState().done).toContain(CONV);
  });

  it.each([
    ['fixed', 'Fixed'],
    ['done', 'Done'],
    ['diagnosing', 'Diagnosing'],
  ])('in state %s the chip says %s and no Fix is offered', async (state, chip) => {
    sdk.held.mockResolvedValue({ items: [], private: true });
    sdk.diagnosis.mockResolvedValue(answer({ state }, { local_fix: true }));
    render(<DiagnosisCard conversationId={CONV} isMine />);

    expect(await screen.findByTestId('diagnosis-status')).toHaveTextContent(chip);
    expect(screen.queryByTestId('diagnosis-fix')).toBeNull();
  });

  it("a received request reads its diagnosis again when the message's body lands", async () => {
    sdk.diagnosis.mockResolvedValueOnce({
      ...answer({ state: 'help_requested', availability: 'on_its_way' }),
      diagnosis: null,
    });
    const { rerender } = render(<DiagnosisCard conversationId={CONV} isMine={false} />);
    expect(await screen.findByTestId('diagnosis-availability')).toHaveTextContent('On its way');

    // The body says it is here while its files are still being written: too early to find the diagnosis.
    const file = { attachment_type: 'file', data: 'data/diagnosis.value.json' };
    sdk.landed = [{ id: 'm1', attachment: [file], body_downloaded: true, body_missing_attachments: [file] }];
    rerender(<DiagnosisCard conversationId={CONV} isMine={false} />);
    expect(sdk.diagnosis).toHaveBeenCalledTimes(1);

    sdk.diagnosis.mockResolvedValueOnce(answer({ state: 'help_requested' }));
    sdk.landed = [{ id: 'm1', attachment: [file], body_downloaded: true, body_missing_attachments: [] }];
    rerender(<DiagnosisCard conversationId={CONV} isMine={false} />);
    expect(await screen.findByText('The folder of demo was deleted')).toBeInTheDocument();
    expect(screen.getByTestId('diagnosis-availability')).toHaveTextContent('Ready');
  });

  it.each([
    ['not_requested', 'Not requested'],
    ['failed', 'Could not run'],
  ])('%s: says none will come, with no root cause', async (availability, label) => {
    sdk.diagnosis.mockResolvedValue({ ...answer({ state: 'help_requested', availability }), diagnosis: null });
    render(<DiagnosisCard conversationId={CONV} isMine={false} />);
    expect(await screen.findByTestId('diagnosis-availability')).toHaveTextContent(label);
    expect(screen.queryByText('Root cause')).toBeNull();
  });

  it('a diagnosis whose details were not shared still says its finding', async () => {
    sdk.diagnosis.mockResolvedValue({ ...answer({ finding: 'This is a Flowpad bug' }), diagnosis: null });
    render(<DiagnosisCard conversationId={CONV} isMine={false} />);
    expect(await screen.findByText('This is a Flowpad bug')).toBeInTheDocument();
  });
});
