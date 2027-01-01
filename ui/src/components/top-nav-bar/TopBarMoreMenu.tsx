import {
  createContext,
  memo,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from 'react';
import { Cast, History, Menu } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { GraphContext, type TypeId } from '@sdk';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import { chromeEntityActionClassName, wideClusterButtonAttrs } from '@src/components/entity-actions/action-button-styles';
import { ContextMenuButton, contextMenuAvailable } from '@src/components/entity-actions/ContextMenuButton';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import {
  isArmed,
  RemoteControlPanel,
  RemoteControlTimeLeft,
  useRemoteControl,
} from '@src/components/remote-control/RemoteControlPanel';
import { Button } from '@src/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { Popover, PopoverAnchor, PopoverContent } from '@src/components/ui/popover';
import { Tooltip, TooltipContent, TooltipTrigger } from '@src/components/ui/tooltip';
import { REMOTE_CONTROL_ASSERTION_PARAM, REMOTE_CONTROL_PARAM } from '@src/navigation/DockPointer';
import { isHubOnly } from '@src/navigation/hub-runtime';
import { useCurrentDock, useNavigationActions } from '@src/navigation/useDockNavigation';
import { RecordScreenMenuItem } from './RecordScreenButton';
import { TabHistoryPanel } from './TabHistoryPanel';

const DETAIL = 'shrink-0 text-[11px] text-muted-foreground';

/** What a menu row opens under the menu button. One at a time. */
type PanelId = 'context' | 'history' | 'remote-control';

/**
 * A link that asks for the panel (`remote-control=open`), with or without the fingerprint answer that turns
 * remote control on (`remote-control-assertion`): act once, and take both options off the address with ONE
 * history replace — Back, a reload or a restored tab must not hand the answer in again.
 *
 * Its own component so that only it, not the menu, re-renders on a route change.
 */
function RemoteControlQueryBridge({
  showRemoteControl,
  confirm,
  onOpen,
}: {
  showRemoteControl: boolean;
  confirm: (assertion: string) => Promise<unknown>;
  onOpen: () => void;
}) {
  const navigation = useNavigationActions();
  const dock = useCurrentDock();
  const asked = dock?.remoteControlOpen === true;
  const assertion = dock?.remoteControlAssertion ?? null;
  const handedIn = useRef<string | null>(null);
  useEffect(() => {
    if (!asked && !assertion) return;
    if (showRemoteControl) {
      if (assertion && handedIn.current !== assertion) {
        handedIn.current = assertion;
        // The panel opens once the machine answered: opening reads the status, and that read must come after.
        void confirm(assertion).finally(onOpen);
      } else if (!assertion) {
        onOpen();
      }
    }
    navigation.replaceDock(
      navigation.here.withOption(REMOTE_CONTROL_PARAM, null).withOption(REMOTE_CONTROL_ASSERTION_PARAM, null),
    );
    // On arrival only — not on every new `navigation` / `remoteControl` identity.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [asked, assertion]);
  return null;
}

interface ContextTarget {
  contextTypeId: TypeId | null;
  contextTitle?: string;
}

/** What the bar addresses, for the two parts of the menu that are about it; the rest does not follow the page. */
const ContextTargetContext = createContext<ContextTarget>({ contextTypeId: null });

/** The Context row, when the bar addresses something that has a context. */
function ContextMenuRow({ onSelect }: { onSelect: () => void }) {
  const { t } = useLingui();
  const { contextTypeId } = useContext(ContextTargetContext);
  if (!contextTypeId || !contextMenuAvailable()) return null;
  const ContextIcon = iconForType(GraphContext.type);
  return (
    <DropdownMenuItem className="gap-2" onSelect={onSelect} data-testid="top-nav-more-context">
      <ContextIcon className="size-4 shrink-0" aria-hidden />
      <span className="min-w-0 flex-1 truncate">{t`Context`}</span>
    </DropdownMenuItem>
  );
}

/** The list the Context row opens. */
function ContextPanel(props: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  anchorRef: RefObject<HTMLButtonElement>;
}) {
  const { contextTypeId, contextTitle } = useContext(ContextTargetContext);
  if (!contextTypeId || !contextMenuAvailable()) return null;
  return <ContextMenuButton typeId={contextTypeId} title={contextTitle} {...props} />;
}

/**
 * The bar's last button: the actions that do not earn a button of their own — Record screen,
 * Context (when the bar addresses something that has one), History (the tabs last used,
 * `TabHistoryPanel`) and Remote control.
 *
 * Context opens the SAME list the entity headers' Context button opens, hung off this button.
 * Remote control opens its panel (`RemoteControlPanel`) the same way, under this button; a dock
 * carrying `remote-control=open` opens it on arrival, and one carrying `remote-control-assertion`
 * (the fingerprint answer the hub page hands back) is given to the machine first — that is what
 * turns remote control on. It is a machine setting, absent on the hub. While the machine is open the bar
 * also carries the "Being controlled" chip.
 */
export function TopBarMoreMenu({ contextTypeId, contextTitle }: ContextTarget) {
  const target = useMemo(() => ({ contextTypeId, contextTitle }), [contextTypeId, contextTitle]);
  return (
    <ContextTargetContext.Provider value={target}>
      <MoreMenu />
    </ContextTargetContext.Provider>
  );
}

const MoreMenu = memo(function MoreMenu() {
  const { t } = useLingui();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const [panel, setPanel] = useState<PanelId | null>(null);
  // A panel that closes late must not close the one opened after it.
  const panelProps = (id: PanelId) => ({
    open: panel === id,
    onOpenChange: (open: boolean) => setPanel((now) => (open ? id : now === id ? null : now)),
  });
  // Set by a row that opens a popover. The popover opens only AFTER the menu has closed (`onCloseAutoFocus`):
  // opened while the menu is still closing, the menu's own dismissal reads as a click outside the popover and
  // closes it at once.
  const openingPopover = useRef<PanelId | null>(null);
  const label = t`More`;

  // Both are the machine's: the hub stores no tabs, and remote control is a machine setting.
  const showHistory = !isHubOnly();
  const showRemoteControl = showHistory;
  const primaryReady = useAfterPrimaryContent();
  const remoteControl = useRemoteControl();
  const { status, reload } = remoteControl;
  // The menu row and the bar's icon say "on" / "off" from the machine's own state (a local call, never the hub):
  // read here once primary content has painted, and again by the menu's `onOpenChange` each time it opens.
  const loadedRemoteControlRef = useRef(false);
  useEffect(() => {
    if (showRemoteControl && primaryReady && !loadedRemoteControlRef.current) {
      loadedRemoteControlRef.current = true;
      void reload();
    }
  }, [showRemoteControl, primaryReady, reload]);

  const openRemoteControl = useCallback(() => setPanel('remote-control'), []);

  return (
    <>
      <RemoteControlQueryBridge
        showRemoteControl={showRemoteControl}
        confirm={remoteControl.confirm}
        onOpen={openRemoteControl}
      />
      {/* While this machine is open to remote control, the bar says so: a glowing chip, first in the row, with
          the time left and Lock now. A click on its text opens the panel. Gone the moment it is locked again.
          `me-2`: the ring and the glow reach outside the chip, and must not lie on the next icon. */}
      {showRemoteControl && status?.available && status.on && (
        <span
          className="order-first me-2 inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md bg-amber-500/20 px-2 text-xs font-medium text-amber-800 shadow-[0_0_12px_rgba(245,158,11,0.55)] ring-2 ring-amber-500/60 dark:text-amber-400"
          data-testid="top-nav-remote-control"
          data-attention="true"
        >
          <button
            type="button"
            className="inline-flex items-center gap-1.5 whitespace-nowrap"
            onClick={openRemoteControl}
            data-testid="top-nav-remote-control-open"
            {...wideClusterButtonAttrs}
          >
            <Cast className="size-4 shrink-0" aria-hidden />
            <span>
              {status.open_until ? (
                <Trans>
                  Being controlled · <RemoteControlTimeLeft until={status.open_until} />
                </Trans>
              ) : (
                <Trans>Being controlled</Trans>
              )}
            </span>
          </button>
          <button
            type="button"
            className="whitespace-nowrap rounded border border-amber-600/70 px-1.5 py-0.5 hover:bg-amber-500/20 disabled:opacity-50"
            onClick={() => void remoteControl.lock()}
            disabled={remoteControl.busy}
            data-testid="top-nav-remote-control-lock"
            {...wideClusterButtonAttrs}
          >
            <Trans>Lock now</Trans>
          </button>
        </span>
      )}
      <DropdownMenu
        onOpenChange={(open) => {
          if (open && showRemoteControl) void reload();
        }}
      >
        <Tooltip delayDuration={1500}>
          <TooltipTrigger asChild>
            <DropdownMenuTrigger asChild>
              <Button
                ref={triggerRef}
                type="button"
                variant="ghost"
                size="icon"
                className={chromeEntityActionClassName}
                aria-label={label}
                data-testid="top-nav-more"
              >
                <Menu />
              </Button>
            </DropdownMenuTrigger>
          </TooltipTrigger>
          <TooltipContent side="bottom" className="text-xs">
            {label}
          </TooltipContent>
        </Tooltip>
        <DropdownMenuContent
          align="end"
          className="min-w-52"
          onCloseAutoFocus={(e) => {
            const which = openingPopover.current;
            if (!which) return;
            openingPopover.current = null;
            // The menu must not take focus back to its button either: that too would close the popover.
            e.preventDefault();
            requestAnimationFrame(() => setPanel(which));
          }}
        >
          <RecordScreenMenuItem />
          <ContextMenuRow
            onSelect={() => {
              openingPopover.current = 'context';
            }}
          />
          {showHistory && (
            <DropdownMenuItem
              className="gap-2"
              onSelect={() => {
                openingPopover.current = 'history';
              }}
              data-testid="top-nav-more-history"
            >
              <History className="size-4 shrink-0" aria-hidden />
              <span className="min-w-0 flex-1 truncate">{t`History`}</span>
            </DropdownMenuItem>
          )}
          {showRemoteControl && (
            <DropdownMenuItem
              className="gap-2"
              onSelect={() => {
                openingPopover.current = 'remote-control';
              }}
              data-testid="top-nav-more-remote-control"
            >
              <Cast className="size-4 shrink-0" aria-hidden />
              <span className="min-w-0 flex-1 truncate">{t`Remote control`}</span>
              {status?.available && (
                <span className={DETAIL} data-testid="top-nav-more-remote-control-state">
                  {status.on
                    ? t`on`
                    : isArmed(status)
                      ? t`on · locked`
                      : t`off`}
                </span>
              )}
            </DropdownMenuItem>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      <ContextPanel {...panelProps('context')} anchorRef={triggerRef} />
      {showHistory && (
        <Popover {...panelProps('history')}>
          <PopoverAnchor virtualRef={triggerRef as RefObject<HTMLElement>} />
          <PopoverContent align="end" className="w-[24rem] p-1 text-xs" data-testid="top-nav-history-panel">
            <TabHistoryPanel onOpened={() => setPanel(null)} />
          </PopoverContent>
        </Popover>
      )}
      {showRemoteControl && (
        <Popover {...panelProps('remote-control')}>
          <PopoverAnchor virtualRef={triggerRef as RefObject<HTMLElement>} />
          <PopoverContent align="end" className="w-[22rem] p-2 text-xs" data-testid="top-nav-remote-control-panel">
            <RemoteControlPanel control={remoteControl} />
          </PopoverContent>
        </Popover>
      )}
    </>
  );
});
