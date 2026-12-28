import { type ReactNode, useEffect, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { RefreshCw, SquareTerminal, X } from 'lucide-react';
import type { DataDriver, DataSource, ReadProgress } from '@sdk';
import { cn } from '@src/lib/utils';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { useSourceGlyphs } from '@src/components/data-sources/SourceGlyph';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { isFinished } from './useChannelReads';

/** One ↻ press: which channels it asked to read, and when the engine took each request (server time). */
export type RefreshBatch = ReadonlyMap<string, string>;

/** How a channel's read in this batch stands. `running` until a read ends after the request was taken. */
export type ReadOutcome = 'running' | 'done' | 'stopped' | 'timeout' | 'failed';

export interface ChannelReadState {
  source: DataSource;
  read: ReadProgress | null;
  outcome: ReadOutcome;
}

export interface RefreshSummary {
  rows: ChannelReadState[];
  total: number;
  finished: number;
  /** The channels that ended stopped, past their limit or failed: the block stays until they are seen. */
  troubled: ChannelReadState[];
  running: ChannelReadState[];
}

const name = (source: DataSource) => source.name || source.provider;

export function outcomeOf(read: ReadProgress | null | undefined, requestedAt: string): ReadOutcome {
  // A read counts for this press when it ended after the engine took the request.
  if (!read || !isFinished(read) || !read.ended_at || Date.parse(read.ended_at) < Date.parse(requestedAt)) {
    return 'running';
  }
  if (read.stage === 'stopped') return read.reason === 'user' ? 'stopped' : 'timeout';
  return read.stage === 'failed' ? 'failed' : 'done';
}

export function refreshSummary(
  batch: RefreshBatch,
  reads: Record<string, ReadProgress>,
  sources: DataSource[],
): RefreshSummary {
  const rows = sources
    .filter((source) => source.id && batch.has(source.id))
    .map((source) => {
      const read = reads[source.id] ?? null;
      return { source, read, outcome: outcomeOf(read, batch.get(source.id)!) };
    });
  const running = rows.filter((row) => row.outcome === 'running');
  return {
    rows,
    total: rows.length,
    finished: rows.length - running.length,
    troubled: rows.filter((row) => row.outcome !== 'running' && row.outcome !== 'done'),
    running,
  };
}

/** `m:ss`. */
export function clock(seconds: number | null | undefined): string {
  const whole = Math.max(0, Math.floor(seconds ?? 0));
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}

const elapsedOf = (read: ReadProgress | null, now: number): number =>
  read?.started_at ? Math.max(0, (now - Date.parse(read.started_at)) / 1000) : 0;

function useNow(ticking: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!ticking) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [ticking]);
  return now;
}

interface Actions {
  specFor: (provider: string) => DataDriver | undefined;
  onPull: (source: DataSource) => void;
  onStop: (source: DataSource) => void;
  onChangeLimit: (source: DataSource) => void;
  onOpenWorker: (workerId: string) => void;
  onSeeAll: () => void;
}

/**
 * The toolbar while channels are read: one block saying how far the press got, which opens the read list.
 * The parent shows it from the press until every channel answered — or, when one was stopped, ran past its
 * limit or failed, until the list has been opened (`onSeen`).
 */
export function RefreshStatus({
  summary,
  onSeen,
  ...actions
}: Actions & { summary: RefreshSummary; onSeen: () => void }) {
  const { t } = useLingui();
  const [open, setOpen] = useState(false);
  const { total, finished, troubled, running } = summary;
  const done = running.length === 0;
  const trouble = troubled[0];
  const troubleText = trouble
    ? {
        stopped: t`${name(trouble.source)} stopped`,
        timeout: t`${name(trouble.source)} did not answer`,
        failed: t`${name(trouble.source)} failed`,
      }[trouble.outcome as 'stopped' | 'timeout' | 'failed']
    : '';
  const stillReading = running.map((row) => name(row.source)).join(', ');
  const text = done
    ? troubleText
      ? t`Done · ${troubleText}`
      : t`Done`
    : finished === 0
      ? t`Checking ${total} channels · 0 of ${total}`
      : troubleText
        ? t`${finished} of ${total} · ${troubleText}`
        : t`${finished} of ${total} · ${stillReading} still reading`;
  const width = total ? Math.max(6, Math.round((finished / total) * 100)) : 6;
  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (!next && done) onSeen();
      }}
    >
      <PopoverTrigger asChild>
        <button
          type="button"
          className="inline-flex h-7 items-center gap-2 whitespace-nowrap rounded-md border px-2.5 text-xs font-medium hover:bg-accent"
          data-testid="stream-inbox-refresh-status"
          title={t`Show each channel`}
        >
          <RefreshCw className={cn('size-3.5', !done && 'animate-spin')} aria-hidden />
          <span>{text}</span>
          <span className="block h-1 w-16 overflow-hidden rounded-full bg-muted">
            <span
              className={cn('block h-full', trouble ? 'bg-destructive' : 'bg-primary')}
              style={{ width: `${width}%` }}
            />
          </span>
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-[22rem] p-0" onFocusOutside={(e) => e.preventDefault()}>
        <ReadList summary={summary} {...actions} />
      </PopoverContent>
    </Popover>
  );
}

/** One row per channel of the press: where its read is, the time it used against its limit, and what it brought. */
export function ReadList({ summary, onSeeAll, ...actions }: Actions & { summary: RefreshSummary }) {
  const { t } = useLingui();
  const now = useNow(summary.running.length > 0);
  const { total, finished } = summary;
  return (
    <div data-testid="refresh-read-list">
      <div className="px-3 pb-1 pt-2.5 font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
        {finished < total
          ? t`Checking channels · ${finished} of ${total} done`
          : t`Checked channels · ${total} of ${total} done`}
      </div>
      {summary.rows.map((row) => (
        <ReadRow key={row.source.id} row={row} now={now} {...actions} />
      ))}
      <button
        type="button"
        className="w-full border-t border-border/60 px-3 py-2 text-start text-xs text-primary hover:bg-accent"
        onClick={onSeeAll}
        data-testid="attached-channels-see-all"
      >
        {t`See all sources`}
      </button>
    </div>
  );
}

function ReadRow({
  row,
  now,
  specFor,
  onPull,
  onStop,
  onChangeLimit,
  onOpenWorker,
}: Omit<Actions, 'onSeeAll'> & { row: ChannelReadState; now: number }) {
  const { t } = useLingui();
  const { source, read, outcome } = row;
  const title = name(source);
  const { Base, Badge } = useSourceGlyphs()(specFor(source.provider), source.channel, source.id);
  const limit = read?.limit_s ?? null;
  // Until the new run reports, `read` is the previous one: its clock is not this read's.
  const used = outcome === 'running' ? (read && !isFinished(read) ? elapsedOf(read, now) : 0) : (read?.seconds ?? 0);
  const red = outcome === 'stopped' || outcome === 'timeout' || outcome === 'failed';
  const result = read?.result;

  let label: string;
  let detail = '';
  let side = '';
  if (outcome === 'running') {
    const stage = read && !isFinished(read) ? read.stage : 'connecting';
    label = {
      queued: t`Waiting for a free worker`,
      connecting: t`Connecting`,
      fetching: read?.worker_id ? t`Worker reading` : t`Fetching`,
      saving: t`Saving`,
    }[stage as 'queued' | 'connecting' | 'fetching' | 'saving'];
    if (stage === 'queued') detail = t`${read?.in_use ?? 0} in use · the limit starts when one is free`;
    else if (stage === 'fetching' && read?.worker_id) detail = t`Worker started · reading new messages`;
    else if (stage === 'fetching')
      detail = t`Page ${Math.max(1, read?.page ?? 0)} · ${read?.checked ?? 0} checked so far`;
    side = limit ? `${clock(stage === 'queued' ? 0 : used)} / ${clock(limit)}` : clock(used);
  } else if (outcome === 'done') {
    label = result?.created ? t`${result.created} new` : t`Up to date`;
    detail = t`${result?.created ?? 0} new · ${result?.unchanged ?? 0} unchanged`;
    side = `${(read?.seconds ?? 0).toFixed(1)}s`;
  } else {
    label = {
      stopped: t`Stopped by you`,
      timeout: t`No answer in ${clock(limit)}`,
      failed: t`Failed`,
    }[outcome];
    const where = read?.stopped_in;
    detail =
      outcome === 'failed'
        ? read?.error_detail || t`The read failed`
        : where === 'fetching'
          ? t`Stopped while fetching page ${(read?.page ?? 0) + 1} · nothing saved`
          : where === 'queued'
            ? t`Stopped while waiting · nothing saved`
            : t`Stopped while connecting · nothing saved`;
    side = t`retry in ${retryMinutes(source)} min`;
  }
  const running = outcome === 'running';
  const showBar = limit && (running ? read?.stage !== 'queued' && read?.started_at : red && outcome !== 'failed');
  return (
    <div
      className={cn(
        'flex items-start gap-2.5 py-2 text-[13px]',
        red ? 'mx-2 my-1 rounded border border-destructive bg-destructive/10 px-1.5' : 'px-3',
      )}
      data-testid="refresh-channel-row"
      data-outcome={outcome}
      data-provider={source.provider}
    >
      <IconWithBadge Base={Base} Badge={Badge} className="mt-0.5 size-4 shrink-0" />
      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-2">
          <span className="truncate">{title}</span>
          <span
            className={cn('shrink-0 text-[11px]', red ? 'font-medium text-foreground' : 'text-muted-foreground')}
            data-testid="refresh-channel-stage"
          >
            {label}
          </span>
        </div>
        {showBar && (
          <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-muted">
            <div
              className={cn('h-full', red ? 'bg-destructive' : 'bg-primary')}
              style={{ width: `${Math.min(100, Math.round((used / limit) * 100))}%` }}
            />
          </div>
        )}
        <div className="mt-0.5 flex justify-between gap-2 text-[11px] text-muted-foreground">
          <span className="truncate" data-testid="refresh-channel-detail">
            {detail}
          </span>
          <span className="shrink-0 tabular-nums" data-testid="refresh-channel-clock">
            {side}
          </span>
        </div>
        {(outcome === 'stopped' || outcome === 'timeout') && (
          <div className="mt-0.5 text-[11px] text-muted-foreground">
            {t`${title} limit ${clock(limit)}`} ·{' '}
            <button
              type="button"
              className="underline"
              onClick={() => onChangeLimit(source)}
              data-testid="refresh-channel-limit"
            >
              {t`Change`}
            </button>
          </div>
        )}
      </div>
      {running && read?.worker_id && (
        <RowButton
          label={t`Open worker`}
          onClick={() => onOpenWorker(read.worker_id!)}
          testid="refresh-channel-open-worker"
        >
          <SquareTerminal className="size-3.5" />
        </RowButton>
      )}
      {running ? (
        <RowButton label={t`Stop reading ${title}`} onClick={() => onStop(source)} testid="refresh-channel-stop">
          <X className="size-3.5" />
        </RowButton>
      ) : (
        <RowButton label={t`Pull ${title} now`} onClick={() => onPull(source)} testid="refresh-channel-pull">
          <RefreshCw className="size-3.5" />
        </RowButton>
      )}
    </div>
  );
}

function RowButton({
  label,
  onClick,
  testid,
  children,
}: {
  label: string;
  onClick: () => void;
  testid: string;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      className="shrink-0 rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
      title={label}
      aria-label={label}
      onClick={onClick}
      data-testid={testid}
    >
      {children}
    </button>
  );
}

/** When the next check reads this channel again: its scheduled poll, else its interval. */
function retryMinutes(source: DataSource): number {
  const next = source.next_poll_at ? Date.parse(source.next_poll_at) - Date.now() : NaN;
  const seconds = Number.isFinite(next) && next > 0 ? next / 1000 : source.poll_interval_seconds || 300;
  return Math.max(1, Math.round(seconds / 60));
}
