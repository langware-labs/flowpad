import { create } from 'zustand';

import { ExitFullScreenButton, useExitOnEscape } from '@src/components/ui/full-screen';

/**
 * Whether the content area fills the whole window. Presentation only: which tab
 * is shown stays the URL's business — this just hides the chrome around it.
 * Not FullScreenView: that portals its children, which would remount the tab.
 */
export const useTabFullScreen = create<{ on: boolean }>(() => ({ on: false }));

export const setTabFullScreen = (on: boolean) => useTabFullScreen.setState({ on });

/** The Exit button over a full-screen content area; Esc exits too while it is mounted. */
export function TabFullScreenExit() {
  useExitOnEscape(true, setTabFullScreen);
  return (
    <ExitFullScreenButton className="absolute end-2 top-2 z-[60] h-7 px-2" onClick={() => setTabFullScreen(false)} />
  );
}
