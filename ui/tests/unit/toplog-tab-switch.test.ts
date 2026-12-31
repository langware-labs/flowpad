import { DockPointer } from '@src/navigation/DockPointer';
import { NavigationActions } from '@src/navigation/NavigationActions';
import {
  arriveAt,
  beginTabSwitch,
  currentNavigation,
  redirectedTo,
  resetNavigationForTests,
  sinceTabSwitch,
} from '@src/navigation/tab-switch-state';
import { causeNow, duringScript, followInput, resetNavigationCauseForTests, toplog, ViewType } from '@sdk';
import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

/** Force the toplog singleton's state without a backend round-trip. */
function setToplog(filter: Record<string, boolean>) {
  (toplog as any)._apply({ enabled: true, filter });
}

function tabSwitchLines(spy: ReturnType<typeof vi.spyOn>): string[] {
  return spy.mock.calls.filter((c) => /^\[toplog:(navigation|tab_switch)/.test(String(c[0]))).map((c) => String(c[1]));
}

/** The person presses `label`; the browser says a click is being handled for as long as `active`. */
function press(label: string, active = true): void {
  document.body.innerHTML = `<button aria-label="${label}"><i>x</i></button>`;
  vi.stubGlobal('navigator', Object.assign(Object.create(navigator), { userActivation: { isActive: active } }));
  document.querySelector('i')!.dispatchEvent(new Event('pointerdown', { bubbles: true }));
}

/**
 * The `navigation` trail starts where a navigation that will actually move the
 * app is committed, and a click that moves nothing says so — both are what a
 * "the tab didn't switch" report is read from.
 */
describe('toplog navigation — start / noop', () => {
  beforeAll(followInput);
  let logSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    window.history.pushState({}, '', '/dock/shell/agentic_process-aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa');
    logSpy = vi.spyOn(console, 'log').mockImplementation(() => {});
    const t = toplog as any;
    if (t._flushTimer !== null) clearTimeout(t._flushTimer);
    t._flushTimer = null;
    t._queue = [];
  });

  afterEach(() => {
    NavigationActions.resetPendingNavigationForTests();
    (toplog as any)._apply({ enabled: false, filter: {} });
    (toplog as any)._queue = [];
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    resetNavigationCauseForTests();
    resetNavigationForTests();
  });

  it.each(['navigation', 'tab_switch'])('a navigation nobody explains writes one start line, with the code that asked (%s)', (tag) => {
    setToplog({ [tag]: true });
    const before = currentNavigation().cause.id;
    const navigate = vi.fn();
    const navigation = new NavigationActions(navigate);

    navigation.openDock(new DockPointer(ViewType.PREFERENCES, null));

    expect(navigate).toHaveBeenCalledTimes(1);
    const lines = tabSwitchLines(logSpy);
    expect(lines).toHaveLength(1);
    expect(lines[0]).toMatch(
      /^start nav=\w{8} by=unknown trigger=- from=shell:agentic_process-aaaaaaaa\S* to=preferences: visibility=\w+ caller=.*openDock/,
    );
    expect(currentNavigation().cause.id).not.toBe(before);
    expect(currentNavigation().readyLogged).toBe(false);
  });

  it('opening the dock already shown writes a noop line and no start', () => {
    setToplog({ tab_switch: true });
    window.history.pushState({}, '', '/dock/preferences');
    const current = DockPointer.fromUrl('/dock/preferences');
    const navigate = vi.fn();
    const navigation = new NavigationActions(navigate);

    navigation.openDock(current);

    expect(navigate).not.toHaveBeenCalled();
    const lines = tabSwitchLines(logSpy);
    expect(lines).toHaveLength(1);
    expect(lines[0]).toMatch(/^noop nav=\w{8} \+\d+ms reason=same_dock to=preferences:/);
  });

  it('a param edit on the current surface is an edit, not a click', () => {
    setToplog({ tab_switch: true });
    window.history.pushState({}, '', '/dock/preferences');
    const navigation = new NavigationActions(vi.fn());

    navigation.setOption('highlight', 'x');

    const lines = tabSwitchLines(logSpy);
    expect(lines).toHaveLength(1);
    expect(lines[0]).toMatch(/^start nav=\w{8} by=unknown trigger=edit from=preferences: to=preferences: /);
  });

  it('writes nothing while the tag is off, and still knows why', () => {
    setToplog({ pty: true });
    press('Preferences');
    const navigation = new NavigationActions(vi.fn());

    navigation.openDock(new DockPointer(ViewType.PREFERENCES, null));

    expect(tabSwitchLines(logSpy)).toHaveLength(0);
    expect((toplog as any)._queue).toHaveLength(0);
    expect(currentNavigation().cause).toMatchObject({ actor: 'user', trigger: 'click', source: 'Preferences' });
  });

  it('a click names its control, once per navigation, however long its work takes', async () => {
    setToplog({ navigation: true });
    press('Open report');
    const prepared = causeNow(); // e.g. the session becomes a Vibe tab first
    await Promise.resolve();
    const navigation = new NavigationActions(vi.fn());
    navigation.openDock(new DockPointer(ViewType.PREFERENCES, null));
    expect(tabSwitchLines(logSpy)[0]).toContain('by=user trigger=click source="Open report"');
    expect(currentNavigation().cause.id).toBe(prepared.id);

    beginTabSwitch(undefined, '/dock/home');
    expect(currentNavigation().cause).toMatchObject({ actor: 'user', source: 'Open report' });
    expect(currentNavigation().cause.id).not.toBe(prepared.id);

    beginTabSwitch({ actor: 'user', trigger: 'back' }, '/dock/preferences'); // a gesture: not about that click
    expect(currentNavigation().cause.source).toBeUndefined();
  });

  it('what happens long after the click is not the click', () => {
    press('Open report', false);
    beginTabSwitch(undefined, '/dock/preferences');
    expect(currentNavigation().cause.actor).toBe('unknown');

    press('Open report'); // still "active" 6 s later: a press inside an embedded page, which we never saw
    const later = performance.now() + 6000;
    vi.spyOn(performance, 'now').mockReturnValue(later);
    beginTabSwitch(undefined, '/dock/home');
    expect(currentNavigation().cause.actor).toBe('unknown');
  });

  it('never keeps what was typed', () => {
    document.body.innerHTML = '<label><input aria-label="Search" value="my secret"></label>';
    vi.stubGlobal('navigator', Object.assign(Object.create(navigator), { userActivation: { isActive: true } }));
    document.querySelector('input')!.dispatchEvent(new KeyboardEvent('keydown', { key: 's', bubbles: true }));
    expect(causeNow()).toMatchObject({ actor: 'user', trigger: 'key', source: 'key Search' });
    expect(JSON.stringify(causeNow())).not.toContain('secret');
  });

  it('what a session or the app opens is theirs, also right after a click', async () => {
    press('Open report');
    const show = { id: 'b1b1b1b1-0000-4000-8000-000000000000', actor: 'session' as const, trigger: 'show', at: '' };
    beginTabSwitch(show, '/dock/preferences');
    expect(currentNavigation().cause).toMatchObject({ id: show.id, actor: 'session', trigger: 'show' });
    resetNavigationCauseForTests();
    await duringScript({ actor: 'session', trigger: 'script', source: 'agentic_process-1' }, () => {
      beginTabSwitch(undefined, '/dock/home');
      return Promise.resolve();
    });
    expect(currentNavigation().cause).toMatchObject({ actor: 'session', trigger: 'script', source: 'agentic_process-1' });
  });

  it('a redirect keeps the id, and a loader that ends late keeps the navigation it started for', () => {
    setToplog({ navigation: true });
    beginTabSwitch({ trigger: 'link' }, '/dock/shell/a');
    const slow = arriveAt('http://localhost:3000/dock/shell/a');
    redirectedTo(slow, '/dock/shell/b', 'missing_session');
    expect(arriveAt('http://localhost:3000/dock/shell/b')).toBe(slow); // where we sent it: the same navigation
    beginTabSwitch({ trigger: 'link' }, '/dock/home');
    expect(sinceTabSwitch(slow)).toContain(slow.cause.id.slice(0, 8));
    expect(sinceTabSwitch()).not.toContain(slow.cause.id.slice(0, 8));

    arriveAt('http://localhost:3000/dock/skills'); // a URL our own code never sent
    const lines = tabSwitchLines(logSpy);
    expect(lines).toHaveLength(4);
    expect(lines[1]).toMatch(new RegExp(`^redirect nav=${slow.cause.id.slice(0, 8)} \\+\\d+ms reason=missing_session to=/dock/shell/b$`));
    expect(lines[3]).toMatch(/^start nav=\w{8} by=unknown trigger=router /);
  });
});

describe('every navigation goes through NavigationActions', () => {
  it('a history step has its cause before the router loads it: listeners on window run in the order added', () => {
    const router = readFileSync(path.resolve(__dirname, '../../src/router.tsx'), 'utf8');
    expect(router).toMatch(/^followHistorySteps\(\);\nexport const router = createBrowserRouter\(/m);
  });

  /** Files that hold React Router's own `navigate`, and why. A new one navigates with no cause: use `navigation.*`. */
  const ALLOWED = [
    'components/assets/editor/agent-profile/AgentProfileEditor.tsx', // the hub's launch page, not a dock
    'components/developer-layout/dev-menu.tsx', // developer pages, not docks
    'components/image-editor/SmartImageEditor.tsx', // a hub page
    'components/project-setup/ProjectLoadGate.tsx', // Cancel = one step back
    'navigation/useDockNavigation.ts', // what NavigationActions is made of
    'notifications/command-bridge.tsx', // a toast's address that is no dock
    'pages/discover-page/DiscoverChrome.tsx', // back to the app's root
  ];

  it('and no other file takes the router itself', () => {
    const src = path.resolve(__dirname, '../../src');
    const users = (readdirSync(src, { recursive: true }) as string[])
      .filter((f) => /\.tsx?$/.test(f))
      .filter((f) => /= useNavigate\(\)|\brouter\.navigate\(/.test(readFileSync(path.join(src, f), 'utf8')))
      .map((f) => f.split(path.sep).join('/'));
    expect(users.sort()).toEqual(ALLOWED);
  });
});
