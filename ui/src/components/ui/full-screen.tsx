import * as React from 'react';
import * as DialogPrimitive from '@radix-ui/react-dialog';
import { Trans, useLingui } from '@lingui/react/macro';
import { Maximize2, Minimize2 } from 'lucide-react';

import { cn } from '../../lib/utils';
import { Button } from './button';
import { DialogPortal, DialogTitle } from './dialog';
import { closedOnlyTooltip } from './tooltip';

/** Content restyled in place to fill the window. Below z-50, so its own menus still open over it. */
export const FULL_SCREEN = 'fixed inset-0 z-40 bg-background';

/** What fills the window now, innermost last. */
const levels: ((e: KeyboardEvent) => void)[] = [];

/** Esc leaves full screen while it is on: the innermost first, and not when a menu inside used the key. */
export function useExitOnEscape(on: boolean, setOn: (on: boolean) => void) {
  React.useEffect(() => {
    if (!on) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || levels.at(-1) !== onKey) return;
      if (e.defaultPrevented && !closedOnlyTooltip.has(e)) return;
      e.preventDefault();
      setOn(false);
    };
    levels.push(onKey);
    window.addEventListener('keydown', onKey);
    return () => {
      levels.splice(levels.indexOf(onKey), 1);
      window.removeEventListener('keydown', onKey);
    };
  }, [on, setOn]);
}

/** The icon that turns full screen on and off, for content that keeps its own bar. */
export function FullScreenToggle({ on, setOn, className }: { on: boolean; setOn: (on: boolean) => void; className?: string }) {
  const { t } = useLingui();
  const label = on ? t`Exit full screen` : t`Full screen (Esc to exit)`;
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      className={cn('h-7 w-7', className)}
      title={label}
      aria-label={label}
      data-testid="full-screen-toggle"
      onClick={() => setOn(!on)}
    >
      {on ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
    </Button>
  );
}

/** The labelled way out, for content with no bar of its own. */
export function ExitFullScreenButton({ onClick, className }: { onClick: () => void; className?: string }) {
  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      onClick={onClick}
      className={cn('shrink-0 gap-1.5', className)}
      data-testid="full-screen-exit"
    >
      <Minimize2 className="h-4 w-4" aria-hidden />
      <Trans>Exit full screen</Trans>
      <kbd className="ms-1 rounded border border-border px-1 text-[10px] text-muted-foreground">Esc</kbd>
    </Button>
  );
}

/** The button that opens a FullScreenView: an icon and a label, clear enough to find in a toolbar. */
export function FullScreenButton({ onClick, className }: { onClick: () => void; className?: string }) {
  const { t } = useLingui();
  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      onClick={onClick}
      // A toolbar's buttons act on mouse-down; keep the editor's selection when this one is pressed.
      onMouseDown={(e) => e.preventDefault()}
      title={t`Full screen (Esc to exit)`}
      data-testid="full-screen-open"
      className={`h-7 shrink-0 gap-1.5 px-2 ${className ?? ''}`}
    >
      <Maximize2 className="h-4 w-4" aria-hidden />
      <Trans>Full screen</Trans>
    </Button>
  );
}

interface FullScreenViewProps {
  open: boolean;
  onExit: () => void;
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  icon?: React.ReactNode;
  children: React.ReactNode;
}

/**
 * Any content over the whole window: a header (icon, title, Exit) and the content filling the rest.
 * Esc exits too. It knows nothing about what it shows — the caller passes its own content.
 */
export function FullScreenView({ open, onExit, title, subtitle, icon, children }: FullScreenViewProps) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={(next) => !next && onExit()}>
      <DialogPortal>
        <DialogPrimitive.Content
          className={cn(FULL_SCREEN, 'isolate z-50 flex flex-col focus:outline-none')}
          data-testid="full-screen-view"
          aria-describedby={undefined}
        >
          <div className="flex shrink-0 items-center gap-3 border-b border-border px-6 py-3">
            {icon}
            <div className="flex min-w-0 flex-col">
              <DialogTitle className="truncate text-sm">{title}</DialogTitle>
              {subtitle && <span className="truncate text-xs text-muted-foreground">{subtitle}</span>}
            </div>
            <ExitFullScreenButton className="ms-auto" onClick={onExit} />
          </div>
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden">{children}</div>
        </DialogPrimitive.Content>
      </DialogPortal>
    </DialogPrimitive.Root>
  );
}
