/**
 * ↻ in the Stream Inbox: the toolbar becomes one block saying how far the press got, and its list says, per
 * channel, where the read is, the time it used against its limit, and what it brought — read off the engine's
 * `ingest.read_progress` values only. A stop by the limit and a stop by the person are one row shape.
 */
import { act, cleanup, fireEvent, render, renderHook, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { EventBus, type ReadProgress } from '@sdk';
import { fakeSource } from './fake-source';
import {
  ReadList,
  RefreshStatus,
  outcomeOf,
  refreshSummary,
  type RefreshBatch,
} from '@src/components/stream-inbox-view/RefreshStatus';
import { useChannelReads } from '@src/components/stream-inbox-view/useChannelReads';

afterEach(cleanup);

const PRESSED = '2026-12-08T10:00:00.000Z';
const ago = (s: number) => new Date(Date.now() - s * 1000).toISOString();

const read = (source_id: string, over: Partial<ReadProgress> = {}): ReadProgress => ({
  source_id,
  provider: 'gmail',
  run_id: `run-${source_id}`,
  trigger: 'pull',
  stage: 'fetching',
  started_at: ago(22),
  ended_at: null,
  limit_s: 30,
  page: 0,
  checked: 37,
  in_use: 0,
  worker_id: null,
  result: null,
  reason: null,
  stopped_in: null,
  error_code: null,
  error_detail: null,
  seconds: null,
  ...over,
});
const ended = (source_id: string, over: Partial<ReadProgress>) =>
  read(source_id, { ended_at: '2026-12-08T10:00:05.000Z', seconds: 0.7, ...over });

const help = fakeSource('Flowpad Support', 'helpdesk');
// Its own id: `fakeSource` keys on the first letter, which Gmail shares.
const github = fakeSource('GitHub PRs', 'github_pr', { id: '00000099-0000-4000-8000-000000000000' });
const gmail = fakeSource('Gmail', 'gmail');
const linkedin = fakeSource('LinkedIn', 'agent');
const all = [help, github, gmail, linkedin];
const batch: RefreshBatch = new Map(all.map((s) => [s.id, PRESSED]));

const actions = () => ({
  specFor: () => undefined,
  onPull: vi.fn(),
  onStop: vi.fn(),
  onChangeLimit: vi.fn(),
  onOpenWorker: vi.fn(),
  onSeeAll: vi.fn(),
});

describe('outcomeOf', () => {
  it('a read that ended before the press is still this press running; one after it is its outcome', () => {
    expect(outcomeOf(ended('a', { stage: 'done', ended_at: '2026-12-08T09:59:00.000Z' }), PRESSED)).toBe('running');
    expect(outcomeOf(ended('a', { stage: 'done' }), PRESSED)).toBe('done');
    expect(outcomeOf(ended('a', { stage: 'stopped', reason: 'user' }), PRESSED)).toBe('stopped');
    expect(outcomeOf(ended('a', { stage: 'stopped', reason: 'timeout' }), PRESSED)).toBe('timeout');
    expect(outcomeOf(ended('a', { stage: 'failed' }), PRESSED)).toBe('failed');
  });
});

describe('the status block', () => {
  const block = (reads: Record<string, ReadProgress>) => {
    render(<RefreshStatus summary={refreshSummary(batch, reads, all)} onSeen={vi.fn()} {...actions()} />);
    return screen.getByTestId('stream-inbox-refresh-status').textContent;
  };
  it('counts finished channels and names the ones still reading', () => {
    expect(block({})).toBe('Checking 4 channels · 0 of 4');
    cleanup();
    const twoDone = {
      [help.id]: ended(help.id, { stage: 'done' }),
      [github.id]: ended(github.id, { stage: 'done' }),
    };
    expect(block(twoDone)).toBe('2 of 4 · Gmail, LinkedIn still reading');
    cleanup();
    const allDone = Object.fromEntries(all.map((s) => [s.id, ended(s.id, { stage: 'done' })]));
    expect(block(allDone)).toBe('Done');
  });
  it('ends with what was stopped or did not answer — and stays after the others finished', () => {
    const base = {
      [help.id]: ended(help.id, { stage: 'done' }),
      [github.id]: ended(github.id, { stage: 'done' }),
    };
    expect(block({ ...base, [gmail.id]: ended(gmail.id, { stage: 'stopped', reason: 'user' }) })).toBe(
      '3 of 4 · Gmail stopped',
    );
    cleanup();
    const timedOut = { ...base, [gmail.id]: ended(gmail.id, { stage: 'stopped', reason: 'timeout' }) };
    expect(block(timedOut)).toBe('3 of 4 · Gmail did not answer');
    cleanup();
    expect(block({ ...timedOut, [linkedin.id]: ended(linkedin.id, { stage: 'done' }) })).toBe(
      'Done · Gmail did not answer',
    );
  });
});

describe('the read list', () => {
  const list = (reads: Record<string, ReadProgress>, a = actions()) => {
    render(<ReadList summary={refreshSummary(batch, reads, all)} {...a} />);
    const rows = screen.getAllByTestId('refresh-channel-row');
    return { a, row: (i: number) => within(rows[i]), rows };
  };

  it('a running row: its stage, page, time used against its limit, and ✕ Stop', () => {
    const { a, row } = list({ [gmail.id]: read(gmail.id, { page: 0, checked: 37 }) });
    expect(row(2).getByTestId('refresh-channel-stage').textContent).toBe('Fetching');
    expect(row(2).getByTestId('refresh-channel-detail').textContent).toBe('Page 1 · 37 checked so far');
    expect(row(2).getByTestId('refresh-channel-clock').textContent).toBe('0:22 / 0:30');
    fireEvent.click(row(2).getByTestId('refresh-channel-stop'));
    expect(a.onStop).toHaveBeenCalledWith(gmail);
    cleanup();
    // Pulled again: until the new run reports, the last one's clock is not shown as this read's.
    const before = ended(gmail.id, { stage: 'stopped', reason: 'user', started_at: ago(40), ended_at: ago(30) });
    render(<ReadList summary={refreshSummary(new Map([[gmail.id, ago(1)]]), { [gmail.id]: before }, all)} {...a} />);
    expect(screen.getByTestId('refresh-channel-stage').textContent).toBe('Connecting');
    expect(screen.getByTestId('refresh-channel-clock').textContent).toBe('0:00 / 0:30');
  });

  it('an agent read waits for a free worker, then reads with its worker one click away', () => {
    const queued = read(linkedin.id, { provider: 'agent', stage: 'queued', in_use: 2, limit_s: 120, started_at: null });
    let view = list({ [linkedin.id]: queued });
    expect(view.row(3).getByTestId('refresh-channel-stage').textContent).toBe('Waiting for a free worker');
    expect(view.row(3).getByTestId('refresh-channel-detail').textContent).toBe(
      '2 in use · the limit starts when one is free',
    );
    expect(view.row(3).getByTestId('refresh-channel-clock').textContent).toBe('0:00 / 2:00');
    cleanup();
    const working = read(linkedin.id, { provider: 'agent', limit_s: 120, started_at: ago(35), worker_id: 'p-1' });
    view = list({ [linkedin.id]: working });
    expect(view.row(3).getByTestId('refresh-channel-stage').textContent).toBe('Worker reading');
    expect(view.row(3).getByTestId('refresh-channel-clock').textContent).toBe('0:35 / 2:00');
    fireEvent.click(view.row(3).getByTestId('refresh-channel-open-worker'));
    expect(view.a.onOpenWorker).toHaveBeenCalledWith('p-1');
  });

  it('a stop by you and a stop by the limit are one row: where it stopped, nothing saved, its limit to change', () => {
    for (const [reason, stage] of [
      ['user', 'Stopped by you'],
      ['timeout', 'No answer in 0:30'],
    ] as const) {
      const { a, row, rows } = list({
        [gmail.id]: ended(gmail.id, { stage: 'stopped', reason, stopped_in: 'fetching', seconds: 30 }),
      });
      expect(rows[2].className).toContain('border-destructive');
      expect(row(2).getByTestId('refresh-channel-stage').textContent).toBe(stage);
      expect(row(2).getByTestId('refresh-channel-detail').textContent).toBe(
        'Stopped while fetching page 1 · nothing saved',
      );
      fireEvent.click(row(2).getByTestId('refresh-channel-limit'));
      expect(a.onChangeLimit).toHaveBeenCalledWith(gmail);
      fireEvent.click(row(2).getByTestId('refresh-channel-pull'));
      expect(a.onPull).toHaveBeenCalledWith(gmail);
      cleanup();
    }
  });

  it('a finished row says what it brought and how long it took', () => {
    const { row } = list({
      [github.id]: ended(github.id, {
        stage: 'done',
        seconds: 2.4,
        result: { created: 1, updated: 0, unchanged: 6, removed: 0 },
      }),
    });
    expect(row(1).getByTestId('refresh-channel-stage').textContent).toBe('1 new');
    expect(row(1).getByTestId('refresh-channel-detail').textContent).toBe('1 new · 6 unchanged');
    expect(row(1).getByTestId('refresh-channel-clock').textContent).toBe('2.4s');
  });
});

describe('useChannelReads', () => {
  it("follows each channel's progress events, and a late event never undoes a read's end", () => {
    vi.spyOn(gmail, 'readStatus').mockResolvedValue(null);
    const { result } = renderHook(() => useChannelReads([gmail]));
    const emit = (value: ReadProgress) =>
      act(() => void EventBus.emit('ingest.gmail.sync.progress', `data_source:${gmail.id}`, { ...value }));
    emit(read(gmail.id));
    expect(result.current[gmail.id].stage).toBe('fetching');
    emit(ended(gmail.id, { stage: 'stopped', reason: 'user' }));
    emit(read(gmail.id, { page: 3 }));
    expect(result.current[gmail.id].stage).toBe('stopped');
    emit(read(gmail.id, { run_id: 'next' }));
    expect(result.current[gmail.id].run_id).toBe('next');
  });
});
