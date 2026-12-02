import { Trans, useLingui } from '@lingui/react/macro';
import type { BrowserStatus, BrowserTransportStatus, IBrowser, IBrowserTransport, SessionBrowser } from '@sdk';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@src/components/ui/dropdown-menu';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { useProjectLocation } from '@src/hooks/use-project-location';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { cn } from '@src/lib/utils';
import { lucideByName } from '@src/lib/lucide-by-name';
import { formatDay } from '@src/utils/format-time-ago';
import { InlineRenameInput } from '@src/components/browseable-tree/InlineRenameInput';
import { useInlineRename } from '@src/components/browseable-tree/use-inline-rename';
import { Check, Globe, MoreHorizontal } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';

const POLL_MS = 5000;
/** A browser call this recent counts as "in use". */
const LIVE_MS = 15000;

export type ChipState = 'idle' | 'live' | 'dropped';

export function chipState(s: BrowserStatus, now: number): ChipState {
  const use = s.last_use;
  if (!use || use.family !== s.effective) return 'idle';
  if (use.failed) return 'dropped';
  const at = use.at ? Date.parse(use.at) : NaN;
  return Number.isFinite(at) && now - at < LIVE_MS ? 'live' : 'idle';
}

function useBrowserStatus() {
  const { project } = useProjectLocation();
  const { currentDock } = useDockNavigation();
  const processId =
    currentDock && DockPointer.isSessionView(currentDock.viewType) && DockPointer.isAgenticProcessPointer(currentDock.pointer)
      ? DockPointer.extractAgenticProcessId(currentDock.pointer!)
      : undefined;
  const [status, setStatus] = useState<BrowserStatus | null>(null);
  const refresh = useCallback(async () => {
    if (!project) return setStatus(null);
    try {
      setStatus(await project.browserStatus(processId));
    } catch {
      setStatus(null);
    }
  }, [project, processId]);
  useEffect(() => {
    void refresh();
    // A hidden tab shows nothing: skip its polls, catch up when it is shown again.
    const tick = () => {
      if (!document.hidden) void refresh();
    };
    const id = window.setInterval(tick, POLL_MS);
    document.addEventListener('visibilitychange', tick);
    return () => {
      window.clearInterval(id);
      document.removeEventListener('visibilitychange', tick);
    };
  }, [refresh]);
  return { project, processId, status, refresh };
}

export function Row({
  icon,
  name,
  note,
  tone,
  selected,
  disabled,
  action,
  onSelect,
  editing,
  testId,
  below,
  data,
}: {
  /** `data-*` attributes on the row, for what a test or a style reads off it. */
  data?: Record<`data-${string}`, string>;
  /** A second line under the name, for what does not fit beside it. */
  below?: React.ReactNode;
  /** Shown in place of the row's button while its name is being edited. */
  editing?: React.ReactNode;
  icon: React.ReactNode;
  name: React.ReactNode;
  note: React.ReactNode;
  tone: Tone;
  selected?: boolean;
  disabled?: boolean;
  action?: React.ReactNode;
  onSelect?: () => void;
  testId: string;
}) {
  return (
    <div
      data-testid={testId}
      data-selected={selected || undefined}
      {...data}
      className={cn(
        'flex items-center gap-2 border-t px-3 py-1.5 text-xs',
        selected && 'bg-accent',
        // A failing browser: a tinted row with a red edge; its words stay readable.
        tone === 'error' && 'border-s-2 border-s-red-500 bg-red-500/10',
      )}
    >
      {editing}
      <button
        type="button"
        disabled={disabled}
        onClick={onSelect}
        className={cn('flex min-w-0 flex-1 flex-col text-start', disabled && 'opacity-55', editing && 'hidden')}
      >
        <span className="flex min-w-0 items-center gap-1.5 whitespace-nowrap">
          <span className="shrink-0">{icon}</span>
          <span className="font-semibold">{name}</span>
          <span
            className={cn(
              'truncate text-[11px]',
              tone === 'ok' && 'text-green-600 dark:text-green-400',
              tone === 'warn' && 'text-amber-600 dark:text-amber-400',
              tone === 'muted' && 'text-muted-foreground',
            )}
          >
            · {note}
          </span>
        </span>
        {below && (
          <span className="truncate ps-5 text-[11px] text-muted-foreground" data-testid={`${testId}-below`}>
            {below}
          </span>
        )}
      </button>
      {action}
      {selected && <Check className="h-3.5 w-3.5 text-primary" />}
    </div>
  );
}

type Tone = 'ok' | 'warn' | 'muted' | 'error' | 'plain';

const TONE: Record<BrowserTransportStatus, Tone> = {
  live: 'ok',
  idle: 'plain',
  needs_setup: 'muted',
  failed: 'error',
  unsupported: 'muted',
};

/** A transport's state as a row words it. The state is decided once, on the backend. */
function StateNote({ transport, status }: { transport: IBrowserTransport; status: BrowserTransportStatus }) {
  switch (status) {
    case 'live':
      return <Trans>live</Trans>;
    case 'idle':
      return <Trans>ready</Trans>;
    case 'failed':
      return <ErrorChip message={transport.error} />;
    case 'needs_setup':
      if (transport.needs === 'name') return <Trans>setup required</Trans>;
      return transport.needs === 'extension' ? <Trans>no extension</Trans> : <Trans>not installed</Trans>;
    default:
      return <Trans>not for this worker</Trans>;
  }
}

const stopEvent = (e: React.SyntheticEvent) => e.stopPropagation();

/** A failing browser's chip: one word in the row; the whole error opens in a card, headed by
 *  its code when the message starts with one (`BROWSER_DID_NOT_START: ...`). */
function ErrorChip({ message = '' }: { message?: string }) {
  const match = /^([A-Z][A-Z_]+): (.*)$/s.exec(message);
  const [code, detail] = match ? [match[1], match[2]] : ['', message];
  return (
    <Popover>
      <PopoverTrigger asChild>
        <span
          role="button"
          tabIndex={0}
          onClick={stopEvent}
          onKeyDown={stopEvent}
          className="rounded border border-red-500/60 bg-red-500/10 px-1.5 text-[10px] text-foreground"
          data-testid="browser-error-chip"
        >
          <Trans>error</Trans>
        </span>
      </PopoverTrigger>
      <PopoverContent side="right" className="w-72 p-3 text-xs" data-testid="browser-error-card">
        <div className="font-semibold">{code || <Trans>failed</Trans>}</div>
        {detail && <div className="mt-1 break-words text-muted-foreground">{detail}</div>}
      </PopoverContent>
    </Popover>
  );
}

export const smallBtn = 'rounded px-2 py-0.5 text-[11px] border hover:bg-accent';
const iconBtn = 'shrink-0 rounded p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground';
const primaryBtn = 'rounded px-2 py-0.5 text-[11px] bg-primary text-primary-foreground';

/** The row's one button, by what its browser still needs: the person's name for it, then what
 *  its driver installs, then nothing. */
function rowAction(first: IBrowserTransport | undefined): 'setup' | 'install' | 'open' {
  if (first?.needs === 'name') return 'setup';
  return first?.setup === 'needs_setup' && first.install_url ? 'install' : 'open';
}

/** One browser's row: a profile of the person's, or one of Flowpad's own. Its name is the person's
 *  to edit; the id it names never changes. */
function BrowserRow({
  browser,
  selected,
  onSelect,
  onRename,
  onHide,
  onOpen,
  onSetUp,
  onReset,
}: {
  /** Forget all this computer knows about it, so it is set up again from scratch. */
  onReset: () => void;
  /** Start setting the browser up: open it for the person, and ask what to call it. */
  onSetUp: () => void;
  browser: IBrowser;
  selected: boolean;
  onSelect: () => void;
  onRename: (name: string) => Promise<void>;
  /** Take it off the list (true) or put it back; the browser itself is untouched. */
  onHide: (hidden: boolean) => void;
  onOpen: () => void;
}) {
  const { t } = useLingui();
  const rename = useInlineRename(browser.name, onRename);
  const Glyph = lucideByName(browser.icon);
  const testId = `browser-row-${browser.id}`;
  const [first, ...others] = browser.transports;
  const status = first?.status ?? 'unsupported';
  const used = formatDay(browser.last_used);
  const action = rowAction(first);
  return (
    <Row
      testId={testId}
      data={{ 'data-status': status, 'data-setup': first?.setup ?? '', 'data-connection': first?.connection ?? '' }}
      icon={<Glyph className="h-3.5 w-3.5" />}
      name={browser.name}
      note={browser.hidden ? <Trans>hidden</Trans> : first ? <StateNote transport={first} status={status} /> : null}
      tone={browser.hidden ? 'muted' : TONE[status]}
      below={
        (used || others.length > 0) && (
          <span className="flex gap-1.5 whitespace-nowrap">
            {used && <Trans>used {used}</Trans>}
            {/* Reached more than one way: the other ways, by name. */}
            {others.map((other) => (
              <span key={other.kind} data-testid={`${testId}-also-${other.kind}`}>
                <Trans>also {other.kind}</Trans>
              </span>
            ))}
          </span>
        )
      }
      selected={selected}
      disabled={!browser.pickable || browser.hidden}
      onSelect={onSelect}
      editing={
        rename.editing && (
          <InlineRenameInput
            rename={rename}
            ariaLabel={t`Browser name`}
            testId={`${testId}-name-input`}
            className="min-w-0 flex-1 rounded border bg-background px-1.5 py-0.5 font-semibold"
          />
        )
      }
      action={
        browser.hidden ? (
          <button type="button" className={smallBtn} data-testid={`${testId}-show`} onClick={() => onHide(false)}>
            <Trans>Show</Trans>
          </button>
        ) : (
          <>
            {action === 'setup' && (
              <button type="button" className={primaryBtn} data-testid={`${testId}-setup`} onClick={onSetUp}>
                <Trans>Set up</Trans>
              </button>
            )}
            {action === 'install' && (
              <a className={smallBtn} href={first.install_url} target="_blank" rel="noreferrer" data-testid={`${testId}-install`}>
                <Trans>Install</Trans>
              </a>
            )}
            {action === 'open' && (
              <button type="button" className={smallBtn} data-testid={`${testId}-open`} onClick={onOpen}>
                <Trans>Open</Trans>
              </button>
            )}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button type="button" aria-label={t`More for ${browser.name}`} data-testid={`${testId}-more`} className={iconBtn}>
                  <MoreHorizontal className="h-3.5 w-3.5" />
                </button>
              </DropdownMenuTrigger>
              {/* Closing must not hand focus back to the button: Rename puts it in the name field. */}
              <DropdownMenuContent align="end" onCloseAutoFocus={(event) => event.preventDefault()}>
                {action !== 'setup' && (
                  <DropdownMenuItem data-testid={`${testId}-rename`} onSelect={rename.startEditing}>
                    <Trans>Rename</Trans>
                  </DropdownMenuItem>
                )}
                {!selected && (
                  <DropdownMenuItem data-testid={`${testId}-hide`} onSelect={() => onHide(true)}>
                    <Trans>Hide</Trans>
                  </DropdownMenuItem>
                )}
                <DropdownMenuItem data-testid={`${testId}-reset`} onSelect={onReset}>
                  <Trans>Reset setup</Trans>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </>
        )
      }
    />
  );
}

/** Footer chip: the browser this session (or, outside a session, a new session of the project)
 *  uses, why it is that one, and a picker of this computer's browsers. Picking is the person's own
 *  choice for this project on this computer; a session picks it up at its next launch. */
export function BrowserChip() {
  const { t } = useLingui();
  const { project, processId, status, refresh } = useBrowserStatus();
  const { navigation } = useDockNavigation();
  const [open, setOpen] = useState(false);
  // "All" also lists the browsers the person hid, so one can be shown again.
  const [list, setList] = useState<'active' | 'all'>('active');
  // Why the last Open / Set up did not open a window, shown until the next one.
  const [failure, setFailure] = useState('');
  if (!project || !status) return null;

  const state = chipState(status, Date.now());
  const browsers = status.browsers ?? [];
  const inUse = browsers.find((b) => b.id === status.effective_browser);
  // A session's own browser, or the project's default ("" gives the choice back one level up).
  const pick = async (browser: SessionBrowser, session: boolean) => {
    await (session && processId ? project.selectBrowser(processId, browser) : project.setBrowser(browser));
    await refresh();
  };
  const openSetup = async (browser: string) => {
    setFailure('');
    try {
      // Flowpad's own browser answers with its setup page, shown in a Flowpad tab.
      const { url } = await project.openBrowser(browser, true);
      if (url) {
        setOpen(false);
        navigation.openDock(DockPointer.forWebUrl(url));
      }
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error));
    }
  };
  const label = inUse?.name ?? status.effective;
  // No matching browser (or one without an icon): still a browser glyph, never the generic document.
  const Icon = inUse?.icon ? lucideByName(inUse.icon) : Globe;
  const why = status.requested
    ? t`${status.requested} is not for this worker`
    : status.source === 'pick'
      ? t`Your pick on this computer`
      : status.source === 'session'
        ? t`Set for this session`
        : status.source === 'project'
          ? t`Recommended by this project`
          : t`Default`;
  // A connection known for the whole browser only: said once, never on a profile's row.
  const unplaced = browsers.flatMap((b) => b.transports).find((x) => x.scope === 'browser' && x.connection === 'live');

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          data-testid="footer-browser-chip"
          data-state={state}
          data-browser={status.effective}
          aria-label={label}
          title={status.last_use?.url ? `${label} · ${status.last_use.url}` : label}
          className={cn(
            'relative flex shrink-0 items-center gap-1 rounded-sm border border-transparent px-1.5 text-[10px] hover:bg-accent',
            state === 'dropped' && 'border-red-900 text-red-400',
          )}
        >
          <span className="relative inline-flex">
            <Icon className="h-3 w-3" />
            {state !== 'idle' && (
              <span
                className={cn('absolute -end-1 -top-0.5 h-1.5 w-1.5 rounded-full', state === 'live' ? 'bg-green-500' : 'bg-red-500')}
              />
            )}
          </span>
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-[26rem] max-w-[95vw] p-0" data-testid="browser-picker">
        <div className="flex items-center gap-2 px-3 py-2 text-xs">
          <span className="font-semibold">
            <Trans>Browser</Trans>
          </span>
          <SegmentedControl
            options={[
              ['active', t`Active`],
              ['all', t`All`],
            ]}
            value={list}
            onChange={setList}
            testId="browser-list"
          />
          <span className="flex-1" />
          <span className="text-[11px] text-muted-foreground" data-testid="browser-source" data-source={status.source}>
            {why}
          </span>
        </div>
        {failure && (
          <div className="border-t border-red-500/60 bg-red-500/10 px-3 py-1.5 text-[11px]" role="alert" data-testid="browser-open-failed">
            {failure}
          </div>
        )}
        {unplaced && (
          <div className="border-t px-3 py-1.5 text-[11px] text-green-600 dark:text-green-400" data-testid="browser-unplaced">
            <Trans>The {unplaced.kind} is connected. Which profile it is on is not known.</Trans>
          </div>
        )}
        {browsers
          .filter((b) => list === 'all' || !b.hidden)
          .map((b) => (
            <BrowserRow
              key={b.id}
              browser={b}
              selected={b.id === status.effective_browser}
              onSelect={() => void pick(b.id, true)}
              onRename={async (name) => {
                await project.renameBrowser(b.id, name);
                await refresh();
              }}
              onHide={(hidden) => void project.hideBrowser(b.id, hidden).then(refresh)}
              // The setup page opens inside that browser: it names it there and marks it with its id;
              // the list's own poll picks up the name.
              onOpen={() => void openSetup(b.id)}
              onSetUp={() => void openSetup(b.id)}
              onReset={() => void project.resetBrowser(b.id).then(refresh)}
            />
          ))}
        {processId && status.source === 'session' && (
          <button
            type="button"
            data-testid="browser-unselect"
            onClick={() => void pick('', true)}
            className="flex w-full border-t px-3 py-1.5 text-xs text-muted-foreground hover:bg-accent"
          >
            <Trans>Use the project default in this session</Trans>
          </button>
        )}
        {processId && status.effective_browser && status.pick !== status.effective_browser && (
          <button
            type="button"
            data-testid="browser-make-default"
            onClick={() => void pick(status.effective_browser, false)}
            className="flex w-full border-t px-3 py-1.5 text-xs text-muted-foreground hover:bg-accent"
          >
            <Trans>Make this the project default</Trans>
          </button>
        )}
        {status.pick && (
          <button
            type="button"
            data-testid="browser-unpick"
            onClick={() => void pick('', false)}
            className="flex w-full border-t px-3 py-1.5 text-xs text-muted-foreground hover:bg-accent"
          >
            <Trans>Use the project's choice</Trans>
          </button>
        )}
      </PopoverContent>
    </Popover>
  );
}
