export { useHighlight, useLingeringHighlight, type HighlightPhase } from './highlight';
export { openWikiModal } from './wiki-modal';
// Note: WikiModalRoot is intentionally NOT re-exported from this barrel — it pulls in
// WikiResolveView → AssetEditorRouter, which forms a 466-module circular import cycle
// through EntityIcon → NotificationOutlet → notify → NavigationActions → useDockNavigation
// and causes a ~14s Blink ModuleMap DispatchFinishedNotificationAsync stall under Vite dev.
// Import WikiModalRoot directly from './WikiModalRoot' (as App.tsx already does).
export { WikiLabel } from './WikiLabel';
export { WikiButton } from './WikiButton';
export { WikiTip } from './WikiTip';
export { HighlightBeacon } from './HighlightBeacon';
