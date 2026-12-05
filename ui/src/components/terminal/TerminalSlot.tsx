import { toplog } from '@sdk';
import { sinceTabSwitch } from '@src/navigation/tab-switch-state';
import { useLayoutEffect, useRef, useState } from 'react';
import { terminalPool } from './terminal-pool';

/**
 * A SLOT of the terminal pool (docs/navigation/dock-loading.md, I6): the place a
 * layout shows one tab's terminal. It owns no terminal — `<TerminalPool/>`
 * renders every panel once, above every layout, and the slot adopts the
 * container of the tab it is asked for (`tabKey`, a tab's `tabHash`; empty shows
 * nothing). Unmounting it gives the container back; the runtime keeps running.
 * It fills its parent, which must be positioned.
 */
export function TerminalSlot({ tabKey }: { tabKey: string }) {
  const hostRef = useRef<HTMLDivElement>(null);
  const [slot] = useState(() => Symbol('terminal-slot'));

  // Layout effect: the container is in place before the browser paints, and
  // before the pooled panel's own effects run for a first mount (they measure).
  useLayoutEffect(() => {
    const host = hostRef.current;
    if (!tabKey || !host) return;
    // Warm = the pool already runs this panel (shown before, by any slot in any
    // layout); cold = this activation mounts it (attach + replay).
    const warm = terminalPool.has(tabKey);
    toplog.log(
      ['tab_switch', 'process_load', 'pty', 'agentic_process.load'],
      `terminal_flip ${sinceTabSwitch()} mode=${warm ? 'warm' : 'cold'} key=${tabKey}`,
    );
    terminalPool.show(slot, tabKey, host);
    return () => terminalPool.hide(slot);
  }, [slot, tabKey]);

  // No React children, so React never reconciles against the adopted node.
  return <div ref={hostRef} className="absolute inset-0" data-testid="terminal-slot" />;
}
