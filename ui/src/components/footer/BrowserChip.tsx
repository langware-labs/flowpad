import { Trans, useLingui } from '@lingui/react/macro';
import type { BrowserStatus, IBrowser, SessionBrowser, SessionBrowserLaunch } from '@sdk';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@src/components/ui/dropdown-menu';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { Switch } from '@src/components/ui/switch';
import { useProjectLocation } from '@src/hooks/use-project-location';
import { DockPointer } from '@src/navigation/DockPointer';
import { useCurrentDock, useNavigationActions } from '@src/navigation/useDockNavigation';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { lucideByName } from '@src/lib/lucide-by-name';
import { formatDay, formatTimeAgo } from '@src/utils/format-time-ago';
import { InlineRenameInput } from '@src/components/browseable-tree/InlineRenameInput';
import { useInlineRename } from '@src/components/browseable-tree/use-inline-rename';
import { Check, Circle, CircleAlert, CircleCheck, CircleDashed, EyeOff, Globe, MoreHorizontal, Pencil, TriangleAlert } from 'lucide-react';
import { memo, useCallback, useEffect, useState } from 'react';

const POLL_MS = 5000;
/** A browser call this recent counts as "in use". */
const LIVE_MS = 15000;

export type ChipState = 'idle' | 'live' | 'dropped';

export function chipState(s: BrowserStatus, now: number): ChipState {
  const use = s.last_use;
  if (!use || !s.session.kind || use.family !== s.session.kind) return 'idle';
  if (use.failed) return 'dropped';
  const at = use.at ? Date.parse(use.at) : NaN;
  return Number.isFinite(at) && now - at < LIVE_MS ? 'live' : 'idle';
}

function useBrowserStatus(processId: string | undefined) {
  const { project } = useProjectLocation();
  const started = useAfterPrimaryContent();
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
    if (!started) return;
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
  }, [refresh, started]);
  return { project, processId, status, refresh };
}

export function Row({
  icon,
  name,
  mark,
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
  /** Beside the name, in place of a worded note: a state icon, an edit button. */
  mark?: React.ReactNode;
  note?: React.ReactNode;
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
        <span className="group/name flex min-w-0 items-center gap-1.5 whitespace-nowrap">
          <span className="shrink-0">{icon}</span>
          <span className="truncate font-semibold">{name}</span>
          {mark}
          {note != null && (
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
          )}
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

/** A browser's state as the row's icon; its words are the icon's tooltip. The state is decided
 *  once, on the backend. */
function StateIcon({ browser, testId }: { browser: IBrowser; testId: string }) {
  const { t } = useLingui();
  const mark = (Icon: typeof Circle, label: string, color = 'text-muted-foreground') => (
    <span role="img" aria-label={label} title={label} data-testid={`${testId}-state`} data-hidden={browser.hidden || undefined} className="shrink-0">
      <Icon className={cn('h-3 w-3', color)} />
    </span>
  );
  if (browser.hidden) return mark(EyeOff, t`hidden`);
  if (browser.state === 'failing') return <ErrorChip message={browser.error} />;
  // Running, but a session reported a page failing in it: a warning, its reason on hover.
  if (browser.state === 'connected' && browser.error) return mark(TriangleAlert, browser.error, 'text-amber-600');
  if (browser.state === 'connected') return mark(CircleCheck, t`connected`, 'text-green-600 dark:text-green-400');
  if (browser.state === 'ready') return mark(Circle, t`ready`);
  return mark(CircleDashed, browser.needs === 'name' ? t`setup required` : browser.needs === 'extension' ? t`no extension` : t`not installed`);
}

/** Why a session has no browser, in the menu's words. */
function NoBrowser({ session }: { session: SessionBrowserLaunch }) {
  const name = session.name || session.asked;
  switch (session.reason) {
    case 'worker_cannot_use':
      return <Trans>{name} cannot be used by this session's worker. Select a browser it can use.</Trans>;
    case 'setup_required':
      return <Trans>{name} is not set up yet.</Trans>;
    case 'control_off':
      return <Trans>Browser control is off. Sessions get no browser and no browser instructions.</Trans>;
    case 'not_on_this_computer':
      return <Trans>{name} is not on this computer. Select another browser.</Trans>;
    case 'removed':
      return <Trans>The browser was removed from this session. Select one to give it back.</Trans>;
    default:
      return <Trans>No browser is selected. Set one up and the agent will use it.</Trans>;
  }
}

const stopEvent = (e: React.SyntheticEvent) => e.stopPropagation();

/** A failing browser's chip: one word in the row; the whole error opens in a card, headed by
 *  its code when the message starts with one (`BROWSER_DID_NOT_START: ...`). */
function ErrorChip({ message = '' }: { message?: string }) {
  const { t } = useLingui();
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
          aria-label={t`error`}
          title={t`error`}
          className="shrink-0 rounded p-0.5 hover:bg-red-500/20"
          data-testid="browser-error-chip"
        >
          <CircleAlert className="h-3 w-3 text-red-500" />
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
export const primaryBtn = 'rounded px-2 py-0.5 text-[11px] bg-primary text-primary-foreground';

/** One browser's row: a profile of the person's, or one of Flowpad's own. Its name is the person's
 *  to edit; the id it names never changes. */
export function BrowserRow({
  browser,
  selected,
  inSession,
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
  /** It is the browser selected on this computer. */
  selected: boolean;
  /** The open session has it, though another one is selected. */
  inSession: boolean;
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
  const used = formatTimeAgo(browser.last_used);
  const usedDay = formatDay(browser.last_used);
  const checks = browser.checks ?? [];
  const action = browser.action;
  return (
    <Row
      testId={testId}
      data={{ 'data-state': browser.state, 'data-needs': browser.needs }}
      icon={<Glyph className="h-3.5 w-3.5" />}
      name={browser.name}
      mark={
        <>
          <StateIcon browser={browser} testId={testId} />
          {/* The row's button is disabled for a browser that cannot be picked: no click reaches a pencil there. */}
          {browser.pickable && !browser.hidden && (
            <span
              role="button"
              tabIndex={0}
              aria-label={t`Rename ${browser.name}`}
              title={t`Rename`}
              data-testid={`${testId}-edit`}
              onClick={(e) => {
                stopEvent(e);
                rename.startEditing();
              }}
              onKeyDown={(e) => {
                stopEvent(e);
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  rename.startEditing();
                }
              }}
              className={cn(iconBtn, 'opacity-0 transition-opacity focus:opacity-100 group-hover/name:opacity-100 pointer-coarse:opacity-100')}
            >
              <Pencil className="h-3 w-3" />
            </span>
          )}
        </>
      }
      tone={!browser.hidden && browser.state === 'failing' ? 'error' : 'plain'}
      below={
        (used || inSession || checks.length > 0) && (
          <span className="flex flex-wrap gap-x-1.5 whitespace-nowrap">
            {checks.map((check) => (
              <span
                key={check.worker}
                title={check.ok ? t`${check.title} reaches this browser` : check.error}
                data-testid={`${testId}-check-${check.worker}`}
                data-ok={check.ok}
                className={check.ok ? 'text-green-600 dark:text-green-400' : undefined}
              >
                {check.title} {check.ok ? '✓' : '✕'}
              </span>
            ))}
            {inSession && (
              <span data-testid={`${testId}-in-session`}>
                <Trans>this session</Trans>
              </span>
            )}
            {used && (
              <span title={usedDay ?? undefined}>
                <Trans>used {used}</Trans>
              </span>
            )}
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
          <button type="button" className={smallBtn} data-testid={`${testId}-unhide`} onClick={() => onHide(false)}>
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
              <a className={smallBtn} href={browser.install_url} target="_blank" rel="noreferrer" data-testid={`${testId}-install`}>
                <Trans>Install</Trans>
              </a>
            )}
            {(action === 'open' || action === 'show') && (
              <button type="button" className={smallBtn} data-testid={`${testId}-${action}`} onClick={onOpen}>
                {action === 'show' ? <Trans>Show</Trans> : <Trans>Open</Trans>}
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
                {!selected && !inSession && (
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

/** Footer chip: this computer's browsers and the one selected on it — what every session uses
 *  unless the person orders another for one session. Clicking a row selects it; inside a session
 *  it is also that session's own, from its next launch. */
export function BrowserChip() {
  const currentDock = useCurrentDock();
  const processId =
    currentDock && DockPointer.isSessionView(currentDock.viewType) && DockPointer.isAgenticProcessPointer(currentDock.pointer)
      ? DockPointer.extractAgenticProcessId(currentDock.pointer!)
      : undefined;
  return <BrowserChipBody processId={processId} />;
}

const BrowserChipBody = memo(function BrowserChipBody({ processId }: { processId: string | undefined }) {
  const { t } = useLingui();
  const { project, status, refresh } = useBrowserStatus(processId);
  const navigation = useNavigationActions();
  const [open, setOpen] = useState(false);
  // "All" also lists the browsers the person hid, so one can be shown again.
  const [list, setList] = useState<'active' | 'all'>('active');
  // Why the last Open / Set up / choice did not happen, shown until the next one.
  const [failure, setFailure] = useState('');
  if (!project || !status) return null;

  const state = chipState(status, Date.now());
  // Browser control is off and nothing gave this session a browser by name: the disabled icon.
  const disabled = status.session.reason === 'control_off';
  const control = status.control !== false;
  const browsers = status.browsers ?? [];
  const { session, selected } = status;
  const inUse = browsers.find((b) => b.id === (session.browser || selected));
  const attempt = async (title: string, work: () => Promise<unknown>) => {
    setFailure('');
    try {
      await work();
    } catch (error) {
      setFailure(errorMessage(error, title));
    }
  };
  const change = async (work: () => Promise<unknown>) => {
    await attempt(t`Could not change the browser`, work);
    await refresh();
  };
  // The person's choice: this computer's selected browser, and the open session's own with it (its tab's page
  // opens there too).
  const pick = (browser: SessionBrowser) =>
    change(async () => {
      await project.setBrowser(browser);
      if (processId) await project.selectBrowser(processId, browser);
    });
  const openSetup = (browser: string) =>
    attempt(t`Could not open the browser`, async () => {
      // A browser set up in a Flowpad tab answers with its setup page.
      const { url } = await project.openBrowser(browser, true);
      if (url) {
        setOpen(false);
        navigation.openDock(DockPointer.forWebUrl(url));
      }
    });
  const label = disabled ? t`Browser control is off` : (inUse?.name ?? t`No browser`);
  // No matching browser (or one without an icon): still a browser glyph, never the generic document.
  const Icon = inUse?.icon ? lucideByName(inUse.icon) : Globe;
  // The open session has another browser than the selected one: its launch named it, or the
  // person ordered it, or it launched before the selection changed.
  const apart = Boolean(processId && session.browser && session.browser !== selected);
  const why = {
    user: t`you chose it for this session`,
    launch: t`its launch names it`,
    tab: t`it was given a tab there`,
    selected: t`it launched with it`,
    none: '',
  }[session.source];

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          data-testid="footer-browser-chip"
          data-state={state}
          data-browser={session.browser}
          aria-label={label}
          title={status.last_use?.url ? `${label} · ${status.last_use.url}` : label}
          className={cn(
            'relative flex shrink-0 items-center gap-1 rounded-sm border border-transparent px-1.5 text-[10px] hover:bg-accent',
            state === 'dropped' && 'border-red-900 text-red-400',
            !session.browser && 'text-muted-foreground',
          )}
        >
          <span className="relative inline-flex">
            <Icon className={cn('h-3 w-3', disabled && 'opacity-50')} />
            {/* Off: the same glyph, struck through. */}
            {disabled && <span data-testid="footer-browser-off" className="absolute inset-x-[-2px] top-1/2 h-px -rotate-45 bg-current" />}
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
          <label className="ms-auto flex items-center gap-1.5 text-[11px] text-muted-foreground">
            <Trans>Browser control</Trans>
            <Switch
              className="h-4 w-7 [&>span]:h-3 [&>span]:w-3 [&>span]:data-[state=checked]:translate-x-3"
              checked={control}
              data-testid="browser-control"
              aria-label={t`Browser control`}
              onCheckedChange={(on) => void change(() => project.setBrowserControl(on))}
            />
          </label>
        </div>
        {failure && (
          <div className="border-t border-red-500/60 bg-red-500/10 px-3 py-1.5 text-[11px]" role="alert" data-testid="browser-open-failed">
            {failure}
          </div>
        )}
        {!session.browser && (
          <div className="border-t px-3 py-1.5 text-[11px] text-muted-foreground" data-testid="browser-none" data-reason={session.reason}>
            <NoBrowser session={session} />
          </div>
        )}
        {apart && (
          <div className="flex items-center gap-2 border-t px-3 py-1.5 text-[11px] text-muted-foreground" data-testid="browser-session" data-source={session.source}>
            <span className="min-w-0 flex-1">
              <Trans>
                This session uses {session.name}: {why}.
              </Trans>
            </span>
            {selected && (
              <button
                type="button"
                className={smallBtn}
                data-testid="browser-unselect"
                onClick={() => void change(() => project.selectBrowser(processId!, ''))}
              >
                <Trans>Use the selected browser</Trans>
              </button>
            )}
          </div>
        )}
        {browsers
          .filter((b) => list === 'all' || !b.hidden)
          .map((b) => (
            <BrowserRow
              key={b.id}
              browser={b}
              selected={b.id === selected}
              inSession={apart && b.id === session.browser}
              onSelect={() => void pick(b.id)}
              onRename={async (name) => {
                await project.renameBrowser(b.id, name);
                await refresh();
              }}
              onHide={(hidden) => void change(() => project.hideBrowser(b.id, hidden))}
              // The setup page opens inside that browser: it names it there and marks it with its id;
              // the list's own poll picks up the name.
              onOpen={() => void openSetup(b.id)}
              onSetUp={() => void openSetup(b.id)}
              onReset={() => void change(() => project.resetBrowser(b.id))}
            />
          ))}
      </PopoverContent>
    </Popover>
  );
});
