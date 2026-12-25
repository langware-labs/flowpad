import { createContext, ReactNode, useContext, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useLingui } from '@lingui/react/macro';
import { Maximize2, Minimize2 } from 'lucide-react';
import { ViewerChatSlot } from '@src/components/assets/editor/ViewerChatToggle';
import { Button } from '@src/components/ui/button';
import { useExitOnEscape } from '@src/components/ui/full-screen';
import { GenericDisplayToolbar } from './GenericDisplayToolbar';

const STRIP = 'flex h-9 shrink-0 items-center gap-1 border-b bg-muted/30 px-2';

interface DisplayToolbarProps {
  /** Right-aligned "open externally" target (webapps — a real external URL). */
  externalUrl?: string;
  /** Right-aligned "open in a new tab" action (entities/files — in-app dock
   *  navigation). Takes precedence over `externalUrl`. */
  onOpenInTab?: () => void;
  /** Per-type toolbar content (left), e.g. the webapp port/health strip.
   *  Omit for types with no bespoke toolbar. */
  perType?: ReactNode;
  /** Generic annotate action for the active display content area. */
  onAnnotate?: (target: HTMLElement) => void;
  /** Right-aligned control rendered NEXT TO the open-in-window icon — the
   *  display-history popover. */
  historySlot?: ReactNode;
  /**
   * Render the strip as hidden while keeping this wrapper in the tree.
   *
   * The vibe workspace is the same mounted host in both view modes — that is what
   * lets a dirty editor survive a Standard⇄Vibe toggle instead of remounting and
   * dropping the buffer. Conditionally wrapping the viewer in a toolbar would break
   * exactly that, so the wrapper is unconditional and only the strip comes and goes.
   */
  hideStrip?: boolean;
  /**
   * The viewer below draws its own address bar (a web page, an app). Instead of a
   * second strip stacked over it, the generic actions are handed to that bar
   * through `useDisplayChromeSlot()` — one row per view.
   */
  viewerOwnsBar?: boolean;
  /** The viewer being displayed — fills the area below the strip. */
  children: ReactNode;
}

/**
 * Chrome over the vibe display: a toolbar strip (per-type on the left, the
 * generic toolbar right-aligned) above the shown viewer. Dumb — it knows only
 * the resolved `externalUrl` and the caller-supplied `perType` node; the
 * kind→{externalUrl, perType} mapping lives in `display-descriptors`.
 */
export function DisplayToolbar({
  externalUrl,
  onOpenInTab,
  perType,
  onAnnotate,
  historySlot,
  hideStrip = false,
  viewerOwnsBar = false,
  children,
}: DisplayToolbarProps) {
  const { t } = useLingui();
  const contentRef = useRef<HTMLDivElement>(null);
  const [fullScreen, setFullScreen] = useState(false);
  // The strip holds the way out, so full screen ends with it.
  if (hideStrip && fullScreen) setFullScreen(false);
  useExitOnEscape(fullScreen, setFullScreen);
  const fullScreenLabel = fullScreen ? t`Exit full screen` : t`Full screen (Esc to exit)`;
  const fullScreenButton = (
    <Button
      variant="ghost"
      size="icon"
      className="h-7 w-7"
      title={fullScreenLabel}
      aria-label={fullScreenLabel}
      data-testid="display-full-screen"
      onClick={() => setFullScreen(!fullScreen)}
    >
      {fullScreen ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
    </Button>
  );
  const [viewerActions, setViewerActions] = useState<HTMLElement | null>(null);
  const generic = (
    <GenericDisplayToolbar
      externalUrl={externalUrl}
      onOpenInTab={onOpenInTab}
      onAnnotate={onAnnotate ? () => contentRef.current && onAnnotate(contentRef.current) : undefined}
      historySlot={historySlot}
    />
  );
  const showStrip = !hideStrip && !viewerOwnsBar;

  return (
    // Full screen restyles this wrapper in place: the viewer never remounts. Below z-50, so the
    // strip's own menus still open over the content.
    <div className={`flex flex-col ${fullScreen ? 'fixed inset-0 z-40 bg-background' : 'h-full w-full'}`}>
      {/* Conditional STRIP, unconditional wrapper: the viewer below keeps its
          slot (and the dirty editor its buffer) either way. Not the `hidden`
          attribute — Tailwind's `.flex` utility outranks preflight's
          `[hidden]{display:none}` in the cascade, so that never hid anything. */}
      {showStrip && (
        <div className={STRIP}>
          <div className="flex items-center gap-2">{perType}</div>
          <div className="ms-auto">{fullScreenButton}</div>
          <div ref={setViewerActions} className="flex items-center gap-1" />
          {generic}
        </div>
      )}
      <div ref={contentRef} className="relative min-h-0 flex-1">
        <DisplayChromeSlot.Provider value={!hideStrip && viewerOwnsBar ? <>{fullScreenButton}{generic}</> : null}>
          <ViewerActionsSlot.Provider value={showStrip ? viewerActions : undefined}>{children}</ViewerActionsSlot.Provider>
        </DisplayChromeSlot.Provider>
      </div>
    </div>
  );
}

const DisplayChromeSlot = createContext<ReactNode>(null);

/** The display's generic actions (full screen, history, annotate) for a viewer that draws its
 *  own bar; null outside a display or when the display strip is shown. */
export function useDisplayChromeSlot(): ReactNode {
  return useContext(DisplayChromeSlot);
}

/** Undefined: no strip. Null: a strip whose element is not attached yet. */
const ViewerActionsSlot = createContext<HTMLElement | null | undefined>(undefined);

/**
 * A viewer's own actions and its Vibe switch: beside the generic ones in the display's
 * strip, or in a slim bar above the viewer where there is no strip. Never over the content.
 * The display keeps the strip, so history stays reachable while the viewer is not mounted
 * yet (an HTML page behind `PageAllowGate`). A viewer that always draws its own address bar
 * uses `viewerOwnsBar` + `useDisplayChromeSlot()` instead.
 */
export function ViewerActions({ children }: { children: ReactNode }) {
  const strip = useContext(ViewerActionsSlot);
  const actions = (
    <>
      {children}
      <ViewerChatSlot />
    </>
  );
  if (strip !== undefined) return strip && createPortal(actions, strip);
  return <div className={`${STRIP} justify-end`}>{actions}</div>;
}
