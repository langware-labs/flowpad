const electron = require('electron');
const { app, BrowserWindow, ipcMain, dialog, clipboard, Notification, Menu, powerMonitor, session, desktopCapturer, systemPreferences } = electron;
const { autoUpdater } = require('electron-updater');
const { describeStartupFailure, summarizeOutput } = require('./startup-error');
const { buildSupportZip, redact } = require('./support-bundle');
const { uploadSupportBundle } = require('./support-upload');
const { redactUrl, installLogRedaction } = require('./log-redact');
const { offerMoveToApplications } = require('./app-location');
const { showFailureDialog } = require('./failure-dialog');
const { createRendererWatchdog } = require('./renderer-watchdog');
const screenCapture = require('./screen-capture');
const { createRestartBrake } = require('./restart-brake');
const { bounded, collectFailureReport, describeHang, writeFailureReport, listTopProcesses, readProcessMemory, readMacSwap } = require('./hang-report');
const { decideOffer, engineChangePolicy, savePendingEngine, markPendingEngineConsented, planAfterDesktopUpdate, createReadyReminder } = require('./update-plan');
const updateTest = require('./update-test');
const updateSchedule = require('./update-schedule');
const { createRestartApplier } = require('./update-restart');
const cookieGate = require('./cookie-gate');
// electron-updater's own token type (its dependency); not re-exported by electron-updater.
const { CancellationToken } = require('builder-util-runtime');
const path = require('path');
const log = require('electron-log');
const crypto = require('crypto');
const UvManager = require('./uv-manager');
const { createShutdown, relaunchAfterStop } = require('./shutdown');
const { createQuitGate, quitDialogOptions, QUIT_RESPONSE } = require('./quit-gate');
const { createEulaGate, fetchLegalIndex, showEulaWindow } = require('./eula-gate');
const { waitForBackend: runBackendGate, createLogActivityProbe, createChangeProbe } = require('./backend-wait');
const { createPolicyBlockProbe, detectPolicyBlockInLog, policyBlockFromInstallError, isInterpreterModule, describeRuntimeBlock, readRuntimeState, canAttemptRepair, priorAttempt } = require('./runtime-repair');
// FLOWPAD-2231: the monitor's fatal-failure record, the desktop update as a recovery route, the startup journal.
const fatalFailure = require('./fatal-failure');
const updateRecovery = require('./update-recovery');
const { createStartupJournal, recoveryRequested, createStartGuard } = require('./startup-watchdog');
const { SOD_KEY_KEYCHAIN_SERVICE } = UvManager;

// Exact, copy-pasteable terminal commands surfaced to the user when the backend
// fails to come up — `upgradeCommand()` is the same string uv-manager.js's
// upgrade()/installLatest() run (`uv tool install flowpad@latest --python <pin>
// --force`, the pin being the `requires-python` floor read from the bundled
// pyproject.toml). Resolved when a panel is shown, not at load: a build missing
// that file must still launch a healthy install (see getPythonVersion).
// With a repaired runtime (runtime-repair.js) the command pins that interpreter, as the app does.
const upgradeCommand = () => UvManager.upgradeCommand(uvManager && uvManager.repairedRuntimePython ? uvManager.repairedRuntimePython() : undefined);
const DIAGNOSE_COMMAND = 'flow diagnose';
const { isNewer } = require('./semver');
const { isInstallableVersion } = require('./engine-compat');

const isMac = process.platform === 'darwin';

// Register flowpad:// as a custom protocol so the OS routes deep links here.
// Must be called before app.whenReady().
app.setAsDefaultProtocolClient('flowpad');

// Lets the hang watchdog read a busy renderer's JS call stack for its report (hang-report.js);
// pages opt in with the Document-Policy header added in `createWindow`.
app.commandLine.appendSwitch('enable-features', 'DocumentPolicyIncludeJSCallStacksInCrashReports');

// A dev run is started from the repo (`npm run dev:electron`) against a backend the
// developer already has running: it does NOT own the machine's flowpad install, and must
// not start, stop or upgrade it — nor share its userData: the single-instance lock below
// is keyed by that folder, so a dev shell beside the installed app would quit at once.
const isDev = process.env.MINIHUB_DEV === 'true';
if (isDev) {
  app.setPath('userData', `${app.getPath('userData')}-dev`);
}

// Enforce single-instance so Windows/Linux deep links reach the running app
// via the 'second-instance' event rather than spawning a second process.
const isPrimaryInstance = app.requestSingleInstanceLock();
if (!isPrimaryInstance) {
  app.quit();
}

// Configure logging — store all logs under ~/.flow/logs/
const fs = require('fs');
const os = require('os');
const FLOW_HOME = path.join(os.homedir(), '.flow');
const LOGS_BASE = path.join(FLOW_HOME, 'logs');
const MAIN_DESKTOP_LOG_DIR = path.join(LOGS_BASE, 'main_desktop');
// The backend's own logs (server/, monitor/) are per instance:
// <flow_home>/instances/<name>/logs — flow_sdk/instance_settings/base_settings.py
// (`logs_dir`, instance "prod" unless FLOW_INSTANCE says otherwise). The startup
// gate reads the server log there; watching the old <flow_home>/logs/server
// would see a directory the backend never writes to.
const FLOW_INSTANCE = process.env.FLOW_INSTANCE || 'prod';
const BACKEND_LOGS = path.join(FLOW_HOME, 'instances', FLOW_INSTANCE, 'logs');
// The instance's own directory: server.json and, after a deterministic backend failure, the monitor's
// server-failure.json (flow_sdk/server/launch.py → electron/fatal-failure.js).
const INSTANCE_DIR = path.join(FLOW_HOME, 'instances', FLOW_INSTANCE);

function generateTimestampedFilename() {
  const now = new Date();
  const months = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  const day = now.getDate();
  const mon = months[now.getMonth()];
  const year = now.getFullYear();
  const hh = String(now.getHours()).padStart(2, '0');
  const mm = String(now.getMinutes()).padStart(2, '0');
  const ss = String(now.getSeconds()).padStart(2, '0');
  return `${day}${mon}${year}_${hh}_${mm}_${ss}.log`;
}

/**
 * The `.log` files in `dir` with their mtimes. A file that vanishes between the listing and its stat is skipped:
 * the backend prunes its own old logs as it starts (launch.py cleanup_old_logs) while waitForBackend lists the
 * same directory, and a throw here ended the wait — seen on the VM, where it failed the restore after a failed
 * upgrade with ENOENT on a log the new backend had just deleted.
 */
function listLogFiles(dir) {
  if (!fs.existsSync(dir)) return [];
  const files = [];
  for (const f of fs.readdirSync(dir)) {
    if (!f.endsWith('.log')) continue;
    const full = path.join(dir, f);
    try { files.push({ name: f, path: full, mtime: fs.statSync(full).mtimeMs }); } catch { /* gone since the listing */ }
  }
  return files;
}

function cleanupOldLogs(dir, maxAgeDays = 7) {
  const files = listLogFiles(dir).sort((a, b) => a.mtime - b.mtime);
  if (files.length <= 1) return;
  const cutoff = Date.now() - maxAgeDays * 86400000;
  for (const f of files.slice(0, -1)) {  // never delete the newest
    if (f.mtime < cutoff) {
      try { fs.unlinkSync(f.path); } catch { /* ignore */ }
    }
  }
}

function getNewestLogFile(dir) {
  const files = listLogFiles(dir).sort((a, b) => b.mtime - a.mtime);
  return files.length > 0 ? files[0] : null;
}

fs.mkdirSync(MAIN_DESKTOP_LOG_DIR, { recursive: true });
cleanupOldLogs(MAIN_DESKTOP_LOG_DIR);
const MAIN_LOG_PATH = path.join(MAIN_DESKTOP_LOG_DIR, generateTimestampedFilename());
log.transports.file.resolvePathFn = () => MAIN_LOG_PATH;
log.transports.file.level = 'info';
log.transports.console.level = 'debug';
// Secrets never reach the log file (it is emailed to us): see log-redact.js. Installed before the first line.
installLogRedaction(log);
log.info('Flowpad starting...');

// ----------------------------------------------------------------------------
// Electron desktop wrapper auto-update.
// ----------------------------------------------------------------------------

// Set for a download that must not announce itself when it lands (an adopted update, or one we restart into
// ourselves): no "Update Ready" toast then — the 90-minute reminder and the top bar's indicator offer it, and
// autoInstallOnAppQuit applies it on the next quit. Reset once consumed.
let suppressDesktopRestartPrompt = false;

// "Restart now": stop the backend, then hand over to the installer; if the updater reports it
// could not restart, undo `isQuitting` and tell the user (see update-restart.js).
const restartApplier = createRestartApplier({
  uvManager: {
    stop: () => (uvManager ? uvManager.stop() : Promise.resolve()),
    // The prepare's uv and the bytecode compile: the restart's quit skips before-quit's uvManager.close().
    cancelBackgroundWork: (why) => { if (uvManager) uvManager.cancelBackgroundWork(why); },
  },
  // (update-test.js: in the update-cycle harness the relaunch is skipped so the harness can keep the new build's output)
  autoUpdater: { quitAndInstall: (silent, forceRun) => autoUpdater.quitAndInstall(silent, updateTest.forceRunAfter(forceRun)) },
  setQuitting: (v) => { isQuitting = v; },
  hideWindow: () => { if (mainWindow && !mainWindow.isDestroyed()) mainWindow.hide(); },
  // The window stays up and says what is happening until the quit takes it (before-quit leaves it alone
  // while isQuitting is set): an update never looks like FlowPad vanished.
  showInstalling: async () => {
    if (!mainWindow || mainWindow.isDestroyed()) throw new Error('no window');
    // Only over the running app: its failure path brings it back (onFailure). A pre-start caller (the
    // recovery panel, the desktop-first install) owns its own screen — replacing it would leave the
    // window on "Installing" with nothing to restore it when the install does not start.
    if (!backendReady) throw new Error('the app is not up yet: its own screen stays');
    await mainWindow.loadFile(path.join(__dirname, 'loading.html'));
    sendStatus('Installing the update — FlowPad will reopen by itself');
  },
  showWindow: () => { if (mainWindow && !mainWindow.isDestroyed()) { mainWindow.show(); mainWindow.focus(); } },
  // The silent installer runs with no window of ours for ~30s, then the new desktop installs the engine: say so.
  notifyInstalling: () => {
    if (Notification.isSupported()) {
      new Notification({ title: 'FlowPad is updating', body: 'Installing the update. FlowPad will reopen by itself in about a minute.', silent: true }).show();
    }
  },
  onFailure: (err) => {
    // The desktop could not be applied (for example an app running from a temporary macOS location). It stays
    // pending: the engine changes only after the NEW desktop is installed and running, and the update is downloaded,
    // so it still installs on the next quit (the dialog below says so).
    showFailureDialog({
      dialog,
      parent: mainWindow && !mainWindow.isDestroyed() ? mainWindow : undefined,
      type: 'warning',
      title: 'Update could not be applied',
      message: 'FlowPad could not restart to finish the update.',
      detail: `The update is downloaded and will be applied the next time FlowPad is closed.\n\n${err && err.message ? err.message : err}`,
      share: (text) => shareDiagnostics(text, 'could not restart to apply an update'),
      log,
    });
    // The app stays: apply() stopped the backend and the window shows "Installing" — start the backend
    // again and bring the app back. Pre-start flows (backendReady false) continue on their own.
    // Not brought back (it logs why): the error panel, as the engine-update path does (onUnrecovered) —
    // never "restoring Flowpad" with no way out.
    if (uvManager && backendReady) {
      void uvManager._recoverRunningBackendAfterFailedUpgrade(mainWindow, { waitForBackend, backendUrl: BACKEND_URL, sendStatus })
        .then((restored) => {
          if (restored === false && mainWindow && !mainWindow.isDestroyed()) {
            return showStartupErrorPanel(describeStartupFailure(new Error('FlowPad could not be started again after the update could not be applied')), { retryable: false });
          }
          return undefined;
        })
        .catch((e) => log.warn(`[update-restart] bringing the app back failed: ${e && e.message}`));
    }
  },
  log,
});

/** Reopen the app after the exit that follows, leaving a downloaded update for a later quit. */
function relaunchWithoutInstalling() {
  // On Windows that exit would also install the update, and the installer kills the copy reopened beside it.
  if (process.platform === 'win32') autoUpdater.autoInstallOnAppQuit = false;
  app.relaunch();
}

/**
 * Hand the downloaded update to its installer, which reopens the app. False = the installer did not start.
 * electron-updater returns nothing: when it starts, it emits `before-quit-for-update` on Electron's own updater in
 * the next setImmediate; a failed spawn emits `error` before that. So one setImmediate later the answer is known.
 */
async function startInstallerThatReopens() {
  if (!desktopDownloadedFile || !fs.existsSync(desktopDownloadedFile)) {
    log.warn(`[electron-updater] the downloaded installer is gone: ${desktopDownloadedFile}`);
    return false;
  }
  const nativeUpdater = electron.autoUpdater;
  let quitting = false;
  let failure = null;
  const onQuitting = () => { quitting = true; };
  const onError = (err) => { failure = err || new Error('unknown updater error'); };
  nativeUpdater.once('before-quit-for-update', onQuitting);
  autoUpdater.once('error', onError);
  try {
    autoUpdater.quitAndInstall(true, updateTest.forceRunAfter(true));
    await new Promise((resolve) => setImmediate(resolve));
  } catch (err) {
    failure = err;
  } finally {
    nativeUpdater.removeListener('before-quit-for-update', onQuitting);
    autoUpdater.removeListener('error', onError);
  }
  if (failure) log.warn(`[electron-updater] the installer did not start: ${failure.message}`);
  return quitting && !failure;
}

/** Opened again while it was quitting: on Windows a newer downloaded update installs first, and reopens the app. */
async function relaunchApp() {
  if (process.platform === 'win32' && desktopDownloadedVersion && isNewer(app.getVersion(), desktopDownloadedVersion)) {
    log.info(`[electron-updater] installing ${desktopDownloadedVersion} first — the installer reopens FlowPad`);
    if (await startInstallerThatReopens()) return;
    log.warn('[electron-updater] reopening FlowPad without the update');
  }
  relaunchWithoutInstalling();
}

let updaterInitialized = false;

function setupElectronAutoUpdater() {
  if (!app.isPackaged) {
    log.info('[electron-updater] skipped: app is not packaged');
    return;
  }
  // startApp() can run again (macOS `activate`); a second setup would stack handlers
  // (two "ready" prompts) and a second periodic interval.
  if (updaterInitialized) return;
  updaterInitialized = true;

  if (process.windowsStore) {
    // Microsoft Store build: the Store delivers desktop updates (and electron-updater
    // does not support AppX). The scheduled PyPI package check below still runs.
    log.info('[electron-updater] skipped: Microsoft Store build');
  } else {
    autoUpdater.logger = log;
    // Update-cycle harness (FLOWPAD_UPDATE_TEST=1): read the update feed from an alternate app-update.yml (a local
    // `generic` provider) instead of the one baked into resources/.
    if (updateTest.isEnabled() && process.env.FLOWPAD_UPDATE_CONFIG) {
      autoUpdater.updateConfigPath = process.env.FLOWPAD_UPDATE_CONFIG;
      updateTest.event('feed-config', { path: process.env.FLOWPAD_UPDATE_CONFIG });
    }
    // Manual control: we CHECK (no download) first so the engine that rides a desktop update is known
    // before its download starts (offerDesktopUpdate). Download is triggered explicitly via downloadUpdate().
    autoUpdater.autoDownload = false;
    // A deferred ("Later") desktop download still applies on the next quit/restart
    // without nagging — that's exactly autoInstallOnAppQuit (default true; set
    // explicitly so the intent is clear).
    autoUpdater.autoInstallOnAppQuit = true;

    autoUpdater.on('checking-for-update', () => {
      log.info('[electron-updater] checking for update...');
    });
    autoUpdater.on('update-available', (info) => {
      log.info(`[electron-updater] update available: ${info.version}`);
    });
    autoUpdater.on('update-not-available', (info) => {
      log.info(`[electron-updater] up to date. current=${app.getVersion()} latest=${info && info.version}`);
    });
    autoUpdater.on('download-progress', (p) => {
      log.info(`[electron-updater] download ${Math.round(p.percent)}% (${p.transferred}/${p.total})`);
      desktopDownloadPercent = Math.round(p.percent);
      pushDesktopUpdateState({ progressOnly: true });
    });
    autoUpdater.on('error', (err) => {
      log.error('[electron-updater] error:', err);
      // If this happened while a "Restart now" was in flight, the app is not quitting after all.
      restartApplier.failed(err);
    });

    // Fires only after an explicit downloadUpdate() completes. Restarting to apply is the one step of a
    // desktop self-update that needs the user: the "Update Ready" toast offers it (announceUpdateReady).
    autoUpdater.on('update-downloaded', (info) => {
      log.info(`[electron-updater] update downloaded: ${info.version}`);
      desktopDownloadedVersion = info.version;
      desktopDownloadedFile = info.downloadedFile;
      pushDesktopUpdateState();
      if (suppressDesktopRestartPrompt) {
        // No toast now: the reminder offers it every 90 minutes (right away only if a reminder came due while
        // the download ran), and autoInstallOnAppQuit applies it if the app is closed first.
        suppressDesktopRestartPrompt = false;
        deferredDesktopVersion = info.version;
        log.info('[electron-updater] deferred — the reminder will offer it; it also installs on the next quit');
        readyReminder.start();
        readyReminder.notifyReady();
        return;
      }
      announceUpdateReady();
    });

  }

  // (offeredDesktopVersion stays session-only: cross-restart dedupe is the persisted
  //  lastOfferedDesktopVersion watermark, read through decideDesktopAction.)

  // A crash between atomicWrite's tmp and rename leaves a uniquely-named orphan no later write
  // touches: sweep them once per launch.
  try {
    const userData = app.getPath('userData');
    for (const f of fs.readdirSync(userData)) {
      // Only OTHER processes' OLD orphans: never a tmp this process may be mid-writing, and never
      // one younger than a minute — an atomic write finishes in milliseconds, so age, not pid
      // reuse, is what makes a tmp provably dead (a fixed age check, not a wait or a retry).
      const m = /^(?:update-schedule|pending-engine)\.json\.(\d+)\..+\.tmp$/.exec(f);
      if (m && Number(m[1]) !== process.pid) {
        const full = path.join(userData, f);
        try {
          if (Date.now() - fs.statSync(full).mtimeMs > 60 * 1000) fs.rmSync(full, { force: true });
        } catch { /* best effort */ }
      }
    }
  } catch { /* best effort */ }

  // Long-lived sessions: re-check periodically. The tick is cheap and only ASKS update-schedule.js
  // whether a check is DUE — hourly for an @langware.ai account, daily otherwise, anchored to the
  // persisted last check so a restart does not reset it (FLOWPAD-2308). The update-cycle harness
  // interval bypasses the schedule: that interval IS the cadence under test. Launch-time is
  // handled by the pre-start flow, not here.
  const harnessTickMs = updateTest.checkIntervalMs();
  const tick = setInterval(() => {
    runScheduledUpdateCheck({ bypassSchedule: !!harnessTickMs })
      .catch((err) => log.warn(`[update] scheduled pass failed: ${err.message}`)); // a sync throw must not become an unhandled rejection
  }, harnessTickMs || updateSchedule.SCHEDULER_TICK_MS);
  if (typeof tick.unref === 'function') tick.unref();
  watchAccountChanges();
}

// One automatic pass at a time: a tick that lands while the previous one still awaits the feed or
// a dialog does nothing ("prevent duplicate or concurrent update checks").
let autoCheckInFlight = false;

/**
 * One periodic pass over BOTH channels, behind the schedule. Desktop: a newer build is downloaded
 * once (persisted offer dedupe), or re-downloaded from cache when it was adopted before.
 * Package (PyPI): the background prepare and its "Update Ready" — without this a user who keeps the app
 * open across a backend release never hears about it.
 */
async function runScheduledUpdateCheck({ bypassSchedule = false, launchDesktop = null } = {}) {
  if (autoCheckInFlight) {
    // `launchDesktop`: the launch's background look found a newer desktop while a pass runs — owe it
    // (the follow-up works from the answer it recorded).
    if (launchDesktop) followUpDesktop = true;
    return;
  }
  armAccountWatch(); // a watch that died (or never armed on a fresh install) is back within one tick
  const state = scheduleStore.read(); // one read per pass; the record* writers re-read at their write
  // Pass shape: 'scheduled' hits the feed and runs both halves; 'engine-retry' is the ENGINE
  // channel's own backoff (its failure must not drag the desktop feed along); 'follow-up' finishes
  // a half blocked by an offer/download, from the cached answer, and never records failures —
  // otherwise every 5-minute tick would inflate a streak the backoff never paced.
  let pass = 'scheduled';
  let feedBackoffOnly = false; // due only to retry the failing FEED: the engine keeps its own cadence
  // While the feed fails, the engine keeps its interval on its own clock — the feed's backoff never starves it.
  const engineOwnDue = !bypassSchedule && !launchDesktop
    && updateSchedule.engineIntervalDue({ state, intervalMs: currentIntervalMs(), now: Date.now() });
  if (launchDesktop) {
    pass = 'desktop'; // already answered by the launch's background look: handled like the periodic one
  } else if (!bypassSchedule) {
    const check = updateSchedule.shouldAutoCheck({ state, intervalMs: currentIntervalMs(), now: Date.now() });
    if (check.due) {
      feedBackoffOnly = check.reason === 'backoff';
      followUpRetries = 0; // a fresh interval starts a fresh retry streak
      log.info(`[update] periodic check due (${check.reason})`);
    } else if (followUpDesktop || followUpPackage) {
      // Follow-up outranks the engine retry: a stuck engine (held behind a pending desktop) stays
      // "due" tick after tick, and the blocked DESKTOP work is exactly what unblocks it.
      pass = 'follow-up';
    } else if (updateSchedule.engineRetryDue({ state, now: Date.now() })) {
      pass = 'engine-retry'; // paced by its backoff, so it never starves the 20-minute desktop look below
      log.info('[update] engine check retry due (engine backoff)');
    } else if (engineOwnDue) {
      pass = 'engine-due'; // the engine half alone; the desktop look comes on the next tick
      log.info('[update] engine check due (its own interval: the desktop feed is failing)');
    } else if (updateSchedule.desktopCheckDue({ state, now: Date.now() })) {
      pass = 'desktop'; // the 20-minute look at the desktop feed, for every account (the engine half does not run)
      log.info('[update] desktop check due (every 20 minutes)');
    } else {
      return;
    }
  }
  autoCheckInFlight = true;
  const desktopWasBlocked = followUpDesktop;
  const packageWasBlocked = followUpPackage;
  if (pass !== 'engine-retry' && pass !== 'engine-due' && pass !== 'desktop') followUpDesktop = false; // an engine-only pass never runs the desktop half: its debt is kept
  followUpPackage = false;
  try {
    const last = state.lastResult || {};
    // A follow-up works from the cached answer — guarded against a stale 'available' naming a
    // version the running app already is (a scheduled pass always gets a fresh answer instead).
    const cached = (pass === 'follow-up' && desktopWasBlocked && last.state === 'available'
      && last.version && isNewer(app.getVersion(), last.version)) ? last.version : null;
    const desktopLatest = pass === 'engine-due' ? null : pass === 'scheduled' ? await getDesktopUpdateVersion()
      : pass === 'desktop' ? (launchDesktop || await getDesktopUpdateVersion({ desktopOnly: true })) : cached;
    if (desktopLatest) {
      // A newer release than the one being downloaded: cancel that download, so only the latest is offered.
      if (desktopDownloadInFlight && desktopDownloadVersion && isNewer(desktopDownloadVersion, desktopLatest)) {
        log.info(`[electron-updater] ${desktopLatest} supersedes the download of ${desktopDownloadVersion}`);
        desktopDownloadToken.cancel();
        await desktopDownloadDone;
      }
      const action = updateSchedule.decideDesktopAction({
        state: scheduleStore.read(), // fresh: the awaits above may have recorded an offer/adoption meanwhile
        version: desktopLatest, isNewer,
        deferredVersion: deferredDesktopVersion, offeredThisSession: offeredDesktopVersion,
      });
      if (action === 'announce') {
        // This exact version already being offered or on its way is NOT a debt — re-arming follow-up
        // for it would spin a pass every tick (starving the engine retry) for nothing.
        const alreadyHandling = (offerInProgress && desktopLatest === offerVersion)
          || (desktopDownloadInFlight && desktopLatest === desktopDownloadVersion);
        if (alreadyHandling) {
          // nothing owed
        // Not while another offer or a download runs. The offer is LAUNCHED, not awaited.
        } else if (!offerInProgress && !desktopDownloadInFlight && !packageUpdateInFlight) {
          startOffer(desktopLatest)
            // The streak resets when the offer SUCCEEDS — never at launch, where a deterministically
            // failing offer would reset itself every tick and the retry cap would never bite.
            .then(() => { followUpRetries = 0; })
            .catch((err) => {
              log.warn(`[update] offer failed: ${err.message}`);
              rearmFollowUp({ desktop: true }); // retried from the cache on a near tick, capped
            })
            // The engine debt is armed ONCE, when the offer settles — not every tick under it.
            .finally(() => { followUpPackage = true; });
          return;
        } else {
          followUpDesktop = true; // a DIFFERENT offer/download runs: retried on a near tick, not in a day
        }
      } else if (action === 'resume' && desktopDownloadedVersion !== desktopLatest && !desktopDownloadInFlight) {
        // Announced this session (the user may have said "Update now") and the download was lost:
        // continue it — no deferral, no reminder, nothing the user did not ask for. The watermark
        // is still spent on landing, exactly like the original desktop-only announcement.
        downloadDesktopUpdateInBackground({ version: desktopLatest, onDownloaded: recordOfferedWhenDownloaded(desktopLatest) });
      } else if ((action === 'adopt' || action === 'redownload') && !desktopDownloadInFlight) {
        adoptDesktopUpdateSilently(desktopLatest, action);
      }
    }
    // The engine half runs on scheduled passes (but not ones due only to the FEED's backoff — the
    // engine is not what failed — unless the engine's own interval is due too), on its own interval
    // while the feed fails, on its own retry, and on a follow-up that owes it.
    // While an engine update waits to be applied (the user said Later), every pass also looks for a newer
    // release — the 20-minute desktop pass included — and prepares it in place of the waiting one, quietly:
    // no second toast and never two engine updates side by side; the indicator and the popover name the new one.
    const engineOnOwnClock = pass === 'engine-due' || (pass === 'scheduled' && feedBackoffOnly && engineOwnDue);
    const engineDue = (pass === 'scheduled' && !feedBackoffOnly) || engineOnOwnClock || pass === 'engine-retry' || packageWasBlocked;
    const waiting = engineUpdateWaiting();
    if (!engineDue && waiting && pass !== 'follow-up') {
      // Nothing recorded: the engine's own cadence and backoff are not what this look is for.
      await checkPackageUpdateInBackground({ label: 'waiting engine update', desktopJustChecked: true, quiet: true });
    } else if (engineDue) {
      const pkg = await checkPackageUpdateInBackground({ desktopJustChecked: pass === 'scheduled', quiet: waiting }); // that pass just looked at the feed
      // The engine's own clock (engineIntervalDue): stamped whatever the answer, so a hold or a failure does not
      // re-fire it every tick.
      scheduleStore.write(updateSchedule.recordEngineCheck(scheduleStore.read(), { at: Date.now() }));
      if (pkg === 'blocked') followUpPackage = true;
      // 'offer-open': the offer's .finally re-arms the engine debt once, when it settles.
      // 'held': nothing owed — the hold lifts only via a restart, which re-checks the engine; an
      // engine-RETRY that was held is paced forward so engineRetryDue stops firing every tick.
      else if (pkg === 'held' && pass === 'engine-retry') scheduleStore.write(updateSchedule.recordEngineAttempt(scheduleStore.read(), { at: Date.now() }));
      // The engine channel keeps its own streak (recordEngineFailure/engineRetryDue): a PyPI error
      // retries on the engine backoff without sending the desktop feed back to the network — and a
      // follow-up pass never records, it only finishes what a dialog blocked.
      else if (pkg === 'failed' && pass !== 'follow-up') scheduleStore.write(updateSchedule.recordEngineFailure(scheduleStore.read(), { at: Date.now() }));
      else if (pkg === 'ran' && (Number(scheduleStore.read().engineFailureCount) || 0) > 0) scheduleStore.write(updateSchedule.recordEngineSuccess(scheduleStore.read()));
    }
    followUpRetries = 0; // the pass completed without throwing
  } catch (err) {
    log.warn(`[update] periodic check failed: ${err.message}`);
    // The debt this pass was carrying was not paid: give it back so a near tick retries it, capped.
    rearmFollowUp({ desktop: desktopWasBlocked && pass !== 'engine-retry' && pass !== 'engine-due', pkg: packageWasBlocked });
  } finally {
    autoCheckInFlight = false;
  }
}

// A pass left work behind a transient blocker (a running offer or download): the next
// tick finishes that half from the cached answer instead of waiting out the whole interval. One debt
// flag per half — an engine-retry pass must not erase the desktop's, and vice versa.
let followUpDesktop = false;
let followUpPackage = false;

// A deterministic error must not retry a debt every 5 minutes forever: after this many consecutive
// FAILED passes the debt is dropped (logged) and the next regular interval starts clean. This CAPS
// existing retries; any pass that completes resets the streak.
const MAX_FOLLOW_UP_RETRIES = 3;
let followUpRetries = 0;
function rearmFollowUp({ desktop = false, pkg = false } = {}) {
  if (++followUpRetries > MAX_FOLLOW_UP_RETRIES) {
    log.warn(`[update] follow-up gave up after ${MAX_FOLLOW_UP_RETRIES} failed passes; waiting for the next interval`);
    return;
  }
  if (desktop) followUpDesktop = true;
  if (pkg) followUpPackage = true;
}

// ONE offer at a time, without freezing the scheduler under it: a tick LAUNCHES the offer and moves on.
// `offerInProgress` is set synchronously — it closes the async gap while the offer asks PyPI which
// engine rides along (the popover's desktop button waits for it too: desktopUpdateBusy).
let offerInProgress = false;
let offerVersion = null;      // the version being offered

/** The desktop-only announcement is spent only when its download LANDS (see offerDesktopUpdate). */
function recordOfferedWhenDownloaded(version) {
  return () => scheduleStore.write(updateSchedule.recordOffered(scheduleStore.read(), { version }));
}

/**
 * Launch an offer, from any path: `offerInProgress` is set SYNCHRONOUSLY. Every offer must go through
 * here — a bare offerDesktopUpdate() call is invisible to alreadyHandling, and re-creates the phantom
 * follow-up loop.
 */
function startOffer(version) {
  offerInProgress = true;
  offerVersion = version;
  return offerDesktopUpdate(version).finally(() => { offerInProgress = false; offerVersion = null; });
}

/**
 * Take a desktop update WITHOUT announcing it (decideDesktopAction said 'adopt' or 'redownload') —
 * the version was announced before a restart, or the feed regressed to an older (still
 * newer-than-running) release after a pull. Deferred, exactly as if the user had said "Later":
 * the download runs, applies on the next quit (autoInstallOnAppQuit), and the 90-minute reminder
 * offers the restart — so a held engine always has a way forward. A fresh adoption is persisted
 * (recordAdopted); a 'redownload' only resumes one recorded before.
 */
function adoptDesktopUpdateSilently(version, action) {
  log.info(`[electron-updater] ${version} ${action === 'redownload'
    ? 'was adopted before; resuming its download' : 'is not announceable (offered before, or a feed regression); downloading without a prompt'}`);
  offeredDesktopVersion = version;
  pendingDesktopVersion = version;
  deferredDesktopVersion = version;
  if (action === 'adopt') scheduleStore.write(updateSchedule.recordAdopted(scheduleStore.read(), { version }));
  downloadDesktopUpdateInBackground({ promptOnReady: false, version });
  readyReminder.start();
}

// True while a package check, its prepare or the upgrade it starts is in progress.
let packageUpdateInFlight = false;
// Desktop version already announced as ready (or adopted without a toast) — never re-offered this
// session; it installs on the next quit.
let deferredDesktopVersion = null;
// A downloadUpdate() is running: a periodic tick must not start another one
// (electron-updater would coalesce it, but the call resets the suppress flag).
let desktopDownloadInFlight = false;
let desktopDownloadVersion = null;        // version being downloaded
let desktopDownloadToken = null;          // CancellationToken of that download
let desktopDownloadDone = Promise.resolve();

/**
 * Package (PyPI) update check: a newer release is prepared in the background (downloaded, staged and
 * checked while the running engine serves) and then announced as ready (announceUpdateReady) — it is
 * installed only when the user asks (update-activate). Periodic ticks compare against PyPI so a newer
 * release is prepared as soon as it exists; the post-boot launch check passes compareWithPypi=false to
 * keep deferring to the cloud policy verdict. Skipped in dev (would reinstall under a live dev
 * backend) and while a previous check is still running.
 */
async function checkPackageUpdateInBackground({ compareWithPypi = true, label = 'periodic', desktopJustChecked = false, quiet = false } = {}) {
  if (isDev) return;
  if (!uvManager || !mainWindow || mainWindow.isDestroyed()) return;
  if (!uvManager.getInstalledFlowBin()) {
    // Nothing is installed (the first-time setup failed): there is nothing to "update". An "Update Available"
    // dialog here sent the user down the upgrade path instead of the first-time setup and its Retry.
    log.info(`[uv] ${label} package check skipped: flowpad is not installed`);
    return;
  }
  if (await engineChangeAllowedAfterRecheck(`${label} package check`, { desktopJustChecked }) !== 'allow') {
    // A newer desktop is on its way — or we could not tell whether one is. The engine is updated BY the new
    // desktop (it may need a Python pin, or a start contract, that only the new desktop knows) — an old desktop
    // upgrading it first is what left users stuck. So: no separate engine dialog until the desktop is current.
    log.info(`[uv] ${label} package check skipped: the desktop is updated first`);
    return 'held'; // the desktop goes first; a hold only lifts via a restart, which re-checks the engine itself
  }
  if (packageUpdateInFlight) {
    log.info(`[uv] ${label} package check skipped: previous check/upgrade still running`);
    // A running OFFER re-arms the engine debt itself when it settles — re-arming here would spin a
    // follow-up every tick under it. Anything else is an ordinary transient block.
    return offerInProgress ? 'offer-open' : 'blocked';
  }
  packageUpdateInFlight = true;
  try {
    log.info(`[uv] ${label} package check`);
    // uv-manager swallows PyPI failures into null answers ("no update"), so a thrown error almost
    // never reaches us — its failure counter is how THIS window reports an unreachable PyPI.
    // Before/after comparison, not a shared flag: a concurrent lookup elsewhere cannot mask (only
    // at worst duplicate) a failure that happened during this check.
    const lookupFailuresBefore = uvManager.pypiLookupFailures || 0;
    await uvManager.checkForUpdatesInBackground(mainWindow, {
      onUnrecovered: (err) => showStartupErrorPanel(describeStartupFailure(err), { retryable: false }),
      sendStatus,
      waitForBackend,
      backendUrl: BACKEND_URL,
      cloudUrl: FLOWPAD_CLOUD_URL,
      compareWithPypi,
      // Asked again after the background prepare: a desktop found meanwhile goes first.
      engineChangeAllowed: async () => (await engineChangeAllowedAfterRecheck(`${label} package check, after the prepare`)) === 'allow',
      // Prepared and checked: the "Update Ready" toast, not a dialog. `quiet` (a newer release replacing the one
      // already waiting): no new toast — the indicator and the popover show the new version, the reminder names it.
      onReady: () => (quiet ? pushUpdateReadyState() : announceUpdateReady()),
    });
    return (uvManager.pypiLookupFailures || 0) > lookupFailuresBefore ? 'failed' : 'ran';
  } catch (err) {
    log.warn(`[uv] ${label} package check failed: ${err.message}`);
    return 'failed'; // the scheduler starts the ENGINE backoff — a transient PyPI failure is not a day's wait
  } finally {
    packageUpdateInFlight = false;
  }
}

// A newer desktop build was found this session (and not yet applied): engine updates wait for it.
let pendingDesktopVersion = null;
// The desktop version whose update screen we already showed (the periodic check must not show it again).
let offeredDesktopVersion = null;
// The desktop version that finished downloading and waits for a restart.
let desktopDownloadedVersion = null;
/** Its installer on disk. */
let desktopDownloadedFile = null;
// The "Update Ready" toast was held back because the app was still starting (it lives in the app's UI).
let updateReadyPostponed = false;
function offerPostponedRestartPrompt() {
  if (!updateReadyPostponed) return;
  updateReadyPostponed = false;
  announceUpdateReady();
}

// The engine version offered together with a desktop update, saved for the NEW desktop to install (update-plan.js).
function pendingEnginePath() {
  return path.join(app.getPath('userData'), 'pending-engine.json');
}
const pendingEngineStore = {
  read() { try { return JSON.parse(fs.readFileSync(pendingEnginePath(), 'utf8')); } catch { return null; } },
  write(state) {
    try { atomicWrite(pendingEnginePath(), JSON.stringify(state)); } catch (err) { log.warn(`[update] could not save the pending engine version: ${err.message}`); }
  },
  clear() { try { fs.rmSync(pendingEnginePath(), { force: true }); } catch { /* best effort */ } },
};

// FLOWPAD-2308: the persisted check schedule — when the last check happened and what it answered,
// the failure streak, the last version announced. update-schedule.js owns the shape and every decision.
function schedulePath() { return path.join(app.getPath('userData'), updateSchedule.SCHEDULE_FILE); }
const scheduleStore = {
  read() { return updateSchedule.readScheduleState((p) => fs.readFileSync(p, 'utf8'), schedulePath()); },
  write(state) {
    try { updateSchedule.writeScheduleState((p, text) => atomicWrite(p, text), schedulePath(), state); }
    catch (err) { log.warn(`[update] could not save the update schedule: ${err.message}`); }
  },
};
// tmp + rename, the same pattern as the backend's app_config writes: a crash mid-write leaves the
// previous file, never a truncated one. The tmp name is unique (overlapping writers must not race
// on one name), and a failed rename does not leave it behind.
function atomicWrite(p, text) {
  const tmp = `${p}.${process.pid}.${Date.now()}.tmp`;
  try {
    fs.writeFileSync(tmp, text, 'utf8');
    try {
      fs.renameSync(tmp, p);
    } catch (err) {
      // Only a lock held by another process (Windows anti-virus / indexer) is worth the in-place
      // overwrite — the pre-PR behavior. Anything else (ENOSPC, EROFS…) would fail the overwrite
      // too, and half-writing the target is exactly what this function exists to prevent.
      if (!['EPERM', 'EBUSY', 'EACCES'].includes(err.code)) throw err;
      fs.writeFileSync(p, text, 'utf8');
    }
  } finally {
    try { fs.rmSync(tmp, { force: true }); } catch { /* best effort */ }
  }
}

// The account the schedule follows: the hub-validated email the backend writes to the instance's
// config.json on login/logout/switch. Locally editable, but editing it only changes this machine's
// own check cadence.
const currentAccountEmail = () => updateSchedule.readAccountEmail((p) => fs.readFileSync(p, 'utf8'), path.join(INSTANCE_DIR, 'config.json'));
const currentIntervalMs = () => updateSchedule.intervalForEmail(currentAccountEmail());

/**
 * Login, logout and an account switch rewrite config.json (atomically, via os.replace — so the
 * DIRECTORY is watched; a watch on the file itself dies with the first replace). An interval-class
 * change re-evaluates the schedule right away; a missed event only waits for the next tick, which
 * re-reads the email anyway.
 */
// The watch callback, kept reachable at module level: tests drive it directly, because the OS's
// event delivery (fs.watch arming is itself async) is the one part that cannot be awaited deterministically.
let accountWatchEvent = null;
// In the update-cycle harness the debounce is zero so tests never wait on the wall clock.
const ACCOUNT_DEBOUNCE_MS = updateTest.isEnabled() ? 0 : 500;
let accountWatchInstalled = false;
function watchAccountChanges() {
  if (accountWatchInstalled) return; // a re-install would orphan the previous handler's live debounce
  accountWatchInstalled = true;
  let wasInternal = updateSchedule.isInternalEmail(currentAccountEmail());
  let debounce = null;
  accountWatchEvent = (filename) => {
    if (filename && filename !== 'config.json') return;
    clearTimeout(debounce);
    debounce = setTimeout(() => {
      const internal = updateSchedule.isInternalEmail(currentAccountEmail());
      if (internal === wasInternal) return;
      wasInternal = internal;
      log.info(`[update] account change: update checks now run ${internal ? 'hourly' : 'daily'}`);
      runScheduledUpdateCheck({ bypassSchedule: !!updateTest.checkIntervalMs() }) // the harness interval bypasses the schedule here too
        .catch((err) => log.warn(`[update] account-change pass failed: ${err.message}`));
    }, ACCOUNT_DEBOUNCE_MS);
    if (typeof debounce.unref === 'function') debounce.unref();
  };
  armAccountWatch();
}

// The live fs.watch handle, re-armed by every tick when it is down: on a fresh install the instance
// dir may not exist yet, and on Windows deleting the watched dir raises an async 'error' that —
// without a listener — would CRASH the main process. A dead watch is back within one tick; the
// per-tick email re-read keeps the schedule correct meanwhile.
let accountWatcher = null;
function armAccountWatch() {
  if (accountWatcher || !accountWatchEvent) return;
  try {
    fs.mkdirSync(INSTANCE_DIR, { recursive: true });
    const watcher = fs.watch(INSTANCE_DIR, (eventType, filename) => accountWatchEvent(filename));
    watcher.on('error', (err) => {
      log.warn(`[update] account watch stopped (${err.message}); re-armed on the next tick`);
      try { watcher.close(); } catch { /* already dead */ }
      if (accountWatcher === watcher) accountWatcher = null;
    });
    if (typeof watcher.unref === 'function') watcher.unref(); // never keeps the app alive
    accountWatcher = watcher;
  } catch (err) {
    accountWatcher = null;
    log.warn(`[update] not watching for account changes (${err.message}); re-armed on the next tick`);
  }
}

// "Update ready — restart now?" offered again every 90 minutes to a user who said Later (update-plan.js).
// "Update Ready" offered again every 90 minutes while an update stays ready (update-plan.js).
const readyReminder = createReadyReminder({
  isReady: () => updateReadyState().ready && updateToastCanShow(),
  show: () => announceUpdateReady({ reminder: true }),
});

/**
 * What is downloaded, prepared and checked, ready to apply — ONE state for both channels, which the "Update
 * Ready" toast, the top bar's indicator and the version popover all show:
 *   desktop (+ the engine saved to ride it): the new desktop is downloaded; applying it restarts FlowPad and the
 *     new desktop installs the engine (update-plan.js).
 *   engine only: a release prepared in the background for THIS desktop (uvManager.preparedEngine), while no
 *     newer desktop goes first; applying it swaps the engine offline and reloads the window, Electron keeps running.
 */
function updateReadyState() {
  const installedEngine = (uvManager && uvManager.getInstalledVersionSync()) || null;
  const desktopTo = desktopDownloadedVersion && isNewer(app.getVersion(), desktopDownloadedVersion) ? desktopDownloadedVersion : null;
  if (desktopTo) {
    const saved = pendingEngineStore.read();
    const engineTo = saved && saved.desktopVersion === desktopTo ? saved.engineVersion : null;
    return {
      ready: true, restart: true,
      desktop: { from: app.getVersion(), to: desktopTo },
      engine: engineTo && (!installedEngine || isNewer(installedEngine, engineTo)) ? { from: installedEngine, to: engineTo } : null,
    };
  }
  const prepared = uvManager && engineChangeAllowedNow() ? uvManager.preparedEngine() : null;
  if (prepared && (!installedEngine || isNewer(installedEngine, prepared.version))) {
    return { ready: true, restart: false, desktop: null, engine: { from: installedEngine, to: prepared.version } };
  }
  return { ready: false, restart: false, desktop: null, engine: null };
}
/** An engine-only update is prepared and waits for the user ("Later"): no desktop update goes first. */
function engineUpdateWaiting() {
  const state = updateReadyState();
  return state.ready && !state.restart && !!state.engine;
}
const readyKey = (s) => (s.ready ? `${(s.desktop && s.desktop.to) || ''}|${(s.engine && s.engine.to) || ''}` : null);

/** The toast lives in the app's UI: not while it is starting, applying an update, or installing. */
function updateToastCanShow() {
  return backendReady && !restartApplier.busy && !activationInFlight && !!mainWindow && !mainWindow.isDestroyed()
    && !(uvManager && uvManager.isInstalling());
}

/** Tell the UI what is ready (the indicator and the popover); a reminder ends once nothing is pending. */
function pushUpdateReadyState() {
  const state = updateReadyState();
  if (!state.ready) {
    readyReminder.stop();
    pendingToast = false;
  }
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('update-ready-state', state);
  return state;
}

/**
 * An update became ready (or a reminder came due): ONE non-blocking "Update Ready" toast for the whole set —
 * Restart / Later, gone after 30 seconds — and the 90-minute reminder while it stays pending. The same ready
 * set is toasted once; only the reminder repeats it. Nothing here waits for the user: Restart is update-activate.
 */
let announcedReadyKey = null;
// A toast asked for and not yet taken by the UI (update-ready-take-toast): the renderer may still be mounting when
// it is sent, so it takes it on mount too — once, whichever comes first.
let pendingToast = false;
function announceUpdateReady({ reminder = false } = {}) {
  const state = pushUpdateReadyState();
  const key = readyKey(state);
  if (!key) return;
  if (state.desktop) deferredDesktopVersion = state.desktop.to; // told: not offered again this session
  readyReminder.start(); // idempotent: a running reminder keeps its schedule
  if (!reminder && key === announcedReadyKey) return; // the same ready set again (a later check): no second toast
  if (!updateToastCanShow()) {
    // Still starting: offered once the app is up (offerPostponedRestartPrompt). Busy applying: the reminder retries.
    if (!backendReady) updateReadyPostponed = true;
    log.info('[update] "Update Ready" postponed: FlowPad is not ready for it yet');
    return;
  }
  announcedReadyKey = key;
  // The toast blocks nothing: a harness run shows it too unless it scripted the answer.
  const scripted = !updateTest.isScripted('restart') ? null : updateTest.answerFor('restart', { version: state.desktop && state.desktop.to, savedEngine: state.engine && state.engine.to });
  if (scripted === 0) { void activateUpdate('update-test'); return; }
  log.info(`[update] update ready (${state.desktop ? `desktop ${state.desktop.to}` : ''}${state.desktop && state.engine ? ' + ' : ''}${state.engine ? `engine ${state.engine.to}` : ''})${scripted !== null ? ' — scripted Later' : ' — "Update Ready" shown'}; reminded every 90 minutes while pending`);
  if (scripted === null) {
    pendingToast = true;
    mainWindow.webContents.send('update-ready-toast', state);
  }
}

/**
 * "Restart" (the toast, the indicator's popover): apply the ready set through the existing paths — a desktop
 * update is the old prompt's "Restart now" (consent to the saved engine, restartApplier); an engine-only one is
 * the version popover's upgrade (offline swap, server restarted, window reloaded — Electron keeps running). One
 * activation at a time.
 */
let activationInFlight = false;
async function activateUpdate(source) {
  if (activationInFlight || restartApplier.busy) return { started: false, reason: 'busy' };
  const state = updateReadyState();
  if (!state.ready) return { started: false, reason: 'not-ready' };
  // A background check or prepare still running: its prepare could replace (or clear) the engine being applied.
  if (packageUpdateInFlight || (uvManager && uvManager.isInstalling())) return { started: false, reason: 'busy' };
  activationInFlight = true;
  try {
    if (state.desktop) {
      log.info(`[update] applying desktop ${state.desktop.to}${state.engine ? ` + engine ${state.engine.to}` : ''} (${source}): restarting`);
      readyReminder.stop();
      markPendingEngineConsented(pendingEngineStore); // agreeing to restart = agreeing to the saved engine version
      // Stops the backend first, then quitAndInstall(silent, relaunch): the NSIS build is not one-click
      // (oneClick:false), so the default would open the Setup wizard and wait.
      return { started: (await restartApplier.apply()) !== false };
    }
    log.info(`[update] applying engine ${state.engine.to} (${source}): the desktop keeps running`);
    const result = await upgradeEngine(state.engine.to);
    pushUpdateReadyState();
    return { started: true, ...result };
  } finally {
    activationInFlight = false;
  }
}

/**
 * A newer desktop build was found: download it in the background — never a question before it is ready. With a
 * newer engine too, that engine version is saved for the NEW desktop (it installs it after the restart,
 * update-plan.js) and prepared during the download; the running engine is NOT touched now. Once the download lands,
 * "Update Ready" offers the restart (announceUpdateReady). The persisted "offered" watermark is spent only when the
 * download LANDS — a failed or interrupted one leaves the version announceable.
 */
async function offerDesktopUpdate(desktopLatest) {
  offeredDesktopVersion = desktopLatest; // session dedupe is immediate; the persisted watermark waits for the download
  pendingDesktopVersion = desktopLatest;
  let engineStatus = null;
  let engineStatusUnknown = false;
  const lookupFailuresBefore = (uvManager && uvManager.pypiLookupFailures) || 0;
  try {
    engineStatus = uvManager ? await uvManager._pypiUpdateStatus() : null;
  } catch (err) {
    // resolveCompatibleEngineVersion inside the status can throw: fall back to the desktop-only
    // offer — the desktop update must not be lost to an engine-status hiccup.
    engineStatusUnknown = true;
    log.warn(`[update] engine status unavailable for the offer: ${err.message}`);
  }
  if (uvManager && (uvManager.pypiLookupFailures || 0) > lookupFailuresBefore) engineStatusUnknown = true;
  const both = decideOffer({ desktopLatest, engineStatus }) === 'both';
  if (both) {
    savePendingEngine(pendingEngineStore, { engineVersion: engineStatus.latestVersion, desktopVersion: desktopLatest });
    uvManager.deferPackageVersion(engineStatus.latestVersion); // no separate engine offer for this version
  } else if (!engineStatusUnknown) {
    // An engine version saved alongside an earlier offer must not ride this desktop — but only when we KNOW
    // there is no engine to offer; an unanswered PyPI is not a withdrawal.
    pendingEngineStore.clear();
  }
  log.info(`[update] desktop ${desktopLatest}${both ? ` + engine ${engineStatus.latestVersion}` : ''} offered: downloading in the background ("Update Ready" once it is)`);
  downloadDesktopUpdateInBackground({ version: desktopLatest, onDownloaded: recordOfferedWhenDownloaded(desktopLatest) });
  return both ? 'both' : 'desktop';
}

/**
 * Latest desktop build available on the update feed, or null when there's no
 * newer version (or the app is unpackaged / the check failed). Checks WITHOUT
 * downloading (autoDownload is false), so it's safe to await before boot to
 * decide whether to fold the desktop update into the pre-start prompt.
 */
async function getDesktopUpdateVersion({ desktopOnly = false } = {}) {
  // desktopOnly: the extra launch/20-minute look at the desktop feed (DESKTOP_INTERVAL_MS). It neither anchors the
  // shared cadence nor starts the backoff, and a failure keeps the last answer instead of 'unknown' (which
  // would hold the engine on a hiccup of a check the schedule did not even ask for).
  const record = desktopOnly ? recordDesktopOnlyCheck : recordCheck;
  if (!app.isPackaged || process.windowsStore) return record({ state: 'unsupported' }).version;
  try {
    const result = await autoUpdater.checkForUpdates();
    if (!result) return record({ state: 'unsupported' }).version; // the updater is inactive
    const latest = result.updateInfo && result.updateInfo.version;
    if (!latest) return record({ state: 'unknown', reason: 'the update feed returned no version' }).version;
    return record(isNewer(app.getVersion(), latest) ? { state: 'available', version: latest } : { state: 'current' }).version;
  } catch (err) {
    log.warn(`[electron-updater] desktop update check failed: ${err.message}`);
    return record({ state: 'unknown', reason: `update check failed: ${err.message}` }).version;
  }
}

function recordDesktopOnlyCheck(status) {
  scheduleStore.write(updateSchedule.recordDesktopCheck(scheduleStore.read(), { at: Date.now(), result: status }));
  if (status.state === 'unknown') return desktopStatus; // keep the last answer
  return setDesktopStatus(status);
}

/**
 * setDesktopStatus + feed the schedule: every check — launch, periodic or recovery — anchors the
 * cadence; a failed one starts the backoff instead (FLOWPAD-2308).
 */
function recordCheck(status) {
  // A failed check never replaces a newer desktop already known: it is still out there, and the engine still waits for
  // it (the persisted lastResult is kept the same way by recordFailure).
  const keepKnown = status.state === 'unknown' && desktopStatus.state === 'available'
    && desktopStatus.version && isNewer(app.getVersion(), desktopStatus.version);
  const answered = keepKnown ? { ...status } : setDesktopStatus(status);
  if (keepKnown) log.info(`[update] the desktop check failed (${status.reason || 'no answer'}) — keeping the known desktop ${desktopStatus.version}`);
  scheduleStore.write(answered.state === 'unknown'
    ? updateSchedule.recordFailure(scheduleStore.read(), { at: Date.now() })
    : updateSchedule.recordSuccess(scheduleStore.read(), { result: answered, at: Date.now() }));
  return answered;
}

// What the last desktop update check found — the input of engineChangePolicy (update-plan.js). 'unknown' until a
// check answers: a check that failed or is still running is NOT "no newer desktop".
let desktopStatus = { state: 'unknown', reason: 'not checked yet' };
let lastDesktopAnswer = null; // the last status the feed actually answered (current / available / unsupported)
function setDesktopStatus(status) {
  desktopStatus = { version: null, ...status };
  if (desktopStatus.state !== 'unknown') lastDesktopAnswer = desktopStatus;
  updateTest.event('desktop-check', { running: app.getVersion(), ...desktopStatus });
  return desktopStatus;
}

/**
 * May the RUNNING desktop change the engine now? 'allow' | 'hold' | 'desktop-first' (update-plan.js). Anything that
 * upgrades the engine asks here, and says why it was held.
 */
function engineChangeAllowed(context, { mustInstall = false, quiet = false } = {}) {
  const desktop = pendingDesktopVersion ? { state: 'available', version: pendingDesktopVersion } : desktopStatus;
  const policy = engineChangePolicy({ desktop, mustInstall });
  if (policy !== 'allow' && !quiet) {
    const why = desktop.state === 'available'
      ? `desktop ${desktop.version} is pending`
      : `desktop update status is ${desktop.state}${desktop.reason ? ` (${desktop.reason})` : ''}`;
    log.info(`[update] engine change ${policy} (${context}): ${why}`);
    updateTest.event('engine-change', { context, policy, reason: why });
  }
  return policy;
}

/**
 * engineChangeAllowed, but a hold that rests only on an unanswered desktop check ('unknown': a GitHub 504, a dropped
 * or switched network) looks at the feed again first — the desktop-only check, bounded like the launch check. No
 * answer is no newer desktop either, and the next scheduled look can be hours away (the failure backoff): seen on a
 * 0.2.59 desktop, the newest, whose engine upgrade was held for over an hour by one ERR_NETWORK_CHANGED. Used where
 * an engine change would otherwise wait on that old failure: the popover's Upgrade, the post-boot and engine-retry
 * checks, the postponed prepare. A pass that has just looked at the feed passes `desktopJustChecked` — no second look.
 */
async function engineChangeAllowedAfterRecheck(context, { desktopJustChecked = false } = {}) {
  let policy = engineChangeAllowed(context);
  const onlyUnanswered = () => policy !== 'allow' && !pendingDesktopVersion && desktopStatus.state === 'unknown';
  if (!onlyUnanswered()) return policy;
  if (!desktopJustChecked) {
    log.info(`[update] ${context}: the desktop update status is unknown (${desktopStatus.reason || 'no answer'}) — checking the feed again`);
    await updateRecovery.boundedCheck(() => getDesktopUpdateVersion({ desktopOnly: true }), { ms: updateTest.checkBoundMs() });
    policy = engineChangeAllowed(`${context}, after checking the feed again`);
    if (!onlyUnanswered()) return policy;
  }
  // The feed still does not answer (a GitHub outage, a proxy that blocks it). Desktop-first stays whenever a newer
  // desktop is KNOWN — from this session or the last answer kept on disk. Otherwise the engine is not held hostage to
  // the feed: it is checked against THIS desktop's compatibility contract instead — every path from here resolves and
  // asserts the release fail-closed (resolveCompatibleEngineVersion / _assertCandidateCompatible: unreadable or missing
  // metadata is refused), stages and checks it before asking, and verifies the installed pair (rollback) after.
  const known = lastKnownNewerDesktop();
  if (known) {
    log.info(`[update] ${context}: the desktop feed does not answer, and desktop ${known} was found before — the engine waits for it`);
    return policy;
  }
  log.info(`[update] ${context}: the desktop feed does not answer and no newer desktop is known — the engine is checked against this desktop's compatibility contract instead`);
  updateTest.event('engine-change', { context, policy: 'allow', reason: 'desktop feed unavailable: compatibility-checked fallback' });
  return 'allow';
}

/**
 * engineChangeAllowedAfterRecheck's verdict without the network (what is ready to offer is decided often): allowed,
 * or held only because the feed has not answered and no newer desktop is known — the compatibility-checked fallback.
 */
function engineChangeAllowedNow() {
  if (engineChangeAllowed('update ready state', { quiet: true }) === 'allow') return true;
  return !pendingDesktopVersion && desktopStatus.state === 'unknown' && !lastKnownNewerDesktop();
}

/** A newer desktop known before the feed stopped answering: this session's last answer, or the one kept on disk. */
function lastKnownNewerDesktop() {
  const newer = (r) => (r && r.state === 'available' && r.version && isNewer(app.getVersion(), r.version) ? r.version : null);
  return newer(lastDesktopAnswer) || newer((scheduleStore.read() || {}).lastResult);
}

/**
 * Start downloading the desktop update in the background. Requires a prior
 * getDesktopUpdateVersion() / checkForUpdates() that found an update.
 *
 * promptOnReady=true  → the `update-downloaded` handler shows "Update Ready" (announceUpdateReady).
 * promptOnReady=false → deferred: no toast now; the 90-minute reminder offers it, and it applies on
 *                       the next quit/restart (autoInstallOnAppQuit).
 */
function downloadDesktopUpdateInBackground({ promptOnReady = true, version = null, onDownloaded = null } = {}) {
  if (desktopDownloadInFlight) {
    log.info('[electron-updater] download already in progress; not restarting it');
    return;
  }
  desktopDownloadInFlight = true;
  desktopDownloadVersion = version;
  if (desktopDownloadedVersion) {
    // electron-updater removes the installer it downloaded before: it is no longer there to apply.
    log.info(`[electron-updater] ${desktopDownloadedVersion} is no longer ready: downloading ${version || 'a newer build'}`);
    desktopDownloadedVersion = null;
    pushUpdateReadyState();
  }
  desktopDownloadToken = new CancellationToken();
  desktopDownloadPercent = 0;
  desktopDownloadError = null;
  suppressDesktopRestartPrompt = !promptOnReady;
  desktopDownloadDone = autoUpdater
    .downloadUpdate(desktopDownloadToken)
    .then(() => { if (onDownloaded) onDownloaded(); })
    .catch((err) => {
      if (desktopDownloadToken && desktopDownloadToken.cancelled) {
        log.info(`[electron-updater] download of ${version || 'update'} cancelled (superseded)`);
      } else {
        log.error('[electron-updater] download failed:', err);
        desktopDownloadError = (err && err.message) || String(err);
      }
    })
    .finally(() => {
      desktopDownloadInFlight = false;
      desktopDownloadVersion = null;
      desktopDownloadToken = null;
      pushDesktopUpdateState();
    });
  pushDesktopUpdateState();
  prepareEngineForDesktop(version);
}

// The version popover's desktop row (desktop-update-* IPC): what it can offer, and its progress, pushed on
// every change. The popover only STARTS what the updater already does — the same download, the same
// "Update Ready", the same restart — so an update taken from there behaves exactly like one offered.
let desktopDownloadPercent = null;
let desktopDownloadError = null;
function desktopUpdateBusy() {
  return restartApplier.busy || offerInProgress || packageUpdateInFlight || activationInFlight || !!(uvManager && uvManager.isInstalling());
}
function desktopUpdateInfo() {
  const known = desktopStatus.state === 'available' ? desktopStatus.version : null;
  const version = desktopDownloadedVersion || desktopDownloadVersion || pendingDesktopVersion || known;
  return {
    supported: app.isPackaged && !process.windowsStore,
    version: version && isNewer(app.getVersion(), version) ? version : null,
    state: desktopDownloadedVersion ? 'ready' : desktopDownloadInFlight ? 'downloading' : 'idle',
    percent: desktopDownloadInFlight ? desktopDownloadPercent : null,
    error: desktopDownloadError,
    busy: desktopUpdateBusy(),
  };
}
function pushDesktopUpdateState({ progressOnly = false } = {}) {
  if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('desktop-update-state', desktopUpdateInfo());
  if (!progressOnly) pushUpdateReadyState(); // progress does not change what is ready
}

/**
 * The engine a just-updated desktop installs: the newest release it accepts (compat contract, both
 * directions) when newer than the installed one; `agreed` (saved with the update) when PyPI cannot answer.
 */
async function engineForUpdatedDesktop(installed, agreed) {
  let picked = null;
  try { picked = await uvManager.resolveCompatibleEngineVersion(); } catch (err) {
    log.warn(`[update] no compatible engine for desktop ${app.getVersion()}: ${String(err.message).split('\n')[0]}`);
    return null; // PyPI answered and nothing fits: the pair repair below decides
  }
  const target = (picked && picked.version) || agreed;
  return target && (!installed || isNewer(installed, target)) ? target : null;
}

/**
 * "Later" to the recovery's engine question at launch: it is not repeated this session, so nothing else would
 * download it. Prepare it now, with the engine up, and offer it as "Update Ready" once it is (a short offline
 * swap). Not while a newer desktop is pending: its own engine is prepared with its download.
 */
async function prepareDeferredEngineUpdate() {
  if (!uvManager || !uvManager.deferredPackageVersion()) return;
  if (await engineChangeAllowedAfterRecheck('preparing the postponed engine update') !== 'allow') return;
  return uvManager.prepareEngine()
    .then((rec) => { if (rec) { log.info(`[update] the postponed engine update ${rec.version} is prepared`); announceUpdateReady(); } })
    .catch((err) => log.info(`[update] the postponed engine update was not prepared (the upgrade downloads it): ${String((err && err.message) || err).split('\n')[0]}`));
}

/**
 * While the desktop update downloads, the engine saved to ride along with it (pending-engine.json) is
 * downloaded, staged and checked too — for the NEW desktop — so after the restart that desktop installs
 * it offline in seconds instead of downloading it with the app down. Nothing is asked or changed: a
 * failed, cancelled (the quit into the update) or unfinished prepare only means the new desktop
 * downloads the engine, as before.
 */
function prepareEngineForDesktop(desktopVersion) {
  const saved = pendingEngineStore.read();
  if (!uvManager || !desktopVersion || !saved || saved.desktopVersion !== desktopVersion || !saved.engineVersion) return;
  uvManager.prepareEngine({ version: saved.engineVersion, desktopVersion })
    .then((rec) => { if (rec) log.info(`[update] engine ${rec.version} is prepared for desktop ${desktopVersion}`); })
    .catch((err) => log.info(`[update] the engine for desktop ${desktopVersion} was not prepared (it downloads after the restart): ${String((err && err.message) || err).split('\n')[0]}`));
}

/**
 * First-time setup and repair of a broken install put the NEWEST engine on the machine, and the app is useless
 * without one — so instead of holding the engine back (engineChangePolicy: 'desktop-first') the desktop is
 * updated first: downloaded, then restarted into, and the NEW desktop installs the engine. Nothing is lost at
 * those moments (no engine is running, so no prompt either). Returns true when the app is quitting into the
 * update (the caller stops); false when the update did not download — the caller installs the engine anyway
 * (a missing engine is worse than a version gap).
 */
async function updateDesktopBeforeEngineInstall(reason) {
  const version = desktopStatus.version;
  updateTest.event('desktop-first-install', { reason, from: app.getVersion(), to: version });
  log.info(`[update] ${reason}: desktop ${app.getVersion()} → ${version} first, the engine is installed after the restart`);
  sendStatus('Updating Flowpad');
  // We restart ourselves: a download that finishes meanwhile must not show "Update Ready".
  downloadDesktopUpdateInBackground({ promptOnReady: false, version });
  suppressDesktopRestartPrompt = true;
  await desktopDownloadDone;
  if (isQuitting) return true;
  if (!desktopDownloadedVersion) {
    suppressDesktopRestartPrompt = false;
    log.warn(`[update] ${reason}: the desktop update did not download — installing the engine with this desktop`);
    return false;
  }
  await restartApplier.apply(); // false only when a restart is already under way — either way we are leaving
  return true;
}

// ----------------------------------------------------------------------------
// EULA gate. The backend and the app UI do not start until the user clicks "I Agree" in
// eula.html (the desktop update check in startApp() runs before it). The user is asked
// when there is no acceptance, or when the Terms of Use, the EULA or the Privacy Policy changed and is newer than the
// accepted one; the versions come from langware.ai/legal/index.json, read once here
// (eula-gate.js has the rules).
// ----------------------------------------------------------------------------
// The index read starts in startApp() next to the desktop update check, so it overlaps the splash load.
let legalIndexRead = null;
const dropHistory = () => {
  try { mainWindow.webContents.navigationHistory.clear(); } catch (err) { log.info(`[eula] could not clear history: ${err.message}`); }
};
async function ensureEulaAccepted() {
  const userData = app.getPath('userData');
  eulaGateOpen = true;
  try {
    return await createEulaGate({
      fetchIndex: () => legalIndexRead || fetchLegalIndex(fetch),
      readFile: (p) => fs.readFileSync(p, 'utf8'),
      writeFile: (p, t) => fs.writeFileSync(p, t, 'utf8'),
      statePath: path.join(userData, 'eula-accepted.json'),
      knownPath: path.join(userData, 'legal-versions.json'),
      log,
      showWindow: async (current) => {
        // The update-cycle harness scripts the answer (eula=accept); unscripted in test mode answers "decline".
        const scripted = updateTest.answerFor('eula', { terms: current.terms.version, eula: current.eula.version, privacy: current.privacy.version });
        if (scripted !== null) return scripted === 0;
        // Back must not reach the splash under the EULA page: drop the history after each of the two loads.
        return showEulaWindow({
          ipcMain,
          win: mainWindow,
          loadEula: (query) => {
            eulaGatePage = { query };
            return mainWindow.loadFile(path.join(__dirname, 'eula.html'), { query }).then(dropHistory).catch((err) => {
              log.error(`[eula] the EULA page did not load: ${err.message}`);
              dialog.showErrorBox('Flowpad', 'The license agreement could not be shown. Please reinstall Flowpad.');
              throw err; // the gate answers "declined": the app quits, it never waits on a page that is not there
            });
          },
          loadSplash: () => mainWindow.loadFile(path.join(__dirname, 'loading.html')).then(dropHistory),
        }, current);
      },
    })();
  } finally {
    eulaGateOpen = false;
  }
}

// ----------------------------------------------------------------------------
// Desktop wrapper version tracking.
//
// We persist the Electron app version that last ran so the next launch can
// tell whether the user just upgraded to a new desktop build. On an upgrade we
// bring the bundled flowpad (Python) package up to latest so backend and
// wrapper move in lockstep. (getPath('userData') requires app to be ready.)
// ----------------------------------------------------------------------------
function getDesktopVersionStatePath() {
  return path.join(app.getPath('userData'), 'desktop-version.json');
}
function locationPromptStatePath() {
  return path.join(app.getPath('userData'), 'app-location-prompt.json');
}
function readLastDesktopVersion() {
  try {
    const data = JSON.parse(fs.readFileSync(getDesktopVersionStatePath(), 'utf8'));
    return (data && data.version) || null;
  } catch {
    return null;
  }
}
function writeDesktopVersion(version) {
  try {
    fs.writeFileSync(getDesktopVersionStatePath(), JSON.stringify({ version }), 'utf8');
  } catch (err) {
    log.warn(`[update] failed to persist desktop version: ${err.message}`);
  }
}

// Configuration
// Fixed for a packaged app; in dev it can point at a repo-run backend (e.g. the
// `oss` instance on 9008). One const feeds the start URL, the `get-backend-url`
// IPC and the open-externally guard, so they can never disagree.
const BACKEND_PORT =
  isDev && process.env.FLOWPAD_BACKEND_PORT ? Number(process.env.FLOWPAD_BACKEND_PORT) : 9007;
const BACKEND_URL = `http://localhost:${BACKEND_PORT}`;
const BACKEND_ORIGIN = new URL(BACKEND_URL).origin;
/** True only for the backend's exact origin (scheme, host AND port) — a prefix
 *  test on the URL string would also accept ports 90070-90079. */
function isBackendUrl(url) {
  try {
    return new URL(url).origin === BACKEND_ORIGIN;
  } catch {
    return false;
  }
}
const FLOWPAD_CLOUD_URL = process.env.FLOWPAD_CLOUD_URL || 'https://app.flowpad.ai';
const HEALTH_CHECK_INTERVAL = 500; // ms
const MAX_HEALTH_CHECKS = 240; // 120 seconds — cold-start window. Sized to ride
                               // past the first-launch AV-scan + bytecode-compile
                               // cost on Windows so a slow-but-healthy backend
                               // isn't misread as "failed to start". Observed cold
                               // boots reach health in ~35-40s, so 120s keeps a ~3x
                               // margin. Do NOT raise to mask a slow boot — fix the
                               // slow path instead. A boot that is provably still
                               // in progress gets more time on EVIDENCE, not on a
                               // bigger number: see LOG_STALL_CHECKS below.
const POST_UPGRADE_HEALTH_CHECKS = 240; // 120 seconds — the just-upgraded path is the
                                        // slower one (all venv files freshly written →
                                        // heaviest AV scan), so this is the riskiest
                                        // window to tighten; kept == the normal window.
// Past the base window the gate (backend-wait.js) keeps polling only while the
// boot reports progress: a line from `flow start` on its pipe, or growth of the
// SERVER log (BACKEND_LOGS/server, the backend's own stdout+stderr). Both
// processes write one `[boot] … phase=…` line per step forward and nothing
// while standing still (flow_sdk/boot_progress.py), so a weak machine still
// importing keeps the signal alive and a hung or dead boot goes silent.
// LOG_STALL_CHECKS is how long the signal may stay silent before the wait ends
// anyway — with progress asserted by the boot itself, 30s of silence means no
// module loaded and no phase changed for 30s. MAX_EXTENDED_HEALTH_CHECKS bounds
// the whole wait even if the signal never goes quiet (the monitor restarting an
// unhealthy backend opens a fresh log per attempt); it runs from the gate's
// start, i.e. from the `flow start` spawn, so it fires up to the launcher's
// duration before the monitor's own 600s boot ceiling. The monitor log is
// deliberately NOT the signal: it grows on every failed health check, i.e.
// fastest when the backend is broken.
const LOG_STALL_CHECKS = 60;             // 30 seconds of silence
const MAX_EXTENDED_HEALTH_CHECKS = 1200; // 10 minutes, restart loops included

// What the loading screen says for each boot phase the two processes report.
// Unlisted phases keep the previous label.
const BOOT_PHASE_LABELS = {
  // `flow start` (the launcher)
  import: 'Preparing Flowpad',
  migration: 'Updating your data',
  spawn: 'Starting server',
  wait_health: 'Starting server',
  // the server
  entities: 'Loading server',
  app: 'Loading server',
  uvicorn: 'Starting server',
  db: 'Opening the database',
  startup_hooks: 'Running startup tasks',
  done: 'Almost ready',
};
const BOOT_PHASE_RE = /\[boot\] .*?\bphase=(\S+)/;

function bootPhaseLabel(line) {
  const m = BOOT_PHASE_RE.exec(String(line || ''));
  return m ? BOOT_PHASE_LABELS[m[1]] || null : null;
}

/** The last `bytes` of `file` as text (the whole file when smaller). Throws on I/O errors. */
function readFileTail(file, bytes) {
  const size = fs.statSync(file).size;
  const fd = fs.openSync(file, 'r');
  try {
    const start = Math.max(0, size - bytes);
    const buf = Buffer.alloc(size - start);
    fs.readSync(fd, buf, 0, buf.length, start);
    return buf.toString('utf8');
  } finally {
    fs.closeSync(fd);
  }
}

/** The last `[boot]` line in the newest server log, read from its tail. */
function lastBootLine(serverLogDir) {
  try {
    const newest = getNewestLogFile(serverLogDir);
    if (!newest) return null;
    const TAIL = 4096;
    const size = fs.statSync(newest.path).size;
    const fd = fs.openSync(newest.path, 'r');
    try {
      const start = Math.max(0, size - TAIL);
      const buf = Buffer.alloc(size - start);
      fs.readSync(fd, buf, 0, buf.length, start);
      const lines = buf.toString('utf8').split('\n').filter((l) => l.includes('[boot]'));
      return lines.length ? lines[lines.length - 1] : null;
    } finally {
      fs.closeSync(fd);
    }
  } catch {
    return null;
  }
}

let mainWindow = null;
let uvManager = null;
let isQuitting = false;
// The in-flight quit sequence (shutdown.js), if any. A launch that arrives
// while it runs is absorbed by it instead of being dropped by the
// single-instance lock.
let shutdown = null;
// The backend stop started by the startup-timeout path, which leaves the window
// up instead of quitting. A reopen from that panel must not abandon it — see
// shutdown.js.
let pendingBackendStop = null;
// True once the startup-timeout recovery panel is showing. In this state the
// window is intentionally kept open (so the user can copy the recovery commands)
// but the backend is stopped — so a "reopen" must relaunch from scratch rather
// than refocus the dead window. See the second-instance handler.
let startupFailed = false;
// True once the backend answered its health check — from then on a quit is
// "quit FlowPad", before it "stop the startup" (quit-gate.js).
let backendReady = false;

// The engine answered: a later repair has a working engine to put back (uv-manager.js).
function noteEngineHealthy() {
  if (uvManager && typeof uvManager.markEngineHealthy === 'function') uvManager.markEngineHealthy();
}


// ── FLOWPAD-2231: fatal-failure handling, recovery update, startup journal ─────────────────────
// The journal (startup-watchdog.js) records which phase this launch reached so the next launch can
// tell a crash from a clean end; the guard keeps two `flow start`s from ever running at once; the
// launch-time desktop update check runs bounded and independent of the backend, and its answer is
// what the failure panel offers (update-recovery.js). All state files live in userData / the instance dir.
let journal = null;
const startGuard = createStartGuard({ log });
// Armed in startApp — scheduled: a recent 'current' answer is reused instead of the network
// (update-schedule.planLaunchCheck), so a restart does not reset the check interval. The recovery
// paths call forcedLaunchDesktopCheck(): their "Update FlowPad" offer is the way out of a broken
// install and never depends on the schedule.
let launchDesktopCheck = Promise.resolve(null);
let launchDesktopCheckRan = false;
function boundedDesktopCheck() {
  launchDesktopCheckRan = true;
  return updateRecovery.boundedCheck(() => getDesktopUpdateVersion(), { log, ms: updateTest.checkBoundMs() });
}
/**
 * The scheduled launch check: the real one when due or useful, the seeded persisted answer otherwise.
 * The seed can be up to one interval old. That is safe for the ENGINE gate (engineChangeAllowed):
 * the gate only orders updates (desktop first when one is pending) — the hard guarantee that no
 * engine lands that this desktop cannot run is the compat contract, enforced on every install by
 * uv-manager's resolveCompatibleEngineVersion / _assertCandidateCompatible.
 */
function startLaunchDesktopCheck() {
  const plan = updateTest.isEnabled()
    ? { run: true, reason: 'update-test' } // the update-cycle harness drives the cadence itself
    : updateSchedule.planLaunchCheck({ state: scheduleStore.read(), intervalMs: currentIntervalMs(), now: Date.now() });
  if (plan.run) return boundedDesktopCheck();
  // Not due for the shared cadence: the start goes on from the persisted answer at once (an offline or
  // slow feed must not hold the launch), and the desktop feed is still looked at, every launch — in the
  // background. A newer desktop it finds goes down the same road as the periodic look's.
  log.info(`[update] launch check not due (${plan.reason})${plan.seed ? '; reusing the last answer' : ''} — the desktop feed is checked in the background`);
  if (plan.seed) setDesktopStatus(plan.seed);
  const look = getDesktopUpdateVersion({ desktopOnly: true });
  look
    .then((version) => offerDesktopFoundAtLaunch(version))
    .catch((err) => log.warn(`[update] background desktop check failed: ${err.message}`));
  // What the engine offer waits for after the start (postBootUpdates) — never the start itself. Bounded like
  // the launch check: `{ version }` once the feed answered, null when it failed or gave up.
  launchDesktopLook = updateRecovery.boundedCheck(() => look.then((version) => ({ version })), { ms: updateTest.checkBoundMs() });
  return Promise.resolve(null);
}
// The launch's background look at the desktop feed, when the launch check went to the background (not due).
let launchDesktopLook = null;
// A start of this session failed (the error panel was shown): its Retry must not skip the pre-start engine prompt.
let startFailedThisSession = false;
// The pre-start engine question was moved to postBootUpdates (which then asks it with the PyPI comparison).
let engineOfferDeferredToBoot = false;
/**
 * May the pre-start engine question wait until FlowPad is up (postBootUpdates)? Only when the last start got
 * there: an engine that does not boot never reaches postBootUpdates, and a fix on PyPI is its way out — so
 * after a start that failed (this session's, or the previous run's) the question is asked pre-start, as before.
 */
function engineOfferCanWaitForBoot() {
  if (startFailedThisSession) return false;
  const previous = journal ? journal.previous() : null;
  return !previous || (Array.isArray(previous.history) && previous.history.some((h) => h && h.phase === 'backend-healthy'));
}
// A newer desktop the launch's background look found before the app was up: offered once it is (the
// post-boot hook), never in the middle of the start — the pre-start flow knows nothing of this look.
let desktopFoundAtLaunch = null;
async function offerDesktopFoundAtLaunch(version) {
  if (!version) return undefined;
  if (!backendReady) {
    desktopFoundAtLaunch = version;
    log.info(`[update] desktop ${version} found while FlowPad starts — offered once it is up`);
    return undefined;
  }
  desktopFoundAtLaunch = null;
  return runScheduledUpdateCheck({ launchDesktop: version });
}
/** The recovery panels' check: runs for real if the scheduled one was skipped. */
function forcedLaunchDesktopCheck() {
  if (!launchDesktopCheckRan) launchDesktopCheck = boundedDesktopCheck();
  return launchDesktopCheck;
}
function markPhase(phase, extra) { if (journal) journal.mark(phase, extra); }
function recoveryStatePath() { return path.join(app.getPath('userData'), updateRecovery.RECOVERY_FILE); }
function readRecoveryState() { return updateRecovery.readRecoveryState((p) => fs.readFileSync(p, 'utf8'), recoveryStatePath()); }
function writeRecoveryState(state) {
  try { updateRecovery.writeRecoveryState((p, t) => fs.writeFileSync(p, t, 'utf8'), recoveryStatePath(), state); }
  catch (err) { log.warn(`[update-recovery] could not persist the recovery state: ${err.message}`); }
}
function readFailureRecord() { return fatalFailure.readFailureRecord((p) => fs.readFileSync(p, 'utf8'), INSTANCE_DIR); }
function clearFailureRecord(why) {
  if (fatalFailure.clearFailureRecord((p) => fs.unlinkSync(p), INSTANCE_DIR)) log.info(`[fatal-failure] record cleared: ${why}`);
}
/** What the monitor's fingerprint is compared with: the engine venv's interpreter and the installed engine version. */
function currentRuntimeFingerprint() {
  if (!uvManager) return null;
  const venv = uvManager._toolVenvDir();
  const python = process.platform === 'win32' ? path.join(venv, 'Scripts', 'python.exe') : path.join(venv, 'bin', 'python');
  return { python, engine_version: uvManager.getInstalledVersionSync() || null };
}
/** The key a recovery-update attempt is remembered under: the monitor's fingerprint hash, else kind + runtime. */
function failureFingerprintKey(record) {
  const fp = (record && record.fingerprint) || currentRuntimeFingerprint() || {};
  return fp.hash || `${(record && record.kind) || 'policy-blocked'}|${fp.python || ''}|${fp.engine_version || ''}`;
}

function quitPhase() {
  if (uvManager && uvManager.isInstalling()) return 'installing';
  return backendReady ? 'running' : 'starting';
}

// Every quit asks first — see quit-gate.js and the before-quit handler.
const quitGate = createQuitGate({
  confirm: async (phase) => {
    const parent = mainWindow && !mainWindow.isDestroyed() ? mainWindow : undefined;
    const hasInstallMarker = !!(uvManager && uvManager.hasInstallMarker());
    const { response } = await dialog.showMessageBox(parent, quitDialogOptions(phase, { hasInstallMarker }));
    return response === QUIT_RESPONSE;
  },
  log,
});
// Automation that drives the packaged app (it quits it at the end of a run) has nobody to answer the dialog.
if (process.env.FLOWPAD_SKIP_QUIT_CONFIRM === '1') quitGate.allow('FLOWPAD_SKIP_QUIT_CONFIRM=1');

// Deep link that arrived before the window was ready to navigate.
let pendingDeepLink = null;
// True until the EULA gate has passed (it is closed in ensureEulaAccepted): a deep link must not replace the splash
// or the EULA screen, it waits in pendingDeepLink for startApp. A crash reload also stays on the gate's page.
let eulaGateOpen = true;
let eulaGatePage = null; // { query } of the EULA page last shown

function isStartupOnlyDeepLink(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'flowpad:' && ['__probe', '__launch'].includes((parsed.hostname || '').toLowerCase());
  } catch {
    return false;
  }
}

/**
 * Convert a flowpad:// URL to the equivalent http://localhost:9007 URL and
 * navigate the main window to it.
 *
 * flowpad://task/<id>  →  http://localhost:9007/task/<id>
 */
function handleDeepLink(url) {
  log.info(`[deep-link] received: ${redactUrl(url)}`);

  // Ignore install/probe URLs.
  // These are only used by the browser to detect whether FlowPad
  // is installed and must never replace a real task/message deep link.

  if (isStartupOnlyDeepLink(url)) {
    log.info('[deep-link] ignoring startup-only url');
    return;
  }

  try {
    const parsed = new URL(url);
    // host = "task", pathname = "/<id>"  (or just "" for the root)
    const typePart = parsed.hostname || '';
    const idPart = parsed.pathname && parsed.pathname !== '/' ? parsed.pathname : '';
    const tail = `${parsed.search}${parsed.hash}`;
    const localUrl = typePart ? `${BACKEND_URL}/${typePart}${idPart}${tail}` : `${BACKEND_URL}${tail}`;

    if (mainWindow && !mainWindow.isDestroyed() && !eulaGateOpen) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
      mainWindow.loadURL(localUrl);
    } else {
      // Window not ready yet, or the EULA gate is open — apply after startup completes.
      pendingDeepLink = localUrl;
    }
  } catch (err) {
    log.warn(`[deep-link] failed to parse URL "${redactUrl(url)}": ${err}`);
  }
}

// macOS: flowpad:// links arrive here whether the app is running or cold-starting.
app.on('open-url', (event, url) => {
  event.preventDefault();
  handleDeepLink(url);
});

// Windows / Linux: a second launch passes the URL as a CLI argument.
app.on('second-instance', (_event, argv) => {
  // A launch that lands while we are stopping the backend must not be dropped:
  // this process still holds the single-instance lock, so the new one exits
  // immediately. Hand it to the quit sequence, which relaunches once its stop
  // has released the lifecycle lock.
  if (shutdown && shutdown.requestRelaunch()) return;
  // If we're stuck on the startup-timeout panel, a second launch means the user
  // ran the recovery command and is "reopening" to pick up the fix. The backend
  // is already stopped, so relaunch from scratch (fresh startApp + upgrade path)
  // instead of just refocusing the dead window.
  if (startupFailed) {
    log.info('[second-instance] reopen while in startup-failed state — relaunching');
    relaunchAfterStop({
      pendingStop: pendingBackendStop,
      log,
      relaunch: relaunchWithoutInstalling,
      exit: code => app.exit(code),
    });
    return;
  }
  const deepLinkUrl = argv.find(arg => arg.startsWith('flowpad://'));
  if (deepLinkUrl) handleDeepLink(deepLinkUrl);
  // Bring the existing window to the front.
  if (mainWindow) {
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.focus();
  }
});

// Windows / Linux COLD START: when the OS launches the app via a flowpad://
// URL for the first time, the URL is in process.argv. There's no event for
// this — we have to read it ourselves before app.whenReady fires startApp.
// (On macOS this path is dead — the URL arrives via 'open-url' instead.)
//
// handleDeepLink will see mainWindow === null and stash the URL into
// pendingDeepLink, which startApp consumes after backend warmup.
if (!isMac) {
  const argvDeepLink = process.argv.find(arg => arg.startsWith('flowpad://'));
  if (argvDeepLink) {
    log.info(`[deep-link] picked up from process.argv: ${redactUrl(argvDeepLink)}`);
    handleDeepLink(argvDeepLink);
  }
}

// --- Application menu (view-mode gated) ---------------------------------
//
// The menu is shown only in Advanced/Dev view modes. The renderer owns the
// view-mode state and pushes the current "should the menu be visible" boolean
// over the `set-menu-visible` channel (see preload.js / view-mode-context.tsx).
//
// macOS caveat: the menu lives in the system bar, and `setMenuBarVisibility`
// is a no-op there. `setApplicationMenu(null)` would strip Cmd+Q, Copy/Paste,
// window shortcuts, etc. So on macOS we always install a MINIMAL BASELINE menu
// (App / Edit / Window) even when "hidden", and swap in the fuller menu (adds
// File + View) when advanced. On Windows/Linux the in-window bar is genuinely
// hidden when not advanced.
let menuVisible = false;

function buildMenuTemplate(advanced) {
  const template = [];
  if (isMac) template.push({ role: 'appMenu' });
  if (advanced) template.push({ role: 'fileMenu' });
  template.push({ role: 'editMenu' });
  if (advanced) template.push({ role: 'viewMenu' });
  template.push({ role: 'windowMenu' });
  return template;
}

function applyMenu() {
  // Non-mac + hidden: strip the bar entirely. Otherwise install the
  // advanced-or-baseline template (advanced === menuVisible); on macOS the
  // baseline stays so Cmd+Q / Copy-Paste / window shortcuts survive.
  const menu = !menuVisible && !isMac ? null : Menu.buildFromTemplate(buildMenuTemplate(menuVisible));
  Menu.setApplicationMenu(menu);
  // No-op on macOS (menu lives in the system bar); meaningful on Win/Linux.
  if (mainWindow) mainWindow.setMenuBarVisibility(menuVisible);
}

// Electron ships Chromium's renderer without Chromium's chrome, so there is no
// default right-click menu: the spellchecker underlines misspellings but its
// suggestions have nowhere to appear. This installs the standard one.
//
// Pinned to ^3 deliberately — v4+ is ESM-only and this file is CommonJS.
//
// shouldShowMenu is the important option. Electron fires this event even when
// the renderer calls preventDefault() on the DOM contextmenu, so without a gate
// the native menu would open on top of the app's own Radix context menus
// (BrowseableGrid, TabStrip, FavoriteStar, SimpleFileManager, terminal strip).
// Limiting it to text contexts leaves those menus alone and still covers the
// case this exists for.
require('electron-context-menu')({
  shouldShowMenu: (_event, params) => params.isEditable || !!params.selectionText || !!params.misspelledWord,
  showSearchWithGoogle: false, // sends the selection to an external search
});

ipcMain.on('focus-window', () => {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
  // macOS keeps another app in front of a focused window; the person asked for this one.
  if (process.platform === 'darwin') app.focus({ steal: true });
});

ipcMain.on('set-menu-visible', (_event, visible) => {
  const next = !!visible;
  if (next === menuVisible) return;
  menuVisible = next;
  applyMenu();
});

// --- Zoom shortcuts (menu-independent) ----------------------------------
//
// Cmd/Ctrl + `=`/`+` zoom in, `-` zoom out, `0` reset — in EVERY view mode and
// on every platform. The View menu's zoom roles can't own these: that menu is
// absent outside Advanced (stripped on Win/Linux, baseline-only on macOS), and
// a menu accelerator only exists while its item does. Handling the keys here
// covers every app window (main + `/win/` focus windows). preventDefault stops
// the Advanced View menu's own accelerator from firing a second step.
const ZOOM_STEP = 0.5; // Chromium's own zoom step

function zoomDeltaFor(input) {
  if (input.type !== 'keyDown' || input.alt) return null;
  if (!(isMac ? input.meta : input.control)) return null;
  if (input.key === '=' || input.key === '+') return ZOOM_STEP;
  if (input.key === '-' || input.key === '_') return -ZOOM_STEP;
  if (input.key === '0') return 0;
  return null;
}

app.on('web-contents-created', (_e, contents) => {
  if (contents.getType() !== 'window') return;
  contents.on('before-input-event', (event, input) => {
    const delta = zoomDeltaFor(input);
    if (delta === null) return;
    event.preventDefault();
    contents.setZoomLevel(delta === 0 ? 0 : contents.getZoomLevel() + delta);
  });
});

// THE navigation-state string for the `[nav]` trace. Module scope so `startApp`
// can log it too, not just createWindow()'s closure — one formatter, so the
// fields can never drift between call sites.
function navStateFor(win) {
  try {
    const h = win.webContents.navigationHistory;
    return `idx=${h.getActiveIndex()}/${h.length() - 1} canBack=${h.canGoBack()} canFwd=${h.canGoForward()} url=${redactUrl(win.webContents.getURL())}`;
  } catch (err) {
    return `<navState unavailable: ${err.message}>`;
  }
}

// ---- Hung renderer: detect, then restart the window clean (renderer-watchdog.js) ----
// A busy renderer main thread (a render loop froze the app on 2026-10-23) stops the page's heartbeat.
// Recovery kills that renderer and opens Home with `?safeStart=1`: the UI then neither restores the
// last tab nor runs launch redirects, and the window's history is cleared — the page that hung must
// not come back by itself.
const SAFE_START_URL = `${BACKEND_URL}/?safeStart=1`;
let recoveringFromHang = false;
const restartBrake = createRestartBrake();
/** The page's last reported document.visibilityState (preload.js), and since when. */
const pageVisibility = { state: null, since: null };
/** What the hang report needs from before the failure: the last heartbeat gaps and Chromium's own signal. */
const HEARTBEAT_GAPS_KEPT = 60;
const heartbeatWatch = { last: null, gaps: [], unresponsiveAt: null };
/** Silence longer than any hang lasts before it is caught: the computer slept, or the window was hidden. */
const AWAY_GAP_MS = 30 * 1000;
/** Beats this close together (one a second is sent) mean the page runs normally again. */
const STEADY_GAP_MS = 2 * 1000;
/** How long after coming back a slow page is put down to the return: Windows may still be reading its memory back from disk. */
const RETURN_MS = 2 * 60 * 1000;
/** When the page last came back from being away; null once it has run normally since. */
let returnedAt = null;
/** Closes the open "not responding yet" question; set only while it is open. */
let closeSlowReturnQuestion = null;
function noteHeartbeat() {
  const t = Date.now();
  if (heartbeatWatch.last !== null) {
    const gap = t - heartbeatWatch.last;
    heartbeatWatch.gaps.push(gap);
    if (heartbeatWatch.gaps.length > HEARTBEAT_GAPS_KEPT) heartbeatWatch.gaps.shift();
    if (gap > AWAY_GAP_MS) returnedAt = t;
    else if (gap < STEADY_GAP_MS) returnedAt = null;
  }
  heartbeatWatch.last = t;
  if (closeSlowReturnQuestion) closeSlowReturnQuestion();
}
/** A page slow to come back after sleep may still recover by itself: ask before closing it. True = restart it. */
async function askToRestartSlowReturn() {
  const closer = new AbortController();
  closeSlowReturnQuestion = () => closer.abort(); // the page answered: the question is moot
  const { response } = await dialog.showMessageBox(mainWindow, {
    type: 'warning',
    message: 'Flowpad is not responding yet.',
    detail: 'The computer may be short on memory after waking up. You can wait, or restart the window. Your sessions keep running either way.',
    buttons: ['Wait', 'Restart window'],
    defaultId: 0, cancelId: 0, signal: closer.signal,
  }).catch(() => ({ response: 0 }));
  closeSlowReturnQuestion = null;
  return response === 1;
}
const rendererWatchdog = createRendererWatchdog({
  // Focus decides: a page behind another window may not run at all, so its last visibilityState can still say
  // `visible`. Unknown (no report yet) counts as visible.
  inUse: () => !!mainWindow && !mainWindow.isDestroyed() && mainWindow.isFocused() && pageVisibility.state !== 'hidden',
  probe: (ms) => {
    if (!mainWindow || mainWindow.isDestroyed()) return Promise.resolve(true);
    app.getAppMetrics(); // CPU counts from the previous call: without this one, a hang report says 0% for everything
    return bounded(() => mainWindow.webContents.executeJavaScript('1', true).then(() => true, () => false), ms, false);
  },
  onHang: onRendererHung,
  // A stall that ended before the kill: without this line its length is never written anywhere.
  onRecovered: ({ afterMs }) => log.warn(`[hang] page answered again ${Math.round(afterMs / 1000)}s after a failed probe`),
});

async function onRendererHung({ silentMs, source, probes }) {
  const url = mainWindow && !mainWindow.isDestroyed() ? mainWindow.webContents.getURL() : '';
  // silentMs restarts when the computer wakes, so the sleep shows only in the time since the last beat.
  const sinceBeat = heartbeatWatch.last === null ? silentMs : Date.now() - heartbeatWatch.last;
  const slowReturn = sinceBeat > AWAY_GAP_MS || (returnedAt !== null && Date.now() - returnedAt < RETURN_MS);
  log.error(`[hang] renderer hung (${source}, silent ${Math.round(silentMs / 1000)}s) url=${redactUrl(url)} — ${slowReturn ? 'slow after sleep or hiding: asking first' : 'restarting the window clean'}`);
  // Before the kill: the stack lives in the hung renderer.
  const record = () => recordRendererFailure('hang', { source, silentMs, probes });
  if (slowReturn) {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    const restart = await askToRestartSlowReturn();
    log.info(`[hang] slow return: ${restart ? 'the person restarted the window' : 'waiting for the page'}`);
    if (!restart) { rendererWatchdog.arm(); return; } // not a hang yet; a page still stuck asks again
    await record();
    cleanRestartWindow({ hung: true, url });
    return;
  }
  await record();
  if (restartBrake.allow()) { cleanRestartWindow({ hung: true, url }); return; }
  // It keeps freezing: restarting by ourselves again would only loop. Say so and let the person choose.
  const freeGB = (() => { try { return (process.getSystemMemoryInfo().free / 1048576).toFixed(1); } catch { return '?'; } })();
  log.error(`[hang] ${restartBrake.count()} restarts in the last 10 minutes — not restarting by itself; free memory ${freeGB} GB`);
  if (!mainWindow || mainWindow.isDestroyed()) return;
  const { response } = await dialog.showMessageBox(mainWindow, {
    type: 'warning',
    message: 'Flowpad keeps freezing.',
    detail: `It was restarted ${restartBrake.count()} times in the last 10 minutes. This computer has ${freeGB} GB of memory free: `
      + 'close other apps you are not using, then restart Flowpad\'s window.',
    buttons: ['Restart window', 'Send diagnostics', 'Wait'],
    defaultId: 0, cancelId: 2,
  }).catch(() => ({ response: 2 }));
  if (response === 1) void shareDiagnostics(`window kept freezing (${restartBrake.count()} restarts in 10 min, ${freeGB} GB free)`, 'window kept freezing');
  if (response === 2) { rendererWatchdog.arm(); return; } // keep watching; a later hang asks again
  restartBrake.release();
  cleanRestartWindow({ hung: true, url });
}

// ---- Health line every 5 minutes: the trend before a freeze, not only the moment of it ----
const HEALTH_LOG_MS = 5 * 60 * 1000;
let healthLogTimer = null;
/** The machine's processes at the last health sample: what a hang report shows when it cannot list them itself. */
let lastProcesses = null;
function sampleProcesses() {
  listTopProcesses().then(
    (list) => { lastProcesses = { at: new Date().toISOString(), ...list }; },
    (err) => log.warn(`[health] process list failed: ${err.message}`),
  );
}
/** What the page last said about itself, for a freeze report written when it no longer answers. */
const flowpadSeen = { version: null, bundle: null, page: null };
/** The gated backend's JSON answer for `path`, or null. */
async function backendJson(path) {
  const res = await fetch(`${BACKEND_URL}${path}`, { headers: cookieGate.gateHeaders() });
  return res.ok ? (await res.json()).data : null;
}
/** Swap as this system counts it: macOS is read apart (Electron has none there); Windows gives commit, not the page file. */
async function swapText(m, mb) {
  if (process.platform === 'darwin') {
    const s = await bounded(() => readMacSwap(), 1000, null);
    return s && !s.error ? `swapFreeMB=${s.freeMB} swapTotalMB=${s.totalMB}` : 'swapFreeMB=? swapTotalMB=?';
  }
  const name = process.platform === 'win32' ? 'commit' : 'swap';
  return `${name}FreeMB=${mb(m.swapFree)} ${name}TotalMB=${mb(m.swapTotal)}`;
}
function startHealthLog() {
  if (healthLogTimer) return;
  sampleProcesses();
  healthLogTimer = setInterval(async () => {
    sampleProcesses();
    try {
      const m = process.getSystemMemoryInfo(); // KB
      const mb = (kb) => Math.round(kb / 1024);
      let page = '';
      let cpu = '';
      if (mainWindow && !mainWindow.isDestroyed()) {
        // Sampled here too: a CPU figure is "since the last call", so the one a freeze report takes is real.
        const pid = mainWindow.webContents.getOSProcessId();
        const metric = app.getAppMetrics().find((p) => p.pid === pid);
        if (metric && metric.cpu) cpu = ` windowCpu=${Math.round(metric.cpu.percentCPUUsage)}%`;
        // `__flowpadPageHealth` (ui/src/lib/page-health.ts): loaded terminals and their buffers; absent on an older page.
        const js = 'JSON.stringify({heapMB: performance.memory ? Math.round(performance.memory.usedJSHeapSize / 1048576) : null, domNodes: document.getElementsByTagName("*").length, ...(window.__flowpadPageHealth ? window.__flowpadPageHealth() : {}), bundle: (document.querySelector("script[type=module][src]") || {}).src || null})';
        const r = await bounded(() => mainWindow.webContents.executeJavaScript(js, true), 1000, null);
        if (typeof r === 'string') {
          const { bundle, ...seen } = JSON.parse(r);
          if (bundle) flowpadSeen.bundle = path.basename(bundle);
          flowpadSeen.page = { at: new Date().toISOString(), ...seen };
          page = ` page=${JSON.stringify(seen)}`;
        } else page = ' page=no-answer';
      }
      if (!flowpadSeen.version) {
        const v = await bounded(() => backendJson('/health/version'), 1000, null);
        if (v && v.version) flowpadSeen.version = v.version;
      }
      log.info(`[health] freeMB=${mb(m.free)} totalMB=${mb(m.total)} ${await swapText(m, mb)} visibility=${pageVisibility.state} restarts10m=${restartBrake.count()}${cpu}${page}`);
    } catch (err) {
      log.warn(`[health] sample failed: ${err.message}`);
    }
  }, HEALTH_LOG_MS);
  if (healthLogTimer.unref) healthLogTimer.unref();
}

const RENDERER_FAILURES_DIR = path.join(MAIN_DESKTOP_LOG_DIR, 'renderer-failures');
/** One JSON report per hang / crash, for later analysis (hang-report.js). Never throws. */
async function recordRendererFailure(kind, detail) {
  try {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    const report = await collectFailureReport({
      kind, detail, webContents: mainWindow.webContents, app, redactUrl,
      watch: {
        visibility: {
          page: pageVisibility.state, since: pageVisibility.since,
          windowVisible: mainWindow.isVisible(), windowMinimized: mainWindow.isMinimized(), windowFocused: mainWindow.isFocused(),
        },
        heartbeatGaps: heartbeatWatch.gaps.slice(),
        unresponsiveAt: heartbeatWatch.unresponsiveAt,
      },
      topProcesses: () => listTopProcesses(),
      lastProcesses,
      backendHealth: async () => {
        const t0 = Date.now();
        const res = await fetch(`${BACKEND_URL}/health/status`, { headers: cookieGate.gateHeaders() });
        return { status: res.status, ms: Date.now() - t0 };
      },
      flowpad: { ...flowpadSeen },
      more: {
        rendererMemory: () => readProcessMemory(mainWindow.webContents.getOSProcessId()),
        ...(process.platform === 'darwin' ? { swap: () => readMacSwap() } : {}),
        // Which terminals were printing, and how much, in the minute before (flow_sdk/server/routes/health.py).
        terminalOutput: () => backendJson('/health/pty-output'),
      },
    });
    const file = writeFailureReport(RENDERER_FAILURES_DIR, report);
    log.error(`[hang] ${kind} report ${file || '(could not be written)'}${kind === 'hang' ? ` — ${describeHang(report)}` : ''}`);
  } catch (err) {
    log.warn(`[hang] ${kind} report failed: ${err.message}`);
  }
}
ipcMain.on('renderer-heartbeat', () => { noteHeartbeat(); rendererWatchdog.beat(); });
// The page was blocked for over a second (ui/src/lib/page-health.ts): the lead-up a heartbeat gap does not show.
ipcMain.on('renderer-long-task', (e, ms, url) => {
  if (!mainWindow || mainWindow.isDestroyed() || e.sender !== mainWindow.webContents) return;
  log.warn(`[page] blocked ${Math.round(Number(ms))}ms url=${redactUrl(String(url))}`);
});
ipcMain.on('renderer-visibility', (e, state) => {
  if (!mainWindow || mainWindow.isDestroyed() || e.sender !== mainWindow.webContents) return;
  if (state !== pageVisibility.state) { pageVisibility.state = state; pageVisibility.since = new Date().toISOString(); }
});

/** Load the clean start; `hung` also kills the stuck renderer first and tells the user which page was dropped. */
function cleanRestartWindow({ hung, url: hungUrl }) {
  if (isQuitting || !mainWindow || mainWindow.isDestroyed()) return;
  rendererWatchdog.disarm();
  recoveringFromHang = true;
  const wc = mainWindow.webContents;
  // While the EULA gate is open the clean start is the gate's own page, never the backend: a crash must not
  // let the user past the gate, and the gate waits for an answer from that page.
  const loadClean = () => {
    if (!eulaGateOpen) return wc.loadURL(SAFE_START_URL);
    return eulaGatePage
      ? wc.loadFile(path.join(__dirname, 'eula.html'), { query: eulaGatePage.query })
      : wc.loadFile(path.join(__dirname, 'loading.html'));
  };
  wc.once('did-finish-load', () => {
    recoveringFromHang = false;
    try { wc.navigationHistory.clear(); } catch (err) { log.info(`[hang] could not clear history: ${err.message}`); }
    log.info(`[hang] clean restart done (${hung ? 'renderer hung' : 'renderer crashed'}) ${navStateFor(mainWindow)}`);
    rendererWatchdog.arm();
    if (hung) {
      dialog.showMessageBox(mainWindow, {
        type: 'warning',
        message: 'Flowpad stopped responding and was restarted.',
        detail: `The page that stopped responding was not reopened:\n${redactUrl(hungUrl || '(unknown)')}`,
        buttons: ['OK'],
      }).catch(() => {});
    }
  });
  if (!hung) { loadClean(); return; }
  // A hung renderer cannot run an unload, and a load issued while it is still alive is dropped: kill it,
  // and load once Electron reports it gone (a fresh renderer process serves the load).
  const loadWhenGone = () => {
    log.info('[hang] renderer gone — loading the clean start');
    // Out of the gone callback: a load issued inside it races the dead process's teardown.
    setTimeout(() => loadClean().then(
      () => log.info('[hang] clean start loaded'),
      (err) => log.error(`[hang] clean start load failed: ${err.message}`),
    ), 100);
  };
  wc.once('render-process-gone', loadWhenGone);
  try {
    wc.forcefullyCrashRenderer();
  } catch (err) {
    wc.removeListener('render-process-gone', loadWhenGone);
    log.warn(`[hang] crash renderer failed: ${err.message} — loading the clean start in place`);
    loadClean();
  }
}

function createWindow() {
  // Screen recording (the top bar's Record button): without this the renderer's
  // `getDisplayMedia` is refused. Installed on the default session every window shares.
  screenCapture.installScreenCapture(session.defaultSession, desktopCapturer, log);

  mainWindow = new BrowserWindow({
    width: 1400,
    height: 900,
    minWidth: 800,
    minHeight: 600,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      nodeIntegration: false,
      contextIsolation: true,
    },
    show: false, // Don't show until ready
    titleBarStyle: 'default',
    backgroundColor: '#1e1e1e',
  });

  // Mouse back/forward (X1/X2) buttons. Electron does not map these to history
  // navigation, so we wire them up — and the OS surfaces them differently per
  // platform, so we listen per platform (one source each, no double-navigation).
  //
  // This is the ONLY navigator for those buttons. The renderer deliberately
  // binds nothing (see the NOTE in `ui/src/main.tsx`): on hardware that sends a
  // real X1 the button reaches the web layer too, so a second handler there
  // makes one press step history twice.
  const nav = () => mainWindow.webContents.navigationHistory;

  // [nav] tracing: every back/forward source and every resulting history
  // transition is logged so a double-navigation (e.g. "back jumps two") shows
  // up as either two trigger lines for one gesture, or one trigger followed by
  // two did-navigate lines. Pairs with the frontend toplog `navigation` tag
  // (window.history pushState/popstate from NavigationActions) — together they
  // tell us whether the main process or the renderer is double-stepping.
  const navState = () => navStateFor(mainWindow);
  const goBack = (source) => {
    const can = nav().canGoBack();
    log.info(`[nav] goBack source=${source} willNavigate=${can} ${navState()}`);
    if (can) nav().goBack();
  };
  const goForward = (source) => {
    const can = nav().canGoForward();
    log.info(`[nav] goForward source=${source} willNavigate=${can} ${navState()}`);
    if (can) nav().goForward();
  };

  // Log the actual history transitions the main process observes, regardless of
  // who triggered them (gesture, renderer history.back, react-router). These are
  // the ground truth for "how many steps did one gesture cause".
  mainWindow.webContents.on('did-navigate', (_e, url) => {
    log.info(`[nav] did-navigate (full load) url=${redactUrl(url)} ${navState()}`);
  });
  mainWindow.webContents.on('did-navigate-in-page', (_e, url, isMainFrame) => {
    if (!isMainFrame) return;
    log.info(`[nav] did-navigate-in-page (SPA/pushState) url=${redactUrl(url)} ${navState()}`);
  });

  if (isMac) {
    // macOS delivers the buttons two different ways, and only ONE of them needs
    // us — proved by real-hardware capture 2026-09-03 (see the `[nav]` trace):
    //
    //  - A real X1/X2 button. Chromium ALREADY navigates on it, on mouseUp, all
    //    by itself. `webContents.on('input-event')` only OBSERVES the event — it
    //    cannot consume it — so handling mouseDown here does not replace that
    //    navigation, it ADDS one. That was the double-back: our step on
    //    mouseDown, Chromium's on mouseUp, ~100ms apart.
    //  - With drivers like Logitech Options / Options+ (or the trackpad), a
    //    `swipe` GESTURE instead — left = back, right = forward — and ONLY a
    //    swipe: no mouse button for Chromium to act on, so this handler is the
    //    only thing that makes those work.
    //
    // Hence: swipe yes, input-event no. Do NOT "restore" the input-event branch
    // without a physical press against a built artifact — CDP-injected mouse
    // events do NOT drive Chromium's native path, so under automation the
    // button looks dead without our handler. That false signal is what sent the
    // 09-02 fix down the wrong path.
    // Observation only — Chromium performs the navigation itself. The log line
    // keeps the button visible in the `[nav]` trace so a future double/missing
    // step can still be attributed.
    mainWindow.webContents.on('input-event', (_e, input) => {
      if (input.type !== 'mouseDown') return;
      if (input.button === 'back' || input.button === 'forward') {
        log.info(`[nav] mouse ${input.button} button — Chromium navigates ${navState()}`);
      }
    });
    mainWindow.on('swipe', (_e, direction) => {
      if (direction === 'left') goBack('mac:swipe');
      else if (direction === 'right') goForward('mac:swipe');
    });
  } else {
    // Windows/Linux: the buttons arrive as an app-command.
    mainWindow.webContents.on('app-command', (_e, command) => {
      if (command === 'browser-backward') goBack('app-command');
      else if (command === 'browser-forward') goForward('app-command');
    });
  }

  // Show loading screen first
  mainWindow.loadFile(path.join(__dirname, 'loading.html'));
  mainWindow.once('ready-to-show', () => {
    mainWindow.show();
  });

  // Open external links in the system browser instead of the Electron window.
  // Carve-out (docs/tab-management.md Part 3 §7): same-origin `/win/` focus
  // windows (navigation.openDockInWindow) are legit in-app destinations —
  // allow them so Electron opens an in-app BrowserWindow. No teardown
  // handlers on those windows: close relies on disconnect-driven PTY detach.
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (isBackendUrl(url)) {
      try {
        if (new URL(url).pathname.includes('/win/')) {
          return { action: 'allow' };
        }
      } catch {
        // Unparseable URL — fall through to the deny path below.
      }
    }
    if (/^https?:\/\//.test(url)) {
      require('electron').shell.openExternal(url);
    }
    return { action: 'deny' };
  });

  // Opt the app's own pages in to JS call stacks in hang reports (see the enable-features switch).
  mainWindow.webContents.session.webRequest.onHeadersReceived({ urls: [`${BACKEND_ORIGIN}/*`] }, (details, callback) => {
    if (details.resourceType !== 'mainFrame') return callback({});
    callback({ responseHeaders: { ...details.responseHeaders, 'Document-Policy': ['include-js-call-stacks-in-crash-reports'] } });
  });

  // Chromium's own hang monitor: the page stopped answering input.
  mainWindow.on('unresponsive', () => {
    log.warn(`[hang] window unresponsive url=${redactUrl(mainWindow.webContents.getURL())}`);
    heartbeatWatch.unresponsiveAt = new Date().toISOString();
    rendererWatchdog.suspect('unresponsive');
  });

  // A crashed or failed renderer is a blank window: say so, with a way to reach us, then reload.
  mainWindow.webContents.on('render-process-gone', (_e, details) => {
    log.error(`[renderer] process gone: ${details && details.reason} (exit ${details && details.exitCode})`);
    const resetWatch = () => { // the next page reports its own visibility and beats afresh
      pageVisibility.state = null; pageVisibility.since = null;
      heartbeatWatch.last = null; heartbeatWatch.gaps = []; heartbeatWatch.unresponsiveAt = null;
    };
    if (isQuitting || recoveringFromHang || (details && details.reason === 'clean-exit')) { resetWatch(); return; }
    void recordRendererFailure('crash', { reason: details && details.reason, exitCode: details && details.exitCode }).finally(resetWatch);
    showFailureDialog({
      dialog,
      parent: mainWindow && !mainWindow.isDestroyed() ? mainWindow : undefined,
      title: 'Flowpad window crashed',
      message: 'The Flowpad window stopped unexpectedly.',
      detail: `Reason: ${(details && details.reason) || 'unknown'}. Flowpad will reload the window.`,
      share: (text) => shareDiagnostics(text, 'window crashed'),
      log,
      // Not reload(): the page that crashed would come straight back. A clean start opens Home.
    }).then(() => cleanRestartWindow({ hung: false }));
  });
  mainWindow.webContents.on('did-fail-load', (_e, code, desc, url, isMainFrame) => {
    if (!isMainFrame || code === -3 /* aborted by a newer navigation */ || !isBackendUrl(url)) return;
    log.error(`[renderer] failed to load ${redactUrl(url)}: ${desc} (${code})`);
    showFailureDialog({
      dialog,
      parent: mainWindow && !mainWindow.isDestroyed() ? mainWindow : undefined,
      title: 'Flowpad could not load',
      message: 'Flowpad could not load its window.',
      detail: `${desc} (${code})`,
      share: (text) => shareDiagnostics(text, 'could not load its window'),
      log,
    });
  });

  mainWindow.webContents.on('will-navigate', (event, url) => {
    log.info(`[nav] will-navigate url=${redactUrl(url)}`);
    // Allow navigation to the backend (same-origin), block everything else.
    // Same-origin /win/ URLs are covered by this allow — they are in-app
    // destinations, consistent with the window-open carve-out above.
    if (!isBackendUrl(url)) {
      event.preventDefault();
      if (/^https?:\/\//.test(url)) {
        require('electron').shell.openExternal(url);
      }
    }
  });

  // Clear the taskbar/dock "attention" flash once the user focuses the window.
  // On Linux/Windows a new-message notification calls flashFrame(true) (there is
  // no dock to bounce); this turns it off the moment the window is focused. No-op
  // on macOS where dock bounce self-clears on focus.
  mainWindow.on('focus', () => {
    log.info('[window] entered'); // with 'left': whether the person was here when something happened
    // A page stuck since it was hidden cannot say it is visible again.
    if (pageVisibility.state === 'hidden') pageVisibility.state = null;
    try {
      mainWindow.flashFrame(false);
    } catch (err) {
      log.warn(`[notify] flashFrame(false) on focus failed: ${err.message}`);
    }
  });
  mainWindow.on('blur', () => log.info('[window] left'));

  // The X does not close the window by itself: it asks to quit, and before-quit
  // asks the user (quit-gate.js). Closing first and asking after would leave
  // nothing to cancel back to.
  mainWindow.on('close', (event) => {
    if (isQuitting || startupFailed || quitGate.isConfirmed()) return;
    event.preventDefault();
    app.quit();
  });

  // Windows is logging off or shutting down: nobody is there to answer.
  mainWindow.on('session-end', () => quitGate.allow('the Windows session is ending'));

  // Handle window closed
  mainWindow.on('closed', () => {
    mainWindow = null;
  });

  return mainWindow;
}

// The startup gate over the whole chain: `flow start` (CLI import → migrations
// → monitor spawn), then the server's own boot. One clock and one base window
// for both, and two sources of evidence that the boot is still moving — a line
// from `flow start` on its pipe (`launch`, the handle uvManager.start() returned)
// or growth of the server log — either of which extends the wait past the base
// window. A non-zero `flow start` exit ends the wait at once: the launcher
// failed, and its output is the diagnosis. Resolves
// `{ ready, reason, extended, elapsedSec, checks }` — see backend-wait.js;
// `reason` is 'healthy' | 'timeout' | 'stalled' | 'hard-cap' | 'launcher-failed'.
async function waitForBackend({
  maxChecks = MAX_HEALTH_CHECKS,
  launch = uvManager ? uvManager.lastLaunch() : null,
} = {}) {
  const baseSec = Math.round((maxChecks * HEALTH_CHECK_INTERVAL) / 1000);
  const serverLogDir = path.join(BACKEND_LOGS, 'server');
  log.info(
    `Waiting for backend at ${BACKEND_URL} (${baseSec}s, longer while flow start or ${serverLogDir} reports progress)...`,
  );

  const serverLogActivity = createLogActivityProbe({
    newestLogFile: () => getNewestLogFile(serverLogDir),
    fileSize: (file) => fs.statSync(file).size,
  });
  const launchActivity = createChangeProbe(() => (launch ? launch.lines : 0));
  // A fatal error the server log already names ends the wait at once: no point in 120 s of
  // polling when the backend died on an import that Windows application control refused
  // (runtime-repair.js). Reads the log tail only when the file changed.
  const policyBlock = createPolicyBlockProbe({
    newestLogFile: () => getNewestLogFile(serverLogDir),
    fileSize: (file) => fs.statSync(file).size,
    fileMtimeMs: (file) => fs.statSync(file).mtimeMs,
    readTail: (file) => readFileTail(file, 64 * 1024),
  });
  let policyBlockMatch = null;
  // The monitor's own verdict (fatal-failure.js): it classifies every death of the backend it spawned and
  // writes <instance>/server-failure.json when restarting cannot help. Read on every poll, so the wait ends
  // on it 0.5 s after the monitor decided — not 120 s later on a timeout.
  const failureProbe = fatalFailure.createFailureRecordProbe({ readRecord: readFailureRecord, startedAt: Date.now() });
  let failureRecord = null;

  let statusLabel = 'Waiting for server';
  const showPhase = (line) => {
    const label = bootPhaseLabel(line);
    if (label && label !== statusLabel) {
      statusLabel = label;
      sendStatus(label);
    }
  };

  const result = await runBackendGate({
    probeHealth: async () => {
      try {
        // Re-read each probe: a gated engine writes its token on the first request it serves.
        const response = await fetch(`${BACKEND_URL}/health/status`, { headers: cookieGate.gateHeaders() });
        return response.ok;
      } catch {
        return false; // Backend not ready yet
      }
    },
    logActivity: () => {
      // Both probes run on every poll so both cursors advance — no short-circuit.
      const fromLauncher = launchActivity();
      const fromServerLog = serverLogActivity();
      if (fromLauncher && launch) showPhase(launch.lastLine);
      if (fromServerLog) showPhase(lastBootLine(serverLogDir));
      return fromLauncher || fromServerLog;
    },
    aborted: () => {
      if (isQuitting) return 'quitting'; // the backend is being stopped — nothing left to wait for
      if (launch && launch.exit && launch.exit.code !== 0) return 'launcher-failed';
      failureRecord = failureProbe();
      if (failureRecord) return 'fatal-failure';
      policyBlockMatch = policyBlock();
      return policyBlockMatch ? 'policy-blocked' : null;
    },
    maxChecks,
    stallChecks: LOG_STALL_CHECKS,
    hardCapChecks: MAX_EXTENDED_HEALTH_CHECKS,
    intervalMs: HEALTH_CHECK_INTERVAL,
    onExtended: (elapsedSec) => sendStatus(`${statusLabel} — still starting (${elapsedSec}s, progress is being reported)`),
    log,
  });

  if (result.reason === 'policy-blocked') result.policyBlock = policyBlockMatch;
  if (result.reason === 'launcher-failed' && launch) {
    // The block can hit the LAUNCHER's imports (`flow start` → flow_sdk.cli → pydantic → _pydantic_core,
    // seen under Smart App Control on 2026-10-10) before any server log exists: its stderr is the evidence
    // then. Same panel, same rules.
    const inLauncher = detectPolicyBlockInLog(`${launch.stderr || ''}\n${launch.stdout || ''}`, { launcher: true });
    if (inLauncher) {
      result.reason = 'policy-blocked';
      result.policyBlock = { ...inLauncher, path: 'flow start output (the launcher)' };
      policyBlockMatch = result.policyBlock;
    }
  }
  if (result.reason === 'fatal-failure') {
    result.failureRecord = failureRecord;
    result.policyBlock = policyBlock(); // Electron's own reading of the log, to check the two agree
  }
  if (result.ready) {
    // The one place the gate cookie goes in: the backend has written its token by now, and every
    // window shares the default session, so every load after this carries it. A failure still
    // loads the UI (the backend answers 403).
    await cookieGate.injectCookie(session.defaultSession, BACKEND_URL).catch((err) => {
      log.warn(`[cookie-gate] could not set the cookie: ${err && err.message}`);
    });
    log.info(`Backend is ready! (${result.elapsedSec}s, ${result.checks} checks${result.extended ? ', extended on reported progress' : ''})`);
  } else if (result.reason === 'policy-blocked') {
    log.error(`Backend blocked by Windows application control after ${result.elapsedSec}s: ${policyBlockMatch.line} (${policyBlockMatch.path})`);
  } else if (result.reason === 'fatal-failure') {
    log.error(`Backend stopped by its monitor after ${result.elapsedSec}s: ${failureRecord.kind} — ${failureRecord.reason} (${failureRecord.excerpt || 'no excerpt'})`);
  } else if (result.reason === 'quitting') {
    log.info(`[startup] stopped waiting for the backend: the app is quitting (${result.elapsedSec}s)`);
  } else {
    log.error(`Backend failed to start: ${result.reason} after ${result.elapsedSec}s (${result.checks} checks)`);
  }
  return result;
}

function sendStatus(message) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('startup-status', message);
  }
}

// Progress ticker for a `uv tool install` shown on the loading screen: uv's own
// per-step lines ("Downloading flowpad (34.6MiB)", "Resolved 132 packages…")
// under a fixed label, so a long install on a slow link is visibly alive
// instead of a frozen spinner. The install itself has no wall-clock cap.
function installProgress(label) {
  sendStatus(label);
  return (line) => sendStatus(`${label} — ${line}`);
}

// Render the in-app startup error panel (loading.html) instead of the bland
// native OS error box. Gives the user the two exact, copy-pasteable recovery
// commands — upgrade first, then `flow diagnose` — each with a copy button.
// `retryable` adds a Retry button that re-runs the install/start in-app (see
// installAndStartBackend). Falls back to the native dialog only if the loading
// window is already gone; returns whether the panel was rendered.
async function showStartupErrorPanel(detail, { retryable = false, policyBlocked = false, repairable = false, extras = null } = {}) {
  startFailedThisSession = true; // the panel's Retry asks the engine question pre-start again (see the pre-start flow)
  const payload = {
    detail,
    retryable,
    policyBlocked, // hides the "upgrade / diagnose" steps: neither helps when policy blocks the launchers
    repairable,    // shows "Repair FlowPad" (runtime-repair.js): Windows blocked the engine's Python, once per version
    upgradeCommand: upgradeCommand(),
    diagnoseCommand: DIAGNOSE_COMMAND,
    logPath: MAIN_DESKTOP_LOG_DIR,
    // Recovery extras (FLOWPAD-2231): retryLabel / retryWarning, updateVersion (an "Update FlowPad" button),
    // exportable ("Export logs"), fatalKind.
    ...(extras || {}),
  };
  startupFailed = true;
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('startup-error', payload);
    mainWindow.show();
    mainWindow.focus();
    return true;
  }
  // No window to render into — degrade to the native dialog.
  // Awaited: the caller quits the app when this returns false, and quitting before the user answers would
  // close the one dialog that explains the failure (and the "Send Report" button on it).
  await showFailureDialog({
    dialog,
    title: 'Flowpad couldn’t start',
    message: 'Flowpad couldn’t start.',
    detail:
      `${detail}\n\n` +
      `1) Upgrade Flowpad, then relaunch:\n   ${upgradeCommand()}\n\n` +
      `2) If that doesn’t work, run:\n   ${DIAGNOSE_COMMAND}`,
    share: (text) => shareDiagnostics(text, 'did not start'),
    log,
  });
  return false;
}

function waitForRetryRequest() {
  return new Promise((resolve) => ipcMain.once('retry-startup', () => resolve()));
}

/** 'retry', 'repair' or 'update', whichever panel button the user presses first; the other listeners are dropped. */
function waitForPanelAction() {
  return new Promise((resolve) => {
    const channels = { 'retry-startup': 'retry', 'repair-runtime': 'repair', 'update-desktop-recovery': 'update' };
    const handlers = {};
    const settle = (action) => {
      for (const [ch, h] of Object.entries(handlers)) ipcMain.removeListener(ch, h);
      resolve(action);
    };
    for (const [ch, action] of Object.entries(channels)) {
      handlers[ch] = () => settle(action);
      ipcMain.once(ch, handlers[ch]);
    }
  });
}

// A deterministic backend failure (FLOWPAD-2231). Two sources, one panel:
//   - `record`: the monitor's verdict (<instance>/server-failure.json, fatal-failure.js) — it stopped restarting
//     the backend and says why (policy-blocked, interpreter-blocked, native-missing, unsupported-arch, crash-loop);
//   - `match`: Electron's own reading of the server log (runtime-repair.js detectPolicyBlockInLog), the fallback
//     when there is no record (an older engine), and the traceback shown for policy kinds.
// The panel names the cause with the traceback and the Code Integrity events, and offers, as applicable:
//   Repair FlowPad (Windows, repairable kinds, once per app+engine version — runtime-repair.js),
//   Update FlowPad to X (the desktop updater, checked without the backend, ONCE per version and failure —
//   update-recovery.js; never claimed to fix a blocked runtime), Retry anyway (with the warning that an
//   unchanged runtime will fail the same way), Export logs / Send Report.
// Resolves true when the backend is healthy again; false when the app is quitting (or quitting into an update).
// `retry`, for a block that hit the engine INSTALL (nothing to start yet): what "Retry anyway" runs instead of
// starting the engine — it re-runs the install and resolves `{ ok, installBlock? }` like installAndStartBackend.
// Such a block never launched a backend, so nothing is stopped: a bare `flow stop` would kill whatever holds the port.
// `autoRepair`: the block hit the FIRST install, so there is no engine to lose: the repair (the signed PSF runtime)
// runs at once, without the panel and the click; the panel appears only if the repair itself fails. It is tried once.
async function handleFatalFailure({ match: firstMatch, record: firstRecord, retry = null, autoRepair = false }) {
  let match = firstMatch;
  let record = firstRecord;
  let extraDetail = '';
  let autoRepairPending = !!autoRepair;
  const stopBackend = () => {
    if (retry && !(uvManager && uvManager.hasLaunchedBackend())) return;
    if (uvManager) pendingBackendStop = uvManager.stop().catch((e) => log.warn(`[fatal-failure] backend stop failed: ${e.message}`));
  };
  stopBackend(); // the monitor has stopped already on a record; on Electron's own match it would keep restarting
  for (;;) {
    const kind = record ? record.kind : 'policy-blocked';
    const policy = fatalFailure.isPolicyKind(kind);
    // Every time the panel is (re)shown — after a failed repair or a failed retry too — the journal's phase is
    // terminal again: the user is looking at the panel, so a quit or a kill from here is not a crash.
    markPhase('fatal-failure', { kind, source: record ? 'monitor' : 'electron', retried: !!extraDetail });
    const versions = {
      appVersion: app.getVersion(),
      engineVersion: (uvManager && uvManager.getInstalledVersionSync()) || 'unknown',
    };
    const state = readRuntimeState((p) => fs.readFileSync(p, 'utf8'), FLOW_HOME);
    // Repair = a signed interpreter. It helps when the blocked module ships with the interpreter; a block on
    // a third-party wheel's module (_pydantic_core, seen under Smart App Control two days after the
    // pydantic-core release) is not changed by it, so it is not offered (describeRuntimeBlock says why).
    const blockedModule = record ? record.module : (match && match.module);
    const moduleRepairable = !blockedModule || isInterpreterModule(blockedModule);
    const repairable = process.platform === 'win32' && !!uvManager && fatalFailure.isRepairableKind(kind) && moduleRepairable && canAttemptRepair(state, versions);
    // The desktop update as a way out: bounded, no backend needed; forced — a launch check the
    // schedule skipped is run now, the failure panel never trusts a stale answer. Offered once per
    // target version and failure fingerprint, never as a downgrade.
    const fingerprintKey = failureFingerprintKey(record);
    const latest = await forcedLaunchDesktopCheck();
    const plan = updateRecovery.planRecoveryUpdate({ state: readRecoveryState(), appVersion: app.getVersion(), latestVersion: latest, fingerprint: fingerprintKey, isNewer });
    const updateVersion = plan.action === 'offer' ? plan.version : null;

    let detail;
    if (policy && match) {
      // Windows Code Integrity events 3077/3089 name the exact blocked binary and the policy id —
      // the evidence that tells Smart App Control from an organization's policy.
      const ciEvents = uvManager ? await uvManager.codeIntegrityEvents(30) : '';
      detail = describeRuntimeBlock(match, { repairable, priorFailure: priorAttempt(state, versions) });
      if (record && record.restarts_stopped) {
        const n = Number(record.attempts) || 1;
        detail += `\n\nThe engine's supervisor stopped restarting it after ${n} attempt${n === 1 ? '' : 's'}: the same block repeats. ${fatalFailure.RETRY_WARNING}`;
      }
      detail +=
        (extraDetail ? `\n\n${extraDetail}` : '') +
        `\n\nEvidence — ${match.path}:\n${match.traceback}` +
        `\n\nWindows Code Integrity events (3077/3089, last 30 min):\n${ciEvents || '(none readable — the policy may not log to the Operational channel, or the log is empty)'}`;
    } else {
      detail = fatalFailure.describeFatalFailure(record || { kind, fatal: true, reason: (match && match.line) || 'The FlowPad engine stopped.' }) +
        (extraDetail ? `\n\n${extraDetail}` : '');
    }
    detail += `\n\n${updateRecovery.recoveryNote(kind, updateVersion)}`;
    if (plan.why === 'already-attempted') {
      detail += ` An update to ${latest} was already attempted for this failure (${plan.prior.at}, ${plan.prior.outcome}); it is not offered again.`;
    }
    log.error(`[fatal-failure] ${detail}`);
    let action;
    if (autoRepairPending && repairable) {
      autoRepairPending = false;
      log.info('[runtime-repair] the first install was blocked: repairing automatically (no engine to lose)');
      action = 'repair';
    } else {
      autoRepairPending = false;
      const shown = await showStartupErrorPanel(detail, {
        retryable: true,
        policyBlocked: policy,
        repairable,
        extras: { retryLabel: 'Retry anyway', retryWarning: fatalFailure.RETRY_WARNING, updateVersion, exportable: true, fatalKind: kind },
      });
      if (!shown) {
        app.quit();
        return false;
      }
      action = await waitForPanelAction();
    }
    if (isQuitting) return false;
    startupFailed = false;
    await pendingBackendStop;

    if (action === 'update' && updateVersion) {
      const r = await runRecoveryUpdate({ version: updateVersion, fingerprint: fingerprintKey });
      if (r.ok) return false; // quitting into the installer
      extraDetail = `Update to ${updateVersion} failed: ${String(r.error).split('\n')[0]}. The logs can still be exported.`;
      continue;
    }

    // Repair or Retry: the user's explicit act. The monitor refuses to start a runtime it recorded as fatally
    // failed (launch.py refuse_start_reason) — clearing the record is how that consent reaches it.
    clearFailureRecord(`the user chose ${action}`);

    if (action === 'repair' && repairable) {
      log.info(`[runtime-repair] user asked for the repair (${(match && (match.module || match.line)) || kind})`);
      sendStatus('Repairing the FlowPad runtime');
      try {
        const result = await uvManager.repairRuntime({
          versions,
          onProgress: (m) => sendStatus(`Repairing the FlowPad runtime — ${m}`),
          startBackend: async () => { sendStatus('Starting flowpad'); markPhase('backend-start', { repair: true }); await uvManager.start(); },
          healthCheck: async () => {
            const w = await waitForBackend({ maxChecks: POST_UPGRADE_HEALTH_CHECKS });
            if (backendWaitAborted(w)) throw new Error('the app is quitting');
            if (w.reason === 'policy-blocked') { match = w.policyBlock; record = null; }
            if (w.reason === 'fatal-failure') { record = w.failureRecord; match = fatalFailure.reconcileFatalReason({ record, probeMatch: w.policyBlock }).match; }
            return w.ready;
          },
        });
        log.info(`[runtime-repair] done: ${result.reused ? 'reused' : 'installed'} ${result.python}`);
        return true;
      } catch (err) {
        if (isQuitting) return false;
        log.error(`[runtime-repair] failed at ${err.step || 'repair'}: ${err.message}`);
        stopBackend();
        extraDetail =
          `Repair failed at step "${err.step || 'repair'}": ${String(err.message).split('\n')[0]}` +
          (err.rolledBack ? '\nThe previous engine was restored.' : '') +
          (err.policyBlocked
            ? '\nThe policy also blocked the repair itself. If this computer is managed by an organization, IT approval may be required before FlowPad can run.'
            : '') +
          '\nUse “Send Report” or “Export logs” to send the logs.';
        continue;
      }
    }

    // Retry anyway: start the engine again and wait for it; a repeat failure shows the panel again.
    sendStatus('Retrying');
    markPhase('backend-start', { retry: true });
    try {
      if (retry) {
        // The install is what was blocked: run it again (uv keeps what it fetched); a repeat block shows the panel again.
        const r = await retry();
        if (!r.ok) {
          if (r.installBlock) { match = r.installBlock; record = null; extraDetail = ''; }
          else extraDetail = `The install failed again: ${r.error ? describeStartupFailure(r.error) : 'see the logs'}`;
          continue;
        }
      } else {
        await uvManager.start();
      }
    } catch (err) {
      extraDetail = describeStartupFailure(err);
      continue;
    }
    // A retry that re-ran the install boots an engine that was just unpacked: the same wider window as after any
    // install (PyPI fetch, bytecode warm-up, antivirus scan on Windows).
    const w = await waitForBackend(retry ? { maxChecks: POST_UPGRADE_HEALTH_CHECKS } : undefined);
    if (backendWaitAborted(w)) return false;
    if (w.ready) return true;
    stopBackend();
    if (w.reason === 'fatal-failure') {
      record = w.failureRecord;
      match = fatalFailure.reconcileFatalReason({ record, probeMatch: w.policyBlock }).match;
      extraDetail = '';
    } else if (w.reason === 'policy-blocked') {
      match = w.policyBlock;
      record = null;
      extraDetail = '';
    } else {
      extraDetail = `Flowpad’s backend didn’t respond within ${w.elapsedSec} seconds (${w.reason}).`;
    }
  }
}

/**
 * The recovery update: download `version` through the existing updater (electron-updater verifies it
 * against latest.yml's sha512 and, on Windows, the installer's signature), then stop the backend and
 * quitAndInstall. The attempt is recorded BEFORE anything is downloaded (update-recovery.js), so a crash,
 * an interrupted download or a relaunch into the same failure can never start it a second time.
 */
async function runRecoveryUpdate({ version, fingerprint }) {
  writeRecoveryState(updateRecovery.recordRecoveryAttempt(readRecoveryState(), { targetVersion: version, fingerprint, fromVersion: app.getVersion() }));
  markPhase('recovery-update', { version });
  sendStatus(`Downloading FlowPad ${version}`);
  try {
    if (!app.isPackaged || process.windowsStore) throw new Error('desktop updates are not available for this build');
    downloadDesktopUpdateInBackground({ promptOnReady: false, version });
    await desktopDownloadDone;
    if (desktopDownloadedVersion !== version) throw new Error('the download did not complete (see the updater lines in the log)');
    log.info(`[update-recovery] ${version} downloaded and verified by the updater; installing and relaunching`);
    sendStatus(`Installing FlowPad ${version}`);
    if (!(await restartApplier.apply())) throw new Error('another install is already in progress');
    return { ok: true };
  } catch (err) {
    log.error(`[update-recovery] failed: ${err.message}`);
    writeRecoveryState(updateRecovery.markAttemptOutcome(readRecoveryState(), { targetVersion: version, fingerprint, outcome: 'failed', detail: String(err.message).slice(0, 300) }));
    markPhase('recovery-failed', { version, error: String(err.message).slice(0, 200) });
    return { ok: false, error: err.message };
  }
}

/**
 * Recovery mode (startup-watchdog.js): the previous launches died before showing anything, or the app was
 * started with --recovery. The panel first — Update / Export logs / Share — and the backend only on "Start".
 * Resolves true to continue the normal start, false when quitting (or quitting into an update).
 */
async function showRecoveryEntry(why) {
  let extraDetail = '';
  for (;;) {
    const latest = await forcedLaunchDesktopCheck(); // a skipped launch check is run for real: recovery never trusts a stale answer
    const fingerprintKey = `recovery|${app.getVersion()}`;
    const plan = updateRecovery.planRecoveryUpdate({ state: readRecoveryState(), appVersion: app.getVersion(), latestVersion: latest, fingerprint: fingerprintKey, isNewer });
    const updateVersion = plan.action === 'offer' ? plan.version : null;
    const detail =
      `FlowPad is starting in recovery mode: ${why}.\n\n` +
      'Nothing has been started yet. You can export the logs, update FlowPad if a newer version is available, ' +
      'or start FlowPad normally.' +
      (extraDetail ? `\n\n${extraDetail}` : '') +
      `\n\n${updateRecovery.recoveryNote('recovery', updateVersion)}`;
    log.warn(`[recovery] ${detail}`);
    const shown = await showStartupErrorPanel(detail, {
      retryable: true,
      policyBlocked: true, // no "upgrade the engine" steps: nothing is known about the engine yet
      extras: { retryLabel: 'Start FlowPad', updateVersion, exportable: true, fatalKind: 'recovery' },
    });
    if (!shown) { app.quit(); return false; }
    const action = await waitForPanelAction();
    if (isQuitting) return false;
    startupFailed = false;
    if (action === 'update' && updateVersion) {
      const r = await runRecoveryUpdate({ version: updateVersion, fingerprint: fingerprintKey });
      if (r.ok) return false;
      extraDetail = `Update to ${updateVersion} failed: ${String(r.error).split('\n')[0]}.`;
      continue;
    }
    return true;
  }
}

// Install (first launch) or upgrade the flowpad package and start the backend.
// Resolves { ok: true, backendJustUpgraded } — or { ok: false } after rendering
// the error panel with a Retry button, so startApp() can run it again. A fresh
// UvManager per attempt: nothing from a failed attempt leaks into the retry.
// A step of the install (uv itself, `uv tool install`, the broken-install reinstall): an error from it is tagged,
// so the catch below can tell "the install was blocked" from "the engine's launcher was blocked" (start()'s own
// policyBlockedError, whose text also says Device Guard, keeps its own path and its own evidence).
async function installStep(fn) {
  try {
    return await fn();
  } catch (err) {
    if (err && typeof err === 'object') err.fromInstall = true;
    throw err;
  }
}

/**
 * The installed engine needs a newer desktop than this one, and the update feed did not offer one: ask before
 * moving the engine backward. Resolves true to switch, false to keep the installed engine (Esc = keep).
 */
async function confirmEngineSwitch(issue, picked) {
  const { response } = await dialog.showMessageBox(mainWindow, {
    type: 'warning',
    title: 'FlowPad needs an update',
    message: `The installed FlowPad engine (${issue.engineVersion}) needs a newer FlowPad Desktop than this one (${app.getVersion()}).`,
    detail:
      `${issue.reasons.join('\n')}\n\n` +
      `Updating the desktop app is the best fix. Or FlowPad can switch to engine ${picked.version}, which works with this ` +
      'desktop. That is a downgrade: the newer engine may have changed files the older one cannot read.',
    buttons: [`Switch to engine ${picked.version}`, 'Keep the current engine'],
    defaultId: 1,
    cancelId: 1,
  });
  return response === 0;
}

// `quiet`: the caller (the repair panel's Retry) shows its own panel for a failure — no second panel from here.
async function installAndStartBackend({ quiet = false } = {}) {
  let backendJustUpgraded = false;
  let firstInstall = false;
  // Install and start backend via uv + flow CLI
  uvManager = new UvManager(log, { stateDir: FLOW_HOME, appVersion: app.getVersion() });
  uvManager.setFailureSharer((text) => shareDiagnostics(text, 'could not finish updating'));
  uvManager.backfillEngineOwnership();

  // Did the user just upgrade to a new desktop build? Then the engine follows it (below). Only a NEWER build is
  // an upgrade: an older installer run by hand changes no engine by itself — the installed-pair check below
  // still repairs a pair the contract forbids, and asks before moving the engine backward.
  const lastDesktopVersion = readLastDesktopVersion();
  const desktopChanged =
    app.isPackaged && lastDesktopVersion && lastDesktopVersion !== app.getVersion();
  const desktopUpgraded = desktopChanged && isNewer(lastDesktopVersion, app.getVersion());
  if (desktopUpgraded) {
    log.info(`[update] desktop upgraded ${lastDesktopVersion} → ${app.getVersion()}`);
  } else if (desktopChanged) {
    log.info(`[update] desktop downgraded ${lastDesktopVersion} → ${app.getVersion()}: the engine is not changed automatically (the installed pair is checked)`);
  }

  try {
    // FAST PATH: check if flow binary exists on disk (no subprocess, just fs.existsSync)
    let flowBin = uvManager.getInstalledFlowBin();

    // A previous run quit (or died) in the middle of an install: the tool venv
    // may be half-replaced. Repair it before anything reads or starts it.
    if (flowBin && uvManager.hadInterruptedInstall()) {
      sendStatus('Repairing Flowpad installation');
      try {
        await uvManager.repairIfInterrupted({ onProgress: installProgress('Repairing Flowpad installation') });
        backendJustUpgraded = true;
        flowBin = uvManager.getInstalledFlowBin() || flowBin;
      } catch (repairErr) {
        // Offline, or uv itself is unavailable: start what is installed (it may be perfectly
        // fine) instead of failing every launch. The marker is kept, so the repair is
        // retried next launch; a truly broken venv still hits the broken-install path below.
        log.warn(`[uv] repair of the interrupted install failed, starting the current install: ${repairErr.message}`);
      }
    }

    if (flowBin) {
      log.info(`Fast path: flow binary found at ${flowBin}`);

      // FLOWPAD-2231: the last run's backend died for a reason restarting cannot change, and the runtime
      // (interpreter + engine version) is the same: do not start it again — startApp shows the panel on
      // the record. (The monitor would refuse too: launch.py refuse_start_reason.) A record for another
      // runtime is stale and is cleared.
      const prior = readFailureRecord();
      if (prior && fatalFailure.isFatalRecord(prior)) {
        if (fatalFailure.recordMatchesRuntime(prior, currentRuntimeFingerprint())) {
          log.error(`[fatal-failure] the last backend stopped deterministically (${prior.kind} at ${prior.at}) and the runtime is unchanged — not starting it again`);
          uvManager.useFlowBin(flowBin); // the panel's "Retry anyway" starts this binary
          return { ok: false, fatalRecord: prior };
        }
        clearFailureRecord('the runtime changed since the recorded failure');
      }

      let activeBin = flowBin;

      // ── The desktop was just updated: install the engine version that was saved for it ──
      // When the update was offered (desktop + engine) the engine version X was saved, and the user agreed
      // by choosing "Restart" on "Update Ready". Install exactly X now, with THIS desktop (its Python pin, its
      // start contract). See update-plan.js. A failure keeps the current engine; the normal check offers it again.
      const savedEngine = pendingEngineStore.read();
      const enginePlan = planAfterDesktopUpdate({
        state: savedEngine,
        appVersion: app.getVersion(),
        installedEngine: uvManager.getInstalledVersionSync(flowBin),
        isNewer,
      });
      if (enginePlan.clear) pendingEngineStore.clear();
      // The desktop leads and the engine follows its dependencies: after ANY desktop update — "Restart now",
      // or installed on quit after "Later" — the newest engine this desktop accepts is installed, without a
      // question (offline when it was prepared with the desktop download). PyPI unreachable: the version
      // saved with this update, if there is one; otherwise the normal engine check below.
      const savedForThis = savedEngine && savedEngine.desktopVersion === app.getVersion() ? savedEngine.engineVersion : null;
      const engineTarget = desktopUpgraded
        ? await engineForUpdatedDesktop(uvManager.getInstalledVersionSync(flowBin), savedForThis)
        : (enginePlan.action === 'install' ? enginePlan.version : null);
      if (engineTarget) {
        log.info(`[update] desktop ${app.getVersion()}: installing engine ${engineTarget}${enginePlan.action === 'install' ? ' (agreed before the restart)' : ' (follows the desktop update)'}`);
        updateTest.event('agreed-engine-install', { version: engineTarget, desktop: app.getVersion(), agreed: enginePlan.action === 'install' });
        sendStatus(`Updating the FlowPad engine to ${engineTarget}`);
        try {
          await uvManager.upgrade({ version: engineTarget, onProgress: installProgress('Updating the FlowPad engine') });
          activeBin = uvManager.getInstalledFlowBin() || flowBin;
          backendJustUpgraded = true;
        } catch (upgradeErr) {
          log.warn(`[uv] installing engine ${engineTarget} after the desktop update failed, starting the current engine: ${upgradeErr.message}`);
        }
      }

      // ── Pre-start updates ───────────────────────────────────────────────
      // Two independent channels: the desktop wrapper (electron-updater / GitHub) and the flowpad engine
      // (PyPI). A newer desktop — alone or together with a newer engine — goes through offerDesktopUpdate:
      // the desktop is downloaded in the background and the engine is updated by the NEW desktop after the
      // restart. The engine is only upgraded here, by the running desktop, when it is the only update.
      // The check was started at launch, bounded and independent of the backend (startApp); its answer is
      // reused here rather than checked a second time.
      const desktopLatest = await launchDesktopCheck;
      // The user may have quit while that check ran: no update dialog over a closing app.
      if (isQuitting) return { ok: false };

      if (desktopLatest) {
        // One decision ladder with the periodic tick (update-schedule.decideDesktopAction); at this
        // point in startup nothing can be deferred, offered, downloading or on screen yet, so no
        // local blockers and never 'resume'/'ignore' — only announce, adopt or redownload.
        const action = updateSchedule.decideDesktopAction({
          state: scheduleStore.read(), version: desktopLatest, isNewer,
          deferredVersion: deferredDesktopVersion, offeredThisSession: offeredDesktopVersion,
        });
        if (action === 'announce') await startOffer(desktopLatest); // through the one-window guard, like the tick's offers
        else if (action !== 'ignore') adoptDesktopUpdateSilently(desktopLatest, action);
      } else if (launchDesktopLook && engineOfferCanWaitForBoot()) {
        // The launch check went to the background (not due): asking about the engine here would ask before the
        // desktop feed answers — and a newer desktop goes first. The engine is offered once FlowPad is up, after
        // that answer (postBootUpdates); the start does not wait for the feed. Not after a failed start: an
        // engine that does not boot never gets there.
        engineOfferDeferredToBoot = true;
        log.info('[update] the engine is offered once FlowPad is up: the desktop feed is still being checked (the desktop goes first)');
      } else if (uvManager.getInstalledVersionSync(flowBin) && engineOfferCanWaitForBoot()) {
        // A working engine: an optional update never holds the start. It is prepared once FlowPad is up and
        // offered as "Update Ready" (postBootUpdates, with the pre-start's comparison: any newer release on PyPI).
        engineOfferDeferredToBoot = true;
        log.info('[update] the engine is checked once FlowPad is up: an optional update does not hold the start');
      } else if (engineChangeAllowed('pre-start engine prompt') === 'allow') {
        // Recovery only: the last start failed (a fix on PyPI is its way out — it never reaches postBootUpdates),
        // or the installed engine cannot even say its version (a broken install). The standalone prompt offers the
        // install before the start. It decides without the cloud or the CLI, so it works offline-from-cloud too. `beforeBackendStart` makes the call return right after the upgrade — the normal start path below
        // boots the upgraded backend, avoiding a double start.
        const upgradedPreStart = await uvManager.checkForUpdatesInBackground(mainWindow, {
          sendStatus,
          waitForBackend,
          backendUrl: BACKEND_URL,
          cloudUrl: FLOWPAD_CLOUD_URL,
          beforeBackendStart: true,
        });
        if (upgradedPreStart) {
          activeBin = uvManager.getInstalledFlowBin() || activeBin;
          backendJustUpgraded = true;
        }
      }

      // ── Installed-pair compatibility (engine-compat.js) ────────────────
      // A desktop downgrade, or an engine moved by hand (`uv tool install flowpad==X`), can leave
      // a pair the contract forbids. The repair installs the newest compatible release, under the
      // same gate every other engine change obeys -- and it has a DIRECTION:
      //   - the ENGINE is the old side (below the desktop's floor): upgrading it is the safe fix, done silently;
      //   - the DESKTOP is the old side (the engine demands a newer desktop): the repair moves the engine
      //     BACKWARD, and a newer engine may already have written state an older one cannot read -- ask first.
      //     (When the desktop feed knows a newer desktop, engineChangeAllowed() holds and the desktop update
      //     offer above is the fix; this question is for a feed that says "current" while the engine disagrees.)
      // When the repair is unavailable or declined (held for a pending desktop update, offline, "Keep"), start
      // what is installed and warn -- a running old pair beats a bricked app, and the next launch retries.
      const pairIssue = uvManager.installedPairIssue(activeBin);
      if (pairIssue) {
        log.warn(`[compat] installed desktop/engine pair is incompatible: ${pairIssue.reasons.join('; ')}`);
        if (engineChangeAllowed('repairing an incompatible engine') === 'allow') {
          try {
            const picked = await uvManager.resolveCompatibleEngineVersion();
            if (picked && picked.version !== pairIssue.engineVersion) {
              const go = pairIssue.desktopTooOld ? await confirmEngineSwitch(pairIssue, picked) : true;
              if (isQuitting) return { ok: false };
              if (go) {
                sendStatus('Installing a compatible FlowPad engine');
                await uvManager.upgrade({ version: picked.version, onProgress: installProgress('Installing a compatible FlowPad engine') });
                activeBin = uvManager.getInstalledFlowBin() || activeBin;
                backendJustUpgraded = true;
              } else {
                log.warn(`[compat] the user kept engine ${pairIssue.engineVersion}, which needs a newer desktop than ${app.getVersion()}`);
              }
            }
          } catch (compatErr) {
            log.warn(`[compat] could not repair the incompatible pair, starting the installed engine: ${compatErr.message}`);
          }
        }
      }

      const version = uvManager.getInstalledVersionSync(activeBin);
      const versionSuffix = version ? ` v${version}` : '';
      sendStatus(`Starting flowpad${versionSuffix}`);
      markPhase('backend-start', { engine: version || null });
      try {
        await uvManager.startWithBin(activeBin);
      } catch (startErr) {
        // A shim exists on disk (so we took the fast path), but its env can't
        // import flow_sdk — a corrupt/half-finished install. Without this the
        // app would crash on the same broken shim every launch and never
        // self-heal (a --force reinstall only runs in the first-time branch).
        // Repair once and retry; if it still fails, fall through to the dialog.
        if (!uvManager.isBrokenInstallError(startErr)) throw startErr;
        log.warn('Detected broken flow install (cannot import flow_sdk); reinstalling…');
        // The repair puts the NEWEST engine on the machine: a pending desktop update goes first, and the repair
        // runs after the relaunch, with the new desktop.
        if (engineChangeAllowed('repairing a broken install', { mustInstall: true }) === 'desktop-first'
            && await updateDesktopBeforeEngineInstall('repairing a broken install')) {
          return { ok: false };
        }
        sendStatus('Repairing Flowpad installation');
        await installStep(() => uvManager.ensureUv({ onProgress: installProgress('Repairing Flowpad installation') }));
        await installStep(() => uvManager.reinstall({ onProgress: installProgress('Repairing Flowpad installation') }));
        backendJustUpgraded = true;
        const repairedVersion = uvManager.getInstalledVersionSync();
        sendStatus(`Starting flowpad${repairedVersion ? ` v${repairedVersion}` : ''}`);
        await uvManager.start();
      }
    } else {
      // FIRST-TIME SETUP: uv tool install flowpad (latest)
      log.info('First-time setup: flow binary not found, installing latest from PyPI');
      sendStatus('Setting up Flowpad (first time)');

      // The install puts the NEWEST engine on the machine: a pending desktop update goes first, and the engine
      // is installed after the relaunch, with the new desktop. (The launch check ran in parallel; it is bounded.)
      await launchDesktopCheck;
      if (engineChangeAllowed('first-time setup', { mustInstall: true }) === 'desktop-first'
          && await updateDesktopBeforeEngineInstall('first-time setup')) {
        return { ok: false };
      }

      firstInstall = true;
      sendStatus('Checking Python installation');
      await installStep(() => uvManager.ensureUv({ onProgress: installProgress('Setting up Flowpad — installing uv') }));

      // A few seconds to learn whether the interpreter even runs (Windows application control): a blocked one goes
      // straight to the repair instead of failing a download-and-unpack of ~160 packages first.
      await installStep(() => uvManager.probeManagedInterpreter());
      await installStep(() => uvManager.installLatest({ onProgress: installProgress('Installing Flowpad') }));
      backendJustUpgraded = true;

      const version = uvManager.getInstalledVersionSync();
      const versionSuffix = version ? ` v${version}` : '';
      sendStatus(`Starting flowpad${versionSuffix}`);
      markPhase('backend-start', { engine: version || null, firstInstall: true });
      await uvManager.start();
    }
  } catch (error) {
    if (isQuitting || (error && error.quitInProgress)) {
      // The user quit mid-startup: the aborted install, or the start refused by
      // UvManager.close(), is why we are here. Do not show the error panel (it
      // would re-show the window we just hid); the app is quitting.
      log.info(`[startup] stopped by the user quitting: ${error && error.message}`);
      return { ok: false };
    }
    log.error(`Failed to start Python backend: ${String(error?.message || error).split('\n')[0]}`);

    // FLOWPAD-2231: Windows application control refused the interpreter DURING the install (uv builds a
    // dependency from source, compiles bytecode): the same block, earlier than any backend. The panel that
    // names it and offers the signed runtime (Repair), not the generic error whose Retry fails the same way.
    // Only an error of the install steps counts: the evidence is uv's output (the text exists on Windows only;
    // Repair itself is gated there).
    const installBlock = error && error.fromInstall ? policyBlockFromInstallError(error) : null;
    if (installBlock) {
      log.error(`[fatal-failure] the engine install was blocked by Windows application control: ${installBlock.line}`);
      // A block on the FIRST install leaves a half-built environment that is not an engine to roll back to
      // (a block during --compile-bytecode happens after the venv is populated and readable).
      if (firstInstall && uvManager && typeof uvManager.markFirstInstallBlocked === 'function') uvManager.markFirstInstallBlocked();
      return { ok: false, installBlock, firstInstall };
    }

    const details = [
      error?.message || String(error),
      `HOME=${process.env.HOME || ''}`,
      `cwd=${os.homedir()}`,
      `flowBin=${uvManager?._flowBin || ''}`,
      `PATH=${(process.env.PATH || '').slice(0, 500)}`
    ];

    // The whole of stderr, once: uv's `error:` line is usually near the TOP, far from the last 500 chars.
    if (error?.stderr) details.push(`stderr=${error.stderr.toString().slice(-8000)}`);
    if (error?.stdout) details.push(`stdout=${error.stdout.toString().slice(-500)}`);

    const detailText = details.join('\n');
    log.error(`[startup error details]\n${detailText}`);

    // In-app panel with Retry (uv keeps what it already fetched in its
    // cache, so a retry after a slow or flaky download is usually seconds).
    // Only if the loading window is already gone is the failure fatal.
    if (quiet) return { ok: false, error };
    if (!(await showStartupErrorPanel(describeStartupFailure(error), { retryable: true, policyBlocked: !!(error && error.policyBlocked) }))) {
      app.quit();
    }
    return { ok: false };
  }
  return { ok: true, backendJustUpgraded };
}

// The wait ended because the app is quitting. `isQuitting` also covers a restart-to-update that stopped the backend
// under the wait (`launcher-failed`): that is not a startup failure, so it must not reach the error panel.
function backendWaitAborted(backendWait) {
  return backendWait.reason === 'quitting' || isQuitting;
}

async function startApp() {
  updateTest.event('boot', { desktop: app.getVersion(), packaged: app.isPackaged });
  // The startup journal first (startup-watchdog.js): from here on every phase is on disk, so a main
  // process that dies before showing anything is recognised by the next launch.
  journal = createStartupJournal({
    readFile: (p) => fs.readFileSync(p, 'utf8'),
    writeFile: (p, t) => fs.writeFileSync(p, t, 'utf8'),
    filePath: path.join(app.getPath('userData'), 'startup-journal.json'),
    appVersion: app.getVersion(),
    pid: process.pid,
    log,
  });
  journal.mark('electron-initialized');
  // A recovery install (update-recovery.js) brought us here? Record it. The failure history is cleared
  // only once the backend is confirmed healthy below — never by the install itself.
  {
    const r = updateRecovery.afterRelaunch({ state: readRecoveryState(), appVersion: app.getVersion() });
    writeRecoveryState(r.state);
    if (r.installed) log.info(`[update-recovery] running ${app.getVersion()} after the recovery update from ${r.installed.fromVersion} (${r.installed.at})`);
  }

  // Kick off the desktop wrapper update check at launch — runs in parallel with backend startup
  // and is a no-op when the app isn't packaged. Scheduled (FLOWPAD-2308): when a recent check
  // answered 'current', the persisted answer is reused and the network is not touched.
  setupElectronAutoUpdater();
  // The check itself, started now, bounded, and independent of the backend: a backend that cannot start
  // must not hide the way out, and the failure panel must not wait on a slow or absent network for it
  // (the recovery paths force the real check if the schedule skipped it here).
  launchDesktopCheck = startLaunchDesktopCheck();
  // The legal index read (EULA gate), started now so it overlaps the window load; a failure is handled at the gate.
  legalIndexRead = fetchLegalIndex(fetch);
  legalIndexRead.catch(() => {});

  createWindow();

  // Install the default (hidden/baseline) menu now that the app is ready and the
  // window exists — so the app never flashes Electron's stock menu before the
  // renderer reports its view mode over `set-menu-visible`.
  applyMenu();

  // Wait for the loading page to finish loading so IPC listeners are ready
  if (mainWindow.webContents.isLoading()) {
    await new Promise((resolve) => mainWindow.webContents.once('did-finish-load', resolve));
  }
  markPhase('renderer-loaded');

  if (!(await ensureEulaAccepted())) {
    log.info('[eula] declined — quitting');
    quitGate.allow('the EULA was declined');
    app.quit();
    return;
  }

  // macOS App Translocation: an app launched from Downloads / the .dmg runs from a read-only temporary copy
  // and cannot update itself. Ask once per version to move to /Applications — BEFORE any install work, so an
  // accepted move (which restarts the app) does not interrupt one. See app-location.js.
  if (process.platform === 'darwin' && !isDev) {
    await offerMoveToApplications({
      platform: process.platform,
      // The move quits the app to relaunch it from /Applications — the user already said yes to that.
      app: {
        getVersion: () => app.getVersion(),
        isPackaged: app.isPackaged,
        isInApplicationsFolder: () => app.isInApplicationsFolder(),
        moveToApplicationsFolder: (opts) => {
          quitGate.allow('moving to Applications');
          let moved = false;
          try {
            moved = app.moveToApplicationsFolder(opts);
            return moved;
          } finally {
            if (!moved) quitGate.revoke('the move to Applications did not happen');
          }
        },
      },
      dialog,
      execPath: process.execPath,
      readState: () => { try { return JSON.parse(fs.readFileSync(locationPromptStatePath(), 'utf8')); } catch { return null; } },
      writeState: (state) => fs.writeFileSync(locationPromptStatePath(), JSON.stringify(state), 'utf8'),
      share: (text) => shareDiagnostics(text, 'could not move itself to Applications'),
      scriptedAnswer: () => updateTest.answerFor('move', { execPath: process.execPath }),
      log,
    }).catch((err) => log.warn(`[location] move offer failed: ${err.message}`));
  }

  let backendJustUpgraded = false;

  // Recovery mode: the previous launches died before reaching a terminal phase, or --recovery was passed.
  // The panel (Update / Export logs / Share / Start) before any backend work.
  if (!isDev && (recoveryRequested(process.argv) || journal.recoveryMode())) {
    const why = recoveryRequested(process.argv)
      ? 'started with --recovery'
      : `the previous ${journal.consecutiveAbnormalRuns()} launches ended before FlowPad was up`;
    log.warn(`[startup] recovery mode: ${why}`);
    if (!(await showRecoveryEntry(why))) return;
  }

  if (isDev) {
    log.info('Development mode: expecting backend to be running externally');
  } else {
    // Install/upgrade + start, retryable from the in-app error panel. A failed
    // `uv tool install` is usually transient (slow link, flaky mirror) and uv
    // keeps everything it already fetched, so the retry typically finishes in
    // seconds — no relaunch, no terminal. One start at a time (startGuard).
    const guardedInstallAndStart = async () => {
      const r = await startGuard.run('startup', installAndStartBackend);
      return r.skipped ? { ok: false, skipped: true } : r.result;
    };
    let result = await guardedInstallAndStart();
    while (!result.ok) {
      if (isQuitting) return;
      if (result.installBlock) {
        // The install itself was blocked: the repair panel; Retry re-runs the install.
        const recovered = await handleFatalFailure({
          match: result.installBlock,
          record: null,
          autoRepair: !!result.firstInstall,
          retry: async () => {
            const g = await startGuard.run('startup', () => installAndStartBackend({ quiet: true }));
            return g.skipped ? { ok: false } : g.result;
          },
        });
        if (!recovered) return;
        backendReady = true;
        noteEngineHealthy();
        break;
      }
      if (result.fatalRecord) {
        // The panel on the monitor's record, without starting the backend (installAndStartBackend).
        const rec = fatalFailure.reconcileFatalReason({ record: result.fatalRecord, probeMatch: null });
        const recovered = await handleFatalFailure({ match: rec.match, record: result.fatalRecord });
        if (!recovered) return;
        backendReady = true;
        noteEngineHealthy();
        break;
      }
      await waitForRetryRequest();
      log.info('[startup] retry requested from the error panel');
      startupFailed = false;
      // Only when a previous attempt actually launched the backend: a first-install failure
      // never did, and `stop()` would run a bare `flow stop` and kill whatever holds the port.
      if (uvManager && uvManager.hasLaunchedBackend()) {
        await uvManager.stop().catch((e) => log.warn(`[startup] pre-retry stop failed: ${e.message}`));
      }
      result = await guardedInstallAndStart();
    }
    backendJustUpgraded = !!result.backendJustUpgraded;
  }

  // Wait for backend to be ready. After an install/upgrade the freshly
  // unpacked Python env takes substantially longer to import on first boot
  // (PyPI fetch + bytecode warm-up + AV scan on Windows), so widen the
  // window when we know we just ran uv install/upgrade.
  // (Skipped when the fatal-record path above already brought the backend up.)
  let backendWait = backendReady ? { ready: true, reason: 'healthy', elapsedSec: 0 } : await (async () => {
    sendStatus('Waiting for server');
    const waitOpts = backendJustUpgraded ? { maxChecks: POST_UPGRADE_HEALTH_CHECKS } : undefined;
    return waitForBackend(waitOpts);
  })();
  if (backendWaitAborted(backendWait)) return;
  // An engine this launch just installed (the one following a desktop update, an agreed or pre-start upgrade, a pair
  // repair) did not come up: put back the engine it replaced and start that, once — never a failure panel over an
  // engine that worked a minute ago.
  if (!backendWait.ready && uvManager && uvManager.hasUnconfirmedActivation()) {
    const restored = await restorePreviousEngineAndStart(backendWait.reason);
    if (restored) backendWait = restored;
    if (backendWaitAborted(backendWait)) return;
  }
  backendReady = backendWait.ready;
  if (backendWait.ready) {
    noteEngineHealthy();
    updateTest.event('engine-ready', { desktop: app.getVersion(), engine: (uvManager && uvManager.getInstalledVersionSync()) || null });
    if (uvManager) void uvManager.compileBytecodeInBackground(); // after a prepared (bytecode-less) upgrade; else a no-op
    void prepareDeferredEngineUpdate().catch((err) => log.info(`[update] the postponed engine update was not prepared: ${err && err.message}`));
  }

  if (!backendWait.ready && (backendWait.reason === 'policy-blocked' || backendWait.reason === 'fatal-failure')) {
    // The cause is known — the monitor's record (fatal-failure), or Windows application control in the
    // server log (policy-blocked) — so no generic timeout text: the panel names it and offers the way out.
    const rec = backendWait.reason === 'fatal-failure'
      ? fatalFailure.reconcileFatalReason({ record: backendWait.failureRecord, probeMatch: backendWait.policyBlock })
      : { match: backendWait.policyBlock, record: null, agree: true, source: 'electron' };
    if (rec.source === 'both' && !rec.agree) {
      log.warn(`[fatal-failure] the monitor (${rec.record.module}) and the log probe (${backendWait.policyBlock.module}) name different modules; showing the monitor's`);
    }
    const repaired = await handleFatalFailure({ match: rec.match, record: rec.record });
    if (!repaired) return;
    backendReady = true;
    noteEngineHealthy();
  } else if (!backendWait.ready) {
    // Try to gather diagnostics for the error dialog
    const timeoutSec = backendWait.elapsedSec;
    let detail = `Backend server failed to respond within ${timeoutSec} seconds (${backendWait.reason}).`;
    const launch = uvManager ? uvManager.lastLaunch() : null;
    if (backendWait.reason === 'launcher-failed' && launch) {
      detail += `\n\nflow start exited with code ${launch.exit.code}:\n${launch.tail()}`;
    }
    try {
      const newest = getNewestLogFile(path.join(BACKEND_LOGS, 'monitor'));
      if (newest) {
        const logContent = fs.readFileSync(newest.path, 'utf8');
        const lastLines = logContent.split('\n').slice(-15).join('\n');
        detail += `\n\nMonitor log (${newest.path}):\n${lastLines}`;
      } else {
        detail += '\n\nNo monitor log found.';
      }
    } catch {
      detail += '\n\nNo monitor log found.';
    }
    log.error(detail);
    // Stop the hung/failed backend so it can't hold the tool-venv files open —
    // otherwise the manual `uv tool install flowpad@latest --force` we tell the
    // user to run could fail with "file in use" (notably on Windows), and the
    // port would stay occupied for the next launch. This restores the cleanup
    // the old app.quit()-on-timeout used to trigger via the before-quit handler;
    // we just keep the window open (instead of quitting) so the user can read
    // and copy the recovery commands. Fire-and-forget: the panel shows now.
    if (uvManager) {
      pendingBackendStop = uvManager
        .stop()
        .catch((e) => log.warn(`[startup-timeout] backend stop failed: ${e.message}`));
    }
    // Surface the in-app recovery panel with copy-pasteable commands instead of
    // the native OS error box. The user quits from the panel's Quit button; the
    // next launch re-runs startApp() (including the upgrade path) from scratch.
    const why = {
      stalled: 'It was starting but stopped reporting progress, so it has most likely hung. ',
      'hard-cap': 'It kept reporting progress but never became healthy within 10 minutes. ',
      'launcher-failed': 'Its launcher (flow start) exited with an error. ',
    }[backendWait.reason] || '';
    const launcherOutput = backendWait.reason === 'launcher-failed' && launch
      ? `\n\nflow start exited with code ${launch.exit.code}:\n${summarizeOutput(launch.tail())}`
      : '';
    markPhase('startup-failed', { reason: backendWait.reason, elapsedSec: backendWait.elapsedSec });
    await showStartupErrorPanel(
      `Flowpad’s backend didn’t respond within ${timeoutSec} seconds. ${why}` +
        'This usually means the installed Flowpad package is out of date or broken.' +
        launcherOutput,
    );
    return;
  }

  // Backend is up — record this desktop version as the baseline so the next
  // launch can detect a wrapper upgrade and re-sync the flowpad package.
  if (app.isPackaged) {
    writeDesktopVersion(app.getVersion());
  }
  // A confirmed healthy startup: the journal's terminal phase, the recovery-update history spent, and any
  // fatal record (the monitor clears its own; this covers a record the monitor did not get to) gone.
  markPhase('backend-healthy');
  writeRecoveryState(updateRecovery.markStartupHealthy());
  clearFailureRecord('the backend is healthy');

  // Load the main UI (or a pending deep-link target if one arrived during startup).
  const startUrl = pendingDeepLink || BACKEND_URL;
  pendingDeepLink = null;
  log.info(`Loading UI from ${redactUrl(startUrl)}`);
  // The splash (`loading.html`) is a real document load, so without this it
  // stays in the navigation history as entry 0 — and Back from the app's home
  // screen lands the user on the loading screen. Drop it once the UI commits,
  // so the app's first screen is the first history entry.
  mainWindow.webContents.once('did-finish-load', () => {
    try {
      mainWindow.webContents.navigationHistory.clear();
      log.info(`[nav] cleared startup history (splash dropped) ${navStateFor(mainWindow)}`);
    } catch (err) {
      log.info(`[nav] could not clear startup history: ${err.message}`);
    }
  });
  mainWindow.webContents.once('did-finish-load', () => {
    offerPostponedRestartPrompt(); // the app is on screen: a held-back "Restart now" can show
    rendererWatchdog.arm(); // the app UI is up: from now on, silence means hung
    startHealthLog();
  });
  mainWindow.loadURL(startUrl);

  // Open DevTools in development
  if (isDev) {
    mainWindow.webContents.openDevTools();
  }

  // Background update check (non-blocking, after UI is loaded). Skipped in dev
  // for the same reason the startup block is: it would stop the developer's
  // live backend and reinstall the PyPI package underneath a running app.
  if (isDev) {
    log.info('Development mode: skipping background update check');
    return;
  }
  void postBootUpdates().catch((err) => log.warn(`[update] the post-boot update checks failed: ${err.message}`));
}

/**
 * The launch's updates once FlowPad is up, in order and one screen at a time (the same mutexes as the periodic
 * check, so nothing stacks with a desktop "update ready" prompt). A desktop the launch's background look found
 * goes first — with a newer engine, in the same one offer — and the engine is offered alone only after the look
 * answered that there is no newer desktop, or gave up (bounded: a slow or offline feed defers the engine offer by
 * at most that bound; a desktop it finds later still goes first). Nothing here holds the app: the backend is up
 * and the UI loads meanwhile.
 */
async function postBootUpdates() {
  const look = launchDesktopLook;
  if (look && !(await look)) {
    log.info('[update] the desktop feed did not answer in time: the engine check goes on (a desktop found later still goes first)');
  }
  // A desktop the launch's background look found while the app started (the engine follows it).
  if (desktopFoundAtLaunch) await offerDesktopFoundAtLaunch(desktopFoundAtLaunch);
  // When the engine question was asked pre-start, the cloud policy decides here; when it moved here, it is asked
  // with the pre-start's comparison (any newer release on PyPI).
  const pkg = await checkPackageUpdateInBackground({ compareWithPypi: engineOfferDeferredToBoot, label: 'post-boot' });
  // Compared with PyPI: that is the engine's check, so its own clock (engineIntervalDue) starts from here — the first
  // tick after a launch with a failing feed does not check it again.
  if (engineOfferDeferredToBoot && pkg === 'ran') scheduleStore.write(updateSchedule.recordEngineCheck(scheduleStore.read(), { at: Date.now() }));
}
// Anything that escapes to the top level must reach the user with "Send Report" — an unhandled rejection in
// startApp used to leave the loading splash up forever, and an uncaught exception only got Electron's stock box.
let crashReported = false;
async function reportStartupCrash(err, where) {
  const text = redact(String((err && (err.stack || err.message)) || err)).slice(0, 4000);
  log.error(`[crash] ${where}: ${text}`);
  if (crashReported) return;
  crashReported = true;
  try {
    // A window to render into → the in-app panel (Share, Copy, Open logs, Quit); otherwise the native dialog.
    await showStartupErrorPanel(`Flowpad hit an unexpected error (${where}).\n\n${text}`, { retryable: false });
  } catch (e) {
    log.error(`[crash] could not show the error: ${e && e.message}`);
  }
}
process.on('uncaughtException', (err) => { reportStartupCrash(err, 'uncaught exception'); });
process.on('unhandledRejection', (reason) => {
  // Logged only: most are benign (a cancelled request), and a dialog per rejection would be noise.
  log.error(`[unhandled rejection] ${redact(String((reason && (reason.stack || reason.message)) || reason)).slice(0, 2000)}`);
});

// App lifecycle events
app.whenReady().then(() => {
  // `ready` still fires after the app.quit() of a launch that lost the single-instance lock. It must not
  // start: it would write its own start over the running app's journal, which reads as a crashed run.
  if (!isPrimaryInstance) return undefined;
  // macOS / Linux shutting down or logging out: nobody is there to answer.
  powerMonitor.on('shutdown', () => quitGate.allow('the system is shutting down'));
  return startApp();
}).catch((err) => reportStartupCrash(err, 'startApp'));

app.on('window-all-closed', () => {
  log.info('All windows closed');
  app.quit();
});

app.on('activate', () => {
  // macOS: clicking the dock icon while stuck on the startup-timeout panel means
  // the user ran the recovery command and wants to retry — relaunch from scratch
  // (the dead window is still open, so the 0-windows path below won't fire).
  if (startupFailed) {
    log.info('[activate] reopen while in startup-failed state — relaunching');
    relaunchAfterStop({
      pendingStop: pendingBackendStop,
      log,
      relaunch: relaunchWithoutInstalling,
      exit: code => app.exit(code),
    });
    return;
  }
  // On macOS, recreate window when dock icon is clicked
  if (BrowserWindow.getAllWindows().length === 0) {
    if (uvManager && uvManager.isInstalling()) {
      createWindow(); // the running startup owns the install; only the window is missing
    } else {
      startApp();
    }
  }
});

// Every quit — the window's X (it routes here, see createWindow), Cmd+Q,
// Alt+F4, the dock — asks first (quit-gate.js). Only on "Quit" does the
// shutdown run. Quitting while `uv tool install` is replacing the venv aborts
// it and the next launch repairs it (UvManager.hadInterruptedInstall).
// Nothing to ask when there is no window to ask over (the single-instance
// exit) or when the startup already failed (the backend is stopped; the panel
// has its own Quit button).
app.on('before-quit', (event) => {
  if (isQuitting) return;
  const askFirst = !quitGate.isConfirmed() && !startupFailed && mainWindow && !mainWindow.isDestroyed();
  if (askFirst) {
    event.preventDefault();
    quitGate.request(quitPhase()).then((yes) => {
      if (yes) app.quit();
    });
    return;
  }
  isQuitting = true;
  rendererWatchdog.stop();
  if (healthLogTimer) { clearInterval(healthLogTimer); healthLogTimer = null; }
  markPhase('clean-exit');

  log.info('Quitting — stopping backend...');

  // Hide window immediately so the user sees instant close
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.hide();
  }

  if (uvManager) {
    event.preventDefault();

    // First refuse anything new: the startup chain is still running and would
    // otherwise launch `flow start` after the stop below — a detached backend
    // outliving the app. Also aborts a running install.
    uvManager.close();

    // Graceful shutdown: flow stop, then kill any remaining processes on port.
    // We exit only once that has finished — see shutdown.js for why exiting
    // on a timer stranded the next launch with "service_busy".
    shutdown = createShutdown({
      uvManager,
      log,
      exit: code => app.exit(code),
      relaunch: relaunchApp,
    });
    shutdown.run();
  }
});

// IPC handlers for renderer communication
// Copy a command to the clipboard for the startup-timeout recovery panel.
ipcMain.handle('copy-to-clipboard', (_event, text) => {
  if (typeof text === 'string' && text.length > 0) {
    clipboard.writeText(text);
    return true;
  }
  return false;
});

ipcMain.handle('capture-region', async (event, rawRegion) => {
  const win = BrowserWindow.fromWebContents(event.sender);
  if (!win || win.isDestroyed()) {
    throw new Error('No active window to capture');
  }

  const region = rawRegion && typeof rawRegion === 'object' ? rawRegion : {};
  const toNumber = (value, fallback = 0) => {
    const n = Number(value);
    return Number.isFinite(n) ? n : fallback;
  };

  const bounds = win.getContentBounds();
  const maxX = Math.max(0, bounds.width - 1);
  const maxY = Math.max(0, bounds.height - 1);
  const rect = {
    x: Math.min(maxX, Math.max(0, Math.floor(toNumber(region.x)))),
    y: Math.min(maxY, Math.max(0, Math.floor(toNumber(region.y)))),
    width: Math.max(1, Math.ceil(toNumber(region.width, bounds.width))),
    height: Math.max(1, Math.ceil(toNumber(region.height, bounds.height))),
  };
  rect.width = Math.min(rect.width, Math.max(1, bounds.width - rect.x));
  rect.height = Math.min(rect.height, Math.max(1, bounds.height - rect.y));

  const image = await win.webContents.capturePage(rect);
  return image.toDataURL();
});

// Screen recording: the macOS grant the top bar's Record button depends on, and the
// settings pane to send the person to when it was refused (the app cannot re-prompt).
ipcMain.handle('screen-capture-status', () => screenCapture.screenCaptureStatus(systemPreferences, process.platform));
ipcMain.handle('open-screen-recording-settings', async () => {
  if (process.platform !== 'darwin') return false;
  await require('electron').shell.openExternal(screenCapture.SCREEN_RECORDING_SETTINGS_URL);
  return true;
});

// Quit from the startup-timeout recovery panel's "Quit" button.
ipcMain.handle('open-logs-folder', async () => {
  const err = await require('electron').shell.openPath(MAIN_DESKTOP_LOG_DIR);
  if (err) log.warn(`[logs] could not open ${MAIN_DESKTOP_LOG_DIR}: ${err}`);
  return !err;
});

// "Send Report" on the startup error panel. Builds a zip of the newest desktop log and the
// newest backend-server log (tails, obvious secrets masked) and uploads it to the hub's
// anonymous support-bundle intake (support-upload.js), which stores it in GCS and notifies
// the team — nothing for the user to attach or mail (FLOWPAD-2251). `email` is the user's
// optional reply address; empty means anonymous.

/**
 * Build the support bundle and upload it. On success the submissionId is the reference the
 * user can quote to support; on failure zipPath still points at the built zip, so the
 * caller can offer "Export logs" as the offline fallback.
 * `headline` says which failure this is ("window crashed", "did not start") in the bundle's info.txt.
 * Used by the error panel (IPC) and by every native failure dialog (failure-dialog.js).
 */
async function shareDiagnostics(detail, headline = 'did not start', email = '') {
  try {
    const shownError = redact(String(detail || '')).slice(0, 4000);
    const info = { ...supportInfo(), context: headline };
    const bundle = buildSupportZip({
      sources: supportSources(),
      info,
      detail: shownError + supportFailureRecordText(),
    });
    log.info(`[share-logs] built ${bundle.zipPath} (${bundle.bytes} bytes; included: ${bundle.included.join(', ') || 'none'})`);
    const upload = await uploadSupportBundle({ cloudUrl: FLOWPAD_CLOUD_URL, zipPath: bundle.zipPath, email, info });
    if (!upload.ok) {
      log.warn(`[share-logs] upload failed: ${upload.error}`);
      return { ok: false, error: upload.error, zipPath: bundle.zipPath };
    }
    log.info(`[share-logs] uploaded ${bundle.zipPath} as ${upload.submissionId}`);
    return { ok: true, submissionId: upload.submissionId, zipPath: bundle.zipPath, bytes: bundle.bytes, included: bundle.included, missing: bundle.missing };
  } catch (err) {
    log.warn(`[share-logs] failed: ${err.message}`);
    return { ok: false, error: err.message };
  }
}

ipcMain.handle('share-logs', (_event, detail, email) => shareDiagnostics(detail, 'did not start', email));

ipcMain.on('quit-app', () => {
  app.quit();
});

ipcMain.handle('get-backend-url', () => BACKEND_URL);

ipcMain.handle('get-app-version', () => app.getVersion());

// ── OS-level desktop notifications ───────────────────────────────────────────
// Native surfaces for the `desktop_notify` ui_command (see the renderer's
// handleDesktopNotify). Three channels: banner, dock/launcher badge, and an
// attention signal (dock bounce on macOS, taskbar flash on Linux/Windows).
let lastNote = null; // close the previous banner before the next so macOS doesn't coalesce
let notifySeq = 0; // unique-body suffix — a repeated identical body is silently dropped

// Show an OS banner. On click: focus the window (restoring if minimized) and
// round-trip the opaque clickTarget to the renderer, which owns navigation.
ipcMain.handle('notify-os', (_event, payload) => {
  const { title, body, clickTarget } = payload && typeof payload === 'object' ? payload : {};
  if (!Notification.isSupported()) return false;
  try {
    if (lastNote) {
      try { lastNote.close(); } catch { /* already gone */ }
    }
    notifySeq += 1;
    lastNote = new Notification({
      title: typeof title === 'string' && title ? title : 'Flowpad',
      // Zero-width space suffix keeps each body unique (invisible) so macOS
      // renders every banner instead of collapsing repeats.
      body: `${typeof body === 'string' ? body : ''}${'​'.repeat(notifySeq % 8)}`,
      silent: false,
    });
    lastNote.on('click', () => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        if (mainWindow.isMinimized()) mainWindow.restore();
        mainWindow.show();
        mainWindow.focus();
        mainWindow.webContents.send('notification-click', { clickTarget });
      }
    });
    lastNote.show();
    return true;
  } catch (err) {
    log.warn(`[notify] notify-os failed: ${err.message}`);
    return false;
  }
});

// Set the dock (macOS) / launcher (Linux Unity) badge count. 0 clears it.
ipcMain.handle('set-badge', (_event, n) => {
  try {
    app.setBadgeCount(Math.max(0, Number(n) | 0));
    return true;
  } catch (err) {
    log.warn(`[notify] set-badge failed: ${err.message}`);
    return false;
  }
});

// Attention signal: dock bounce (macOS) or taskbar flash (Linux/Windows). Only
// fires when the window is NOT focused — no point yelling at a user already
// looking at the app.
ipcMain.handle('notify-attention', () => {
  try {
    if (mainWindow && !mainWindow.isDestroyed() && mainWindow.isFocused()) return false;
    if (process.platform === 'darwin') {
      app.dock?.bounce('critical');
    } else if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.flashFrame(true);
    }
    return true;
  } catch (err) {
    log.warn(`[notify] notify-attention failed: ${err.message}`);
    return false;
  }
});

ipcMain.handle('get-startup-logs', () => {
  const logs = [];

  // Electron log (newest in main_desktop/)
  try {
    const newest = getNewestLogFile(path.join(LOGS_BASE, 'main_desktop'));
    if (newest) {
      const content = fs.readFileSync(newest.path, 'utf8');
      logs.push({ name: 'Electron', path: newest.path, content });
    }
  } catch { /* ignore */ }

  // Monitor log (newest in monitor/)
  try {
    const newest = getNewestLogFile(path.join(BACKEND_LOGS, 'monitor'));
    if (newest) {
      const content = fs.readFileSync(newest.path, 'utf8');
      logs.push({ name: 'Monitor', path: newest.path, content });
    }
  } catch { /* ignore */ }

  // Server log (newest in server/)
  try {
    const newest = getNewestLogFile(path.join(BACKEND_LOGS, 'server'));
    if (newest) {
      const content = fs.readFileSync(newest.path, 'utf8');
      logs.push({ name: 'Server', path: newest.path, content });
    }
  } catch { /* ignore */ }

  return logs;
});

// ---------------------------------------------------------------------------
// Live log tailing — pushes new log lines to the renderer every second
// ---------------------------------------------------------------------------
let _logWatchInterval = null;
const _logFileOffsets = {};  // { filePath: bytesReadSoFar }

function _getLogFiles() {
  const files = [];

  // Re-discover newest file in each subdirectory on every tick
  const subdirs = [
    { name: 'Electron', dir: path.join(LOGS_BASE, 'main_desktop') },
    { name: 'Monitor', dir: path.join(BACKEND_LOGS, 'monitor') },
    { name: 'Server', dir: path.join(BACKEND_LOGS, 'server') },
  ];

  for (const { name, dir } of subdirs) {
    const newest = getNewestLogFile(dir);
    if (newest) {
      files.push({ name, path: newest.path });
    }
  }

  return files;
}

function _readNewContent(filePath) {
  try {
    const stat = fs.statSync(filePath);
    const prev = _logFileOffsets[filePath] || 0;

    // File was truncated / rotated — reset
    if (stat.size < prev) {
      _logFileOffsets[filePath] = 0;
    }

    const offset = _logFileOffsets[filePath] || 0;
    if (stat.size <= offset) return '';

    const fd = fs.openSync(filePath, 'r');
    const buf = Buffer.alloc(stat.size - offset);
    fs.readSync(fd, buf, 0, buf.length, offset);
    fs.closeSync(fd);

    _logFileOffsets[filePath] = stat.size;
    return buf.toString('utf8');
  } catch {
    return '';
  }
}

ipcMain.on('watch-startup-logs', (event) => {
  // Initialise offsets to current file sizes so we only stream NEW content
  const initialFiles = _getLogFiles();
  for (const f of initialFiles) {
    try {
      _logFileOffsets[f.path] = fs.statSync(f.path).size;
    } catch {
      _logFileOffsets[f.path] = 0;
    }
  }

  if (_logWatchInterval) clearInterval(_logWatchInterval);

  _logWatchInterval = setInterval(() => {
    if (!mainWindow || mainWindow.isDestroyed()) {
      clearInterval(_logWatchInterval);
      _logWatchInterval = null;
      return;
    }
    // Re-discover log files each tick — server.log / monitor.log may appear later
    const logFiles = _getLogFiles();
    const updates = [];
    for (const f of logFiles) {
      // First time seeing this file — start tailing from current position
      if (_logFileOffsets[f.path] === undefined) {
        try {
          _logFileOffsets[f.path] = fs.statSync(f.path).size;
        } catch {
          _logFileOffsets[f.path] = 0;
        }
      }
      const newContent = _readNewContent(f.path);
      if (newContent) {
        updates.push({ name: f.name, content: newContent });
      }
    }
    if (updates.length) {
      mainWindow.webContents.send('startup-logs-update', updates);
    }
  }, 1000);
});

ipcMain.on('unwatch-startup-logs', () => {
  if (_logWatchInterval) {
    clearInterval(_logWatchInterval);
    _logWatchInterval = null;
  }
});

ipcMain.handle('restart-backend', async () => {
  if (!uvManager) return false;
  // One backend start at a time: a restart asked for while startup (or another restart) is still
  // starting the backend is refused, never run under it.
  const r = await startGuard.run('restart-backend', async () => {
    await uvManager.restart();
    return (await waitForBackend()).ready;
  });
  return r.skipped ? false : r.result;
});

// The failure panel's "Update FlowPad": handled by waitForPanelAction's listener while the panel is up;
// a stray message outside that window is ignored (no listener → nothing happens).
ipcMain.on('update-desktop-recovery', () => {});

/**
 * "Export logs" on the failure panel: the same zip "Send Report" builds (support-bundle.js) saved where
 * the user chooses — the manual way to get the logs to the team when the upload cannot reach the
 * service (offline, blocked egress, or the intake itself failing).
 */
async function exportDiagnostics(detail) {
  try {
    const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
    const parent = mainWindow && !mainWindow.isDestroyed() ? mainWindow : undefined;
    const { canceled, filePath } = await dialog.showSaveDialog(parent, {
      title: 'Export FlowPad logs',
      defaultPath: path.join(app.getPath('desktop'), `flowpad-support-${stamp}.zip`),
      filters: [{ name: 'Zip archive', extensions: ['zip'] }],
    });
    if (canceled || !filePath) return { ok: false, canceled: true };
    const bundle = buildSupportZip({
      sources: supportSources(),
      info: supportInfo(),
      detail: redact(String(detail || '')).slice(0, 4000) + supportFailureRecordText(),
      outDir: path.dirname(filePath),
    });
    if (bundle.zipPath !== filePath) fs.renameSync(bundle.zipPath, filePath);
    log.info(`[export-logs] saved ${filePath} (${bundle.bytes} bytes; included: ${bundle.included.join(', ') || 'none'})`);
    return { ok: true, zipPath: filePath, included: bundle.included, missing: bundle.missing };
  } catch (err) {
    log.warn(`[export-logs] failed: ${err.message}`);
    return { ok: false, error: err.message };
  }
}
ipcMain.handle('export-logs', (_event, detail) => exportDiagnostics(detail));

/** The log directories a support bundle takes the newest file of. */
function supportSources() {
  return [
    { label: 'desktop', dir: path.join(LOGS_BASE, 'main_desktop') },
    { label: 'server', dir: path.join(BACKEND_LOGS, 'server') },
    { label: 'monitor', dir: path.join(BACKEND_LOGS, 'monitor') },
  ];
}
function supportInfo() {
  return {
    app: app.getVersion(),
    engine: (uvManager && uvManager.getInstalledVersionSync()) || 'unknown',
    runtime: (uvManager && uvManager.repairedRuntimePython && uvManager.repairedRuntimePython()) || 'uv-managed',
    instance: FLOW_INSTANCE,
    platform: `${process.platform} ${process.arch} ${os.release()}`,
    electron: process.versions.electron,
    packaged: app.isPackaged,
    startupPhase: journal ? journal.phase() : null,
  };
}
/** The monitor's fatal-failure record, verbatim, when there is one. */
function supportFailureRecordText() {
  try { return `\n\nserver-failure.json:\n${fs.readFileSync(fatalFailure.failureRecordPath(INSTANCE_DIR), 'utf8')}`; } catch { return ''; }
}

// `version`: the release the version popover names on its button ("Upgrade to vX") — installed exactly, so a
// release prepared earlier is used only when it IS that one (a newer release since, or a prepared one yanked
// since, is downloaded instead). Anything that is not a plain version string is ignored (the newest compatible).
// The release the version popover offers on the desktop: the newest one THIS desktop runs (PyPI's newest may need
// a newer desktop). A version when it is newer than the installed engine; false when nothing newer runs here;
// null when it cannot be decided (PyPI unreachable) — the popover then falls back to PyPI's newest, which the
// upgrade below checks before touching anything.
ipcMain.handle('engine-upgrade-target', async () => {
  if (!uvManager) return null;
  try {
    const picked = await uvManager.resolveCompatibleEngineVersion();
    if (!picked) return null;
    const installed = uvManager.getInstalledVersionSync();
    return !installed || isNewer(installed, picked.version) ? picked.version : false;
  } catch (err) {
    log.info(`[update] no engine release for the version popover: ${String((err && err.message) || err).split('\n')[0]}`);
    return false; // PyPI answered and nothing is compatible with this desktop
  }
});

ipcMain.handle('desktop-update-info', () => desktopUpdateInfo());

// "Update desktop" in the version popover: the download the offer's "Update now" starts — it opens the
// "update ready" prompt when done (Restart now / Later), and the engine follows the new desktop after the restart.
ipcMain.handle('desktop-update-download', async () => {
  if (!app.isPackaged || process.windowsStore) return { started: false, reason: 'unsupported' };
  if (desktopDownloadedVersion) return { started: true, ready: true, version: desktopDownloadedVersion };
  if (desktopDownloadInFlight) return { started: true, version: desktopDownloadVersion };
  if (desktopUpdateBusy()) return { started: false, reason: 'busy' };
  // electron-updater downloads what its last check found: look at the feed now (the popover's GitHub row may be
  // ahead of the last check).
  const version = await getDesktopUpdateVersion({ desktopOnly: true });
  if (!version) return { started: false, reason: desktopStatus.state === 'unknown' ? 'check-failed' : 'no-update' };
  if (desktopDownloadInFlight) return { started: true, version: desktopDownloadVersion };
  if (desktopUpdateBusy()) return { started: false, reason: 'busy' };
  log.info(`[electron-updater] ${version}: download started from the version popover`);
  offeredDesktopVersion = version;
  pendingDesktopVersion = version;
  downloadDesktopUpdateInBackground({ version, onDownloaded: recordOfferedWhenDownloaded(version) });
  return { started: true, version };
});

// "Restart to update" in the version popover: the "Restart now" of the update-ready prompt — also for an update
// postponed there with "Later", so it never has to wait for the next quit or reminder.
ipcMain.handle('desktop-update-install', async () => {
  if (!desktopDownloadedVersion) return { started: false, reason: 'not-downloaded' };
  if (desktopUpdateBusy()) return { started: false, reason: 'busy' };
  return activateUpdate('the version popover');
});

// The one ready update set (updateReadyState), and "Restart" — from the "Update Ready" toast or the top bar's indicator.
ipcMain.handle('update-ready-info', () => updateReadyState());
ipcMain.handle('update-activate', () => activateUpdate('Update Ready'));
// The version popover saw a newer release on PyPI than the engine update waiting: look now — the same quiet check
// the 20-minute pass runs (a newer release replaces the waiting one, no toast) — instead of at the next pass.
ipcMain.handle('update-refresh-waiting-engine', () => {
  if (!engineUpdateWaiting() || packageUpdateInFlight || activationInFlight) return { started: false };
  void checkPackageUpdateInBackground({ label: 'version popover', quiet: true });
  return { started: true };
});

ipcMain.handle('update-ready-take-toast', () => {
  const state = updateReadyState();
  const take = pendingToast && state.ready;
  pendingToast = false;
  return take ? state : null;
});

ipcMain.handle('upgrade-flowpad', async (_event, version) => upgradeEngine(version));

/** The engine upgrade the version popover (and an engine-only "Update Ready") runs: checked, then swapped. */
async function upgradeEngine(version) {
  if (!uvManager) return { success: false, error: 'No uv manager' };
  const target = isInstallableVersion(version) ? version : null;
  // Desktop first: refuse before touching the running server or the window.
  // An old failed desktop check is looked at again first: the user is asking NOW (engineChangeAllowedAfterRecheck).
  const policy = await engineChangeAllowedAfterRecheck('upgrade-flowpad IPC');
  if (policy !== 'allow') {
    // Only a newer desktop (pending or known) refuses here: a feed that does not answer falls back to the
    // compatibility-checked path inside engineChangeAllowedAfterRecheck.
    return { success: false, desktopUpdatePending: true, error: 'A newer FlowPad desktop must be installed first; the engine is updated after it.' };
  }
  if (target) {
    // Before the server is touched: a release this desktop cannot run is refused here, with the app untouched.
    try {
      await uvManager._assertCandidateCompatible(target);
    } catch (err) {
      log.warn(`[update] upgrade to ${target} refused: ${String((err && err.message) || err).split('\n')[0]}`);
      return { success: false, error: err.message };
    }
  }
  const guarded = await startGuard.run('upgrade-flowpad', () => upgradeFlowpadAndRestart(target));
  return guarded.skipped ? { success: false, error: 'the backend is already being started' } : guarded.result;
}

async function upgradeFlowpadAndRestart(version = null) {
  let serverStopped = false;
  try {
    // Show loading screen
    if (mainWindow && !mainWindow.isDestroyed()) {
      await mainWindow.loadFile(path.join(__dirname, 'loading.html'));
      await new Promise(r => setTimeout(r, 200));
    }

    sendStatus('Stopping server');
    serverStopped = true;
    await uvManager._flowStop();
    await uvManager._killPort(9007);
    uvManager.isShuttingDown = false;
    uvManager._backendProcess = null;

    await uvManager.upgrade({ version, onProgress: installProgress('Upgrading Flowpad') });

    sendStatus('Starting server');
    await uvManager.start();

    sendStatus('Waiting for server');
    let { ready } = await waitForBackend({ maxChecks: POST_UPGRADE_HEALTH_CHECKS });
    // Installed, but it does not come up: the engine that worked goes back, and the app runs on it again.
    let restoredPrevious = false;
    if (!ready && uvManager.hasUnconfirmedActivation()) {
      const wait = await restorePreviousEngineAndStart('did not become healthy');
      restoredPrevious = !!(wait && wait.ready);
      ready = restoredPrevious;
    }

    if (ready && mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.loadURL(BACKEND_URL);
    }
    if (ready) {
      noteEngineHealthy();
      void uvManager.compileBytecodeInBackground(); // after a prepared (bytecode-less) upgrade; else a no-op
    }
    if (!ready) showUpgradeFailurePanel(new Error('the upgraded FlowPad engine did not become healthy'));

    return restoredPrevious
      ? { success: false, restoredPrevious: true, error: 'The new FlowPad engine did not start, so the previous one was restored.' }
      : { success: ready };
  } catch (err) {
    // The server is down and the upgrade failed (the install rolled back what it could): bring the running
    // version back, as the engine dialog's upgrade does — never the loading screen with no backend.
    if (serverStopped) {
      const restored = await uvManager._recoverRunningBackendAfterFailedUpgrade(mainWindow, { waitForBackend, backendUrl: BACKEND_URL, sendStatus })
        .catch(() => false);
      if (!restored) showUpgradeFailurePanel(err);
    }
    return { success: false, error: err.message };
  }
}

/**
 * The launch's freshly installed engine did not come up (`reason`): stop it, put back the engine it replaced
 * (UvManager.restorePreviousEngine — the cache first) and wait for THAT one. The new wait's result, or null when
 * nothing could be put back (then the caller's own failure handling runs on the original result).
 */
async function restorePreviousEngineAndStart(reason) {
  try {
    sendStatus('Restoring the previous FlowPad engine');
    try { await uvManager.stop(); } catch (err) { log.warn(`[update] stopping the new engine failed: ${err.message}`); }
    uvManager.isShuttingDown = false;
    const restored = await uvManager.restorePreviousEngine({
      why: `did not start (${reason})`,
      onProgress: installProgress('Restoring the previous FlowPad engine'),
    });
    if (!restored) return null;
    sendStatus('Starting flowpad');
    await uvManager.start();
    sendStatus('Waiting for server');
    return await waitForBackend();
  } catch (err) {
    log.warn(`[update] restoring the previous engine failed: ${err.message}`);
    return null;
  }
}

/** The popover's upgrade left no working backend: the error panel (its Quit / commands), not a stuck splash. */
function showUpgradeFailurePanel(err) {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  void showStartupErrorPanel(describeStartupFailure(err), { retryable: false })
    .catch((e) => log.warn(`[update] showing the upgrade failure panel failed: ${e && e.message}`));
}

/**
 * Provision the per-instance Fernet sod-key in the OS keychain via the
 * bundled signed flow-rs binary. Returning the value here lets the
 * renderer hand it to Python via the /secrets/seed-key endpoint, so
 * Python never makes a keyring write of its own — keeping the keychain
 * ACL trust list flow-rs-only (no python3.x ownership).
 *
 * Two modes:
 *   * No argument: mint a fresh Fernet key (32 random bytes, url-safe
 *     base64). Used in fresh-install + SecretApprovalDialog approval.
 *   * `existingValue` supplied: write the supplied value verbatim.
 *     Used by the one-shot legacy migration flow — backend reads the
 *     legacy python3.x-owned key (which still decrypts the existing
 *     sodot) and hands it here so flow-rs can re-write it at the
 *     `.flow-rs` slot, preserving the user's secrets.
 *
 * Idempotent: if an entry already exists at the flow-rs slot, returns
 * it unchanged (skips both mint AND re-write).
 */
ipcMain.handle('secrets:provision-sod-key', async (_event, existingValue) => {
  let flowRs;
  try {
    flowRs = require('./flow-rs-keychain');
  } catch (err) {
    log.error(`[secrets] flow-rs-keychain not available: ${err.message}`);
    throw new Error('flow-rs-keychain unavailable');
  }
  const account = flowRs.sodKeyAccount();
  try {
    const existing = await flowRs.getKeyRestricted(SOD_KEY_KEYCHAIN_SERVICE, account);
    if (existing) {
      log.info(`[secrets] sod_key already present in keychain (${account}); returning existing`);
      return existing;
    }
  } catch (err) {
    log.warn(`[secrets] keychain probe failed (${err.message}); minting/migrating fresh`);
  }
  let key;
  if (typeof existingValue === 'string' && existingValue.length > 0) {
    key = existingValue;
    log.info(`[secrets] migrating supplied legacy sod_key to keychain (${account}) via flow-rs`);
  } else {
    // Fernet key: 32 random bytes, url-safe base64 with padding.
    key = crypto.randomBytes(32).toString('base64')
      .replace(/\+/g, '-').replace(/\//g, '_');
    log.info(`[secrets] minted fresh sod_key for keychain (${account})`);
  }
  await flowRs.setKeyRestricted(SOD_KEY_KEYCHAIN_SERVICE, account, key);
  log.info(`[secrets] wrote sod_key to keychain (${account})`);
  return key;
});

ipcMain.handle('open-external', async (_, url) => {
  const { shell } = require('electron');
  log.info(`[open-external] requested: ${redactUrl(url)}`);
  // Only allow http/https URLs for security — and mailto:, which hands a draft to the mail app
  // (a page's "send by email"); no other scheme reaches the system.
  if (typeof url === 'string' && /^(https?:\/\/|mailto:)/.test(url)) {
    await shell.openExternal(url);
    return true;
  }
  log.warn(`[open-external] blocked URL: ${redactUrl(url)}`);
  return false;
});

