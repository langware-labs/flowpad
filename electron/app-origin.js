'use strict';

/*
 * Which URLs are the app itself, to load in its window and never hand to the system browser.
 *
 * The default profile's backend is the one this app starts (`backendOrigin`). Every other profile is
 * another account's backend on this machine, started by a backend, on a fixed port of the profile
 * band (flow_sdk/profiles: PORT_BASE, PORT_SPAN). Switching profiles navigates the window there.
 */

const PROFILE_PORT_BASE = 9107;
const PROFILE_PORT_SPAN = 90;
const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1']);

function parse(url) {
  try {
    return new URL(url);
  } catch {
    return null;
  }
}

/** A page of an added profile: plain http on this machine, on a port of the profile band. */
function isProfileUrl(url) {
  return isProfile(parse(url));
}

function isProfile(parsed) {
  if (!parsed || parsed.protocol !== 'http:' || !LOOPBACK_HOSTS.has(parsed.hostname)) return false;
  const port = Number(parsed.port);
  return Number.isInteger(port) && port >= PROFILE_PORT_BASE && port < PROFILE_PORT_BASE + PROFILE_PORT_SPAN;
}

/** The default profile's exact origin (scheme, host AND port — a prefix test on the URL string would
 *  also accept ports 90070-90079), or an added profile's. */
function isAppUrl(url, backendOrigin) {
  const parsed = parse(url);
  return !!parsed && (parsed.origin === backendOrigin || isProfile(parsed));
}

/** The backend a page talks to: its own when it is a profile's page, else the default profile's. */
function backendUrlFor(pageUrl, backendUrl) {
  const parsed = parse(pageUrl);
  return isProfile(parsed) ? parsed.origin : backendUrl;
}

module.exports = { PROFILE_PORT_BASE, PROFILE_PORT_SPAN, isProfileUrl, isAppUrl, backendUrlFor };
