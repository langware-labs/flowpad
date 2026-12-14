'use strict';

/*
 * A brake on the hung-window restart loop. Restarting a frozen window helps once; on 2026-12-01 a
 * low-memory machine was restarted 9 times in 36 minutes, the window freezing again each time. After
 * `limit` restarts within `windowMs`, the caller stops restarting by itself and asks the person instead.
 */

const DEFAULT_LIMIT = 3;
const DEFAULT_WINDOW_MS = 10 * 60 * 1000;

function createRestartBrake({ limit = DEFAULT_LIMIT, windowMs = DEFAULT_WINDOW_MS, now = Date.now } = {}) {
  let times = [];
  return {
    /** A restart is about to happen: true = go ahead, false = too many lately, ask the person. */
    allow() {
      const t = now();
      times = times.filter((x) => t - x < windowMs);
      if (times.length >= limit) return false;
      times.push(t);
      return true;
    },
    /** The person chose to restart anyway: start counting afresh. */
    release() { times = []; },
    /** For logs: restarts counted in the current window. */
    count() { const t = now(); return times.filter((x) => t - x < windowMs).length; },
  };
}

module.exports = { createRestartBrake };
