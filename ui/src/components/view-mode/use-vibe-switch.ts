import { useLingui } from '@lingui/react/macro';
import { LogOut, type LucideIcon } from 'lucide-react';
import { tabManager, type VibeMode } from '@sdk';
import { useState, useSyncExternalStore } from 'react';
import { ViewMode } from '@src/contexts/view-mode-context';
import type { VibeTarget } from '@src/navigation/NavigationActions';
import { vibeSessionIdForDock } from '@src/navigation/tab-hosts';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { MODE_ICONS } from './mode-vocabulary';

/** What the switch puts in Vibe: a session, or a doc (beside its latest chat). */
export type VibeSwitchTarget = Exclude<VibeTarget, { link: string }>;

export interface VibeSwitch {
  inVibe: boolean;
  /** An enter is on its way (a doc may have to create its chat first). */
  busy: boolean;
  toggle: () => void;
  /** `on` in Vibe; out of it, `auto` when the session's tab enters by itself on its first child (`Tab.vibe_mode`). */
  mode: VibeMode;
  label: string;
  Icon: LucideIcon;
}

/**
 * THE Vibe in/out switch — every control that enters or leaves Vibe reads this.
 * In or out is read off the address (a Vibe host tab, or a tab hosted by one) —
 * `workspace` says the control is drawn by a workspace's own strip. Out: `enterVibe`.
 * In: `exitVibe` for the session the workspace is around.
 */
export function useVibeSwitch(target: VibeSwitchTarget, { workspace = false } = {}): VibeSwitch {
  const { t } = useLingui();
  const { currentDock, navigation } = useDockNavigation();
  const [busy, setBusy] = useState(false);
  const inVibe = workspace || vibeSessionIdForDock(currentDock) !== null;

  // Selected down to the one answer, so the switch re-renders only when it changes.
  const processId = 'processId' in target ? target.processId : null;
  const auto = useSyncExternalStore(
    tabManager.subscribe,
    () => !inVibe && !!processId && tabManager.sessionVibeMode(processId) === 'auto',
  );
  const mode: VibeMode = inVibe ? 'on' : auto ? 'auto' : 'off';

  const toggle = () => {
    if (inVibe) {
      const processId = 'processId' in target ? target.processId : vibeSessionIdForDock(currentDock);
      if (processId) navigation.exitVibe(processId);
      return;
    }
    if (busy) return;
    setBusy(true);
    void navigation.enterVibe(target).finally(() => setBusy(false));
  };

  return {
    inVibe,
    busy,
    toggle,
    mode,
    label: inVibe ? t`Exit Vibe mode` : auto ? t`Enter Vibe mode (opens by itself on the first item)` : t`Enter Vibe mode`,
    Icon: inVibe ? LogOut : MODE_ICONS[ViewMode.Vibe],
  };
}
