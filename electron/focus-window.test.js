'use strict';

/*
 * The hub asked this desktop to open a message (its email landing page): the renderer sends `focus-window`,
 * and the REAL main.js brings the window forward — restored if minimized, shown if hidden, focused.
 * Loaded with stubs for Electron the way open-external.test.js does it.
 * Run: `node electron/focus-window.test.js` (exits non-zero on failure).
 */

const assert = require('assert');
const { loadMain } = require('./test-helpers/load-main');

function load() {
  const appFocus = [];
  const { electron, exposed, restore } = loadMain({
    app: { focus: (opts) => appFocus.push(opts) },
    expose: 'setMainWindow: (w) => { mainWindow = w; }',
  });
  return { ipcMain: electron.ipcMain, exposed, appFocus, restore };
}

function fakeWindow({ minimized = false, destroyed = false } = {}) {
  const calls = [];
  return {
    calls,
    isDestroyed: () => destroyed,
    isMinimized: () => minimized,
    restore: () => calls.push('restore'),
    show: () => calls.push('show'),
    focus: () => calls.push('focus'),
  };
}

(() => {
  const { ipcMain, exposed, appFocus, restore } = load();
  assert.ok(ipcMain.listenerCount('focus-window') === 1, 'main.js listens for focus-window');

  ipcMain.emit('focus-window', {});
  // No window yet: nothing to do, and nothing throws.

  const hidden = fakeWindow();
  exposed.setMainWindow(hidden);
  ipcMain.emit('focus-window', {});
  assert.deepStrictEqual(hidden.calls, ['show', 'focus'], 'a window behind others is shown and focused');
  if (process.platform === 'darwin') {
    assert.deepStrictEqual(appFocus, [{ steal: true }], 'on macOS the app comes in front of the other app');
  }

  const minimized = fakeWindow({ minimized: true });
  exposed.setMainWindow(minimized);
  ipcMain.emit('focus-window', {});
  assert.deepStrictEqual(minimized.calls, ['restore', 'show', 'focus'], 'a minimized window is restored first');

  const gone = fakeWindow({ destroyed: true });
  exposed.setMainWindow(gone);
  ipcMain.emit('focus-window', {});
  assert.deepStrictEqual(gone.calls, [], 'a destroyed window is left alone');

  restore();
  console.log('focus-window: 5 checks passed');
  process.exit(0);
})();
