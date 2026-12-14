/**
 * The agent sessions a terminal panel is showing right now, and whether each
 * panel has its runtime up. Written by `TerminalPanel`, read by
 * `SessionTransportSync`. This is a rule of the panel, not of ordering (the SDK
 * already sends `open` and `switch-mode` one at a time): a session whose panel
 * is still starting it, or FAILED to start it, is not switched by a mode change.
 */
let panels: ReadonlyMap<string, boolean> = new Map();
const listeners = new Set<() => void>();

function publish(next: Map<string, boolean>): void {
  panels = next;
  listeners.forEach((listener) => listener());
}

/** `ready`: the panel's runtime is up. Returns the call that takes the panel off screen. */
export function showPanel(processId: string, ready: boolean): () => void {
  publish(new Map(panels).set(processId, ready));
  return () => {
    const next = new Map(panels);
    next.delete(processId);
    publish(next);
  };
}

export function activePanels(): ReadonlyMap<string, boolean> {
  return panels;
}

export function subscribeActivePanels(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
