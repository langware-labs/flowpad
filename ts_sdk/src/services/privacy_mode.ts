/**
 * Data-privacy mode — single owner of the Local/Connected state on the SDK side.
 *
 * Two modes:
 *   'connected' — sharing + cloud login enabled (default; today's behavior).
 *   'local'     — no data leaves the machine: cloud login, sharing, and all
 *                 outbound hub HTTP are disabled. Auto-update stays active.
 *
 * The backend is the authoritative enforcer (see
 * flow_sdk/instance_settings/privacy_mode.py); this manager mirrors the value
 * into dataContext for reactive UI, toggles via the privacy route, and listens
 * for live changes broadcast over WS. Mirrors the CloudManager pattern.
 */

import { EventEmitter } from 'events';
import apiClient from '../client';
import type { PrivacyModeMessage } from '../websocket';

export type PrivacyMode = 'local' | 'connected';

type ConnectionManagerRef = (typeof import('../websocket'))['ConnectionManager'];
let _connectionManagerCache: ConnectionManagerRef | null = null;

/** Pre-bind ConnectionManager from `main.ts` to avoid a dynamic `import()` stall on boot. */
export function bindPrivacyConnectionManager(cm: ConnectionManagerRef): void {
  _connectionManagerCache = cm;
}

class PrivacyManager extends EventEmitter {
  private _mode: PrivacyMode = 'connected';
  private _initialized = false;
  private _subscriptions: Promise<void> | null = null;

  get mode(): PrivacyMode {
    return this._mode;
  }

  get isLocal(): boolean {
    return this._mode === 'local';
  }

  /** Whether `seedBootstrap` has run. Before it, `mode` is only the default, not what the backend said. */
  get initialized(): boolean {
    return this._initialized;
  }

  /** Seed initial state from bootstrapInfo.privacy_mode. Called once from main.ts. */
  seedBootstrap(seedMode: PrivacyMode | string | null | undefined) {
    if (this._initialized) return;
    this._initialized = true;
    this._apply(seedMode === 'local' ? 'local' : 'connected');
  }

  /**
   * A FRESH bootstrap (a sign-in refresh) is the backend's current word on the mode, so it is adopted
   * even after the first seed. Without it a page that missed a live `privacy_mode_msg` keeps a mode the
   * backend no longer holds -- and with reporting following this manager, that is the one place a
   * stale Connected could keep sending.
   */
  adoptBootstrap(mode: PrivacyMode | string | null | undefined) {
    this._initialized = true;
    this._apply(mode === 'local' ? 'local' : 'connected');
  }

  startSubscriptions(): Promise<void> {
    return this._subscriptions ??= this._startSubscriptions();
  }

  private async _startSubscriptions(): Promise<void> {
    const ConnectionManager = _connectionManagerCache ?? (await import('../websocket')).ConnectionManager;
    _connectionManagerCache = ConnectionManager;
    const cm = ConnectionManager.getInstance();
    cm.on('on_privacy_mode_msg', (msg: PrivacyModeMessage) => {
      this._apply(msg.privacy_mode === 'local' ? 'local' : 'connected');
    });
  }

  async bootstrap(seedMode: PrivacyMode | string | null | undefined): Promise<void> {
    this.seedBootstrap(seedMode);
    await this.startSubscriptions();
  }

  /** Toggle to the other mode and persist. */
  async toggle(): Promise<PrivacyMode> {
    return this.setMode(this._mode === 'local' ? 'connected' : 'local');
  }

  /** Set the mode via the backend route; the WS broadcast confirms + mirrors. */
  async setMode(mode: PrivacyMode): Promise<PrivacyMode> {
    const data = await apiClient.post<{ privacy_mode: PrivacyMode }>('/privacy/mode', {
      privacy_mode: mode,
    });
    const stored = (data?.privacy_mode === 'local' ? 'local' : 'connected') as PrivacyMode;
    this._apply(stored);
    return stored;
  }

  private _apply(mode: PrivacyMode) {
    if (this._mode === mode) return;
    this._mode = mode;
    this.emit('privacy_mode_changed', mode);
  }
}

export const privacyManager = new PrivacyManager();
export default privacyManager;
