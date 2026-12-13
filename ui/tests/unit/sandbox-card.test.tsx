/**
 * The sandbox card on hub home: the Open affordance and the login line.
 *
 * Opening is the one thing you come to a card to do, and it used to be an
 * `ExternalLink` icon that was `opacity-0` until hover — undiscoverable, and
 * once revealed indistinguishable from the share/secrets/delete icons beside
 * it. It is now a labelled button that is always visible; the rarer, more
 * destructive actions keep the hover treatment.
 *
 * The login line answers "whose session is this box running", which previously
 * required opening the share dialog. It reads `logged_in_user`, cached hub-side
 * whenever the workspace is brought up, so rendering it wakes nothing.
 */
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  openSandbox: vi.fn(),
  openNewShell: vi.fn(() => Promise.resolve(null)),
  sandboxes: [] as Array<Record<string, unknown>>,
  details: {} as Record<string, Record<string, unknown>>,
  sandboxesEnabled: true,
  hubOnly: false,
  // This machine's own remote control (the desktop's local route) and the account's access keys.
  ownStatus: vi.fn(),
  listAccessKeys: vi.fn(),
  // What a person's own machine answers about its remote control, asked through the hub.
  remoteStatus: vi.fn(),
}));

vi.mock('@sdk', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  // Only `delete` is replaced. `dataContext` is left ALONE and mutated in
  // `beforeEach` instead: spreading it into a plain object drops its prototype,
  // and HubHome's subtree calls `dataContext.on(...)`.
  return {
    ...actual,
    dataManager: { ...(actual.dataManager as object), delete: vi.fn(() => Promise.resolve()) },
    remoteControlService: { status: h.ownStatus },
    listAccessKeys: h.listAccessKeys,
    remoteAccess: { status: h.remoteStatus },
    deviceKey: () => Promise.resolve({ deviceId: 'dev-1', code: '4F2A' }),
  };
});
vi.mock('@src/navigation/hub-runtime', () => ({ isHubOnly: () => h.hubOnly }));
vi.mock('@src/notifications', () => ({ notify: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({
    navigation: { openPage: vi.fn(), openDock: vi.fn(), openNewShell: h.openNewShell },
    currentDock: { page: 'hub' },
  }),
  useCurrentDock: () => ({ page: 'hub' }),
  useIsHomeSurface: () => true,
}));
vi.mock('@sdk/react/hooks', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useAuth: () => ({ currentUser: { id: 'u1', name: 'Ada' } }),
}));
vi.mock('@src/hooks/useContext', () => ({ useContext: () => ({ project: null }) }));
vi.mock('@src/hooks/use-projects', () => ({
  useProjects: () => ({ projects: [], isLoading: false, refetch: vi.fn() }),
}));
vi.mock('@src/hooks/use-sandboxes', async (importOriginal) => ({
  useSandboxes: () => ({
    sandboxes: h.sandboxes.map((s) => ({ agents: () => Promise.resolve([]), ...s })),
    isLoading: false,
    refetch: vi.fn(),
    createSandbox: vi.fn(),
    launchSandbox: vi.fn(),
    launchingId: null,
    launch: vi.fn(),
    creating: false,
    steps: [],
    launchUrl: null,
    openSandbox: h.openSandbox,
    renameSandbox: vi.fn(),
    deleteSandbox: vi.fn(),
    deletingIds: new Set<string>(),
    upgradeSandbox: vi.fn(),
    upgradingIds: new Set<string>(),
    details: h.details,
  }),
  // The real rule, not a stub: which button a card shows is exactly this
  // question, and a mock that always answered "launched" would let the
  // unlaunched card rot untested.
  isLaunched: (node: { node_provider_id?: string }) => !!node.node_provider_id,
  // Real too: the hub sends `node_provider`, the TS type says `node_provider_type`,
  // and only the real reader bridges the two.
  isUserMachine: (await importOriginal<typeof import('@src/hooks/use-sandboxes')>()).isUserMachine,
  isLocalMachine: (await importOriginal<typeof import('@src/hooks/use-sandboxes')>()).isLocalMachine,
  splitOwnMachine: (await importOriginal<typeof import('@src/hooks/use-sandboxes')>()).splitOwnMachine,
  nextSandboxName: () => 'Sandbox 2',
}));
vi.mock('@src/pages/hub-home/NewSandboxDialog', () => ({ NewSandboxDialog: () => null }));
vi.mock('@src/pages/hub-home/LaunchSandboxDialog', () => ({ LaunchSandboxDialog: () => null }));
vi.mock('@src/pages/hub-home/ShareSandboxDialog', () => ({ ShareSandboxDialog: () => null }));
// The token plan card runs a react-query hook; out of scope here.
vi.mock('@src/components/token-plan/TokenPlanCard', () => ({ TokenPlanCard: () => null }));

import { dataContext } from '@sdk';
import { TooltipProvider } from '@src/components/ui/tooltip';
import { HubHome } from '@src/pages/hub-home/HubHome';

function renderHome() {
  return render(
    <TooltipProvider>
      {/* The cards live on the Machines page since 093f0762d, not on Home. */}
      <HubHome view="machines" />
    </TooltipProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  h.sandboxesEnabled = true;
  h.hubOnly = false;
  // By default the machine answers nothing and the account's keys are not read, as before these existed.
  h.ownStatus.mockRejectedValue(new Error('no backend'));
  h.listAccessKeys.mockRejectedValue(new Error('no backend'));
  h.remoteStatus.mockRejectedValue(new Error('no backend'));
  (dataContext as unknown as { bootstrapInfo: unknown }).bootstrapInfo = { sandboxes_enabled: true };
  h.sandboxes.length = 0;
  for (const k of Object.keys(h.details)) delete h.details[k];
  // A LAUNCHED box: `node_provider_id` is what `ops/setup` writes, and its
  // presence is the whole difference between an Open card and a Launch one.
  h.sandboxes.push({ id: 'node-1', name: 'Sandbox One', node_provider_id: 'sbx-1' });
});
afterEach(() => cleanup());

describe('the Open button', () => {
  it('is a labelled button, not a hover-only icon', async () => {
    renderHome();

    const open = await screen.findByTestId('sandbox-open');

    expect(open.textContent).toContain('Open');
    // The regression: `opacity-0 … group-hover:opacity-100` made this invisible
    // until the pointer happened to land on the card, so it did not exist for
    // anyone who did not already know it was there.
    expect(open.className).not.toContain('opacity-0');
    expect(open.className).not.toContain('group-hover:opacity-100');
  });

  it('opens that sandbox when clicked', async () => {
    renderHome();

    await userEvent.click(await screen.findByTestId('sandbox-open'));

    expect(h.openSandbox).toHaveBeenCalledTimes(1);
    expect(h.openSandbox.mock.calls[0][0]).toMatchObject({ id: 'node-1' });
  });

  it('is disabled, and inert, on a hub that cannot provision', async () => {
    (dataContext as unknown as { bootstrapInfo: unknown }).bootstrapInfo = { sandboxes_enabled: false };
    renderHome();

    const open = await screen.findByTestId('sandbox-open');
    expect(open.hasAttribute('disabled')).toBe(true);

    await userEvent.click(open);
    expect(h.openSandbox).not.toHaveBeenCalled();
  });

  it('stays usable on a machine connected with flow connect, even on a hub that cannot provision', async () => {
    // `sandboxes_enabled` is about provisioning CLOUD sandboxes; a connected machine
    // needs no provider. This is the hub's own wire shape for one (`node_provider`).
    (dataContext as unknown as { bootstrapInfo: unknown }).bootstrapInfo = { sandboxes_enabled: false };
    h.sandboxes[0] = { id: 'node-m', name: '@FLOWPAD-VM', node_provider: 'user_machine', node_provider_id: 'node-m' };
    renderHome();

    const open = await screen.findByTestId('sandbox-open');
    expect(open.hasAttribute('disabled')).toBe(false);

    await userEvent.click(open);
    expect(h.openSandbox).toHaveBeenCalledTimes(1);
    expect(h.openSandbox.mock.calls[0][0]).toMatchObject({ id: 'node-m' });
  });
});

describe('the Terminal button', () => {
  it('opens a new shell on that connected machine', async () => {
    h.sandboxes[0] = { id: 'node-m', name: '@FLOWPAD-VM', node_provider: 'user_machine', node_provider_id: 'node-m' };
    renderHome();

    await userEvent.click(await screen.findByTestId('machine-terminal'));

    expect(h.openNewShell).toHaveBeenCalledTimes(1);
    expect(h.openNewShell.mock.calls[0][0]).toMatchObject({ computeNode: { id: 'node-m' } });
  });

  it('is not offered on a cloud sandbox', async () => {
    renderHome();

    await screen.findByTestId('sandbox-open');
    expect(screen.queryByTestId('machine-terminal')).toBeNull();
  });
});

describe('a sandbox that was never launched', () => {
  beforeEach(() => {
    // Created, never booted: this is what `createSandbox` now leaves behind.
    h.sandboxes[0] = { id: 'node-2', name: 'Sandbox Two' };
  });

  it('offers Launch instead of Open', async () => {
    renderHome();

    expect(await screen.findByTestId('sandbox-launch')).toBeTruthy();
    // Open would be a button that 409s: the hub refuses `open-service` for a
    // node with no provider id ("this machine has not been set up yet").
    expect(screen.queryByTestId('sandbox-open')).toBeNull();
  });

  it('does not open anything when Launch is clicked — it asks first', async () => {
    renderHome();

    await userEvent.click(await screen.findByTestId('sandbox-launch'));

    // Booting is what starts costing money, and auto-login can only be chosen
    // before the box signs anyone in. Both go through the launch dialog.
    expect(h.openSandbox).not.toHaveBeenCalled();
  });

  it('says it is not started rather than probing a machine that does not exist', async () => {
    renderHome();

    expect((await screen.findByTestId('sandbox-not-launched')).textContent).toMatch(/not started/i);
    // "Checking…" would be a probe that is never coming: `ops/status` has no
    // provider id to ask about.
    expect(screen.queryByText(/Checking/)).toBeNull();
  });
});

describe('the login line', () => {
  it('names the signed-in user', async () => {
    h.sandboxes[0].logged_in_user = 'ada@example.com';
    renderHome();

    expect((await screen.findByTestId('sandbox-user')).textContent).toContain('ada@example.com');
    expect(screen.queryByTestId('sandbox-user-none')).toBeNull();
  });

  it('says signed out when there is no user', async () => {
    // `null` covers both "signed out" and "the hub has never looked" — the two
    // are indistinguishable from here and the honest rendering of both is the
    // same. What must NOT happen is rendering `undefined` or an empty string.
    h.sandboxes[0].logged_in_user = null;
    renderHome();

    const none = await screen.findByTestId('sandbox-user-none');
    expect(none.textContent ?? '').toMatch(/signed out/i);
    expect(none.textContent).not.toMatch(/undefined|null/);
    expect(screen.queryByTestId('sandbox-user')).toBeNull();
  });

  it('treats an absent field the same as signed out', async () => {
    delete h.sandboxes[0].logged_in_user;
    renderHome();

    expect(await screen.findByTestId('sandbox-user-none')).toBeTruthy();
  });

  it('flags a box whose auto-login is off', async () => {
    h.sandboxes[0].auto_login = false;
    renderHome();

    expect(await screen.findByTestId('sandbox-auto-login-off')).toBeTruthy();
  });

  it('says nothing about auto-login on an ordinary box', async () => {
    // The default is on; a badge on every card would be noise.
    h.sandboxes[0].auto_login = true;
    renderHome();

    await screen.findByTestId('sandbox-open');
    expect(screen.queryByTestId('sandbox-auto-login-off')).toBeNull();
  });
});

describe('a connected machine that is disconnected', () => {
  // What the hub's `ops/status` answers for an enrolled machine with no live socket.
  beforeEach(() => {
    h.sandboxes[0] = { id: 'node-m', name: '@FLOWPAD-VM', node_provider: 'user_machine', node_provider_id: 'node-m' };
    h.details['node-m'] = {
      status: 'DISCONNECTED',
      status_msg: 'machine is offline — run `flow connect` on it',
      hostname: 'FLOWPAD-VM',
    };
  });

  it('says Disconnected, not Paused', async () => {
    renderHome();

    expect((await screen.findByTestId('sandbox-status-label')).textContent).toBe('Disconnected');
    expect(screen.queryByText('Paused')).toBeNull();
  });

  it('offers Connect instead of Open, Terminal and Upgrade — each of those can only fail', async () => {
    renderHome();

    expect(await screen.findByTestId('machine-connect')).toBeTruthy();
    expect(screen.queryByTestId('sandbox-open')).toBeNull();
    expect(screen.queryByTestId('machine-terminal')).toBeNull();
    expect(screen.queryByTestId('sandbox-upgrade')).toBeNull();
  });

  it('Connect says what to run and on which machine', async () => {
    renderHome();

    await userEvent.click(await screen.findByTestId('machine-connect'));

    expect((await screen.findByTestId('connect-machine-host')).textContent).toBe('FLOWPAD-VM');
    expect(screen.getByTestId('connect-machine-command').textContent).toBe('flow connect');
    expect(h.openSandbox).not.toHaveBeenCalled();
  });

  it('gets Open and Terminal back once it is connected again', async () => {
    h.details['node-m'] = { status: 'READY' };
    renderHome();

    expect(await screen.findByTestId('sandbox-open')).toBeTruthy();
    expect(screen.getByTestId('machine-terminal')).toBeTruthy();
    expect(screen.queryByTestId('machine-connect')).toBeNull();
  });
});

describe('one card per machine inside the desktop app', () => {
  // The app lists its machine twice: its own `@local` card and the node it registered on the hub.
  beforeEach(() => {
    h.sandboxes.length = 0;
    h.sandboxes.push(
      {
        id: 'local-1',
        name: '@local',
        node_provider_type: 'local_machine',
        node_provider_id: 'local-1',
        typeId: { toString: () => 'compute_node-local-1' },
      },
      {
        id: 'node-m',
        name: '@MacBook Pro',
        node_provider: 'user_machine',
        node_provider_id: 'node-m',
        typeId: { toString: () => 'compute_node-node-m' },
        node_config: { remote_control: { on: false, key_count: 1 } },
      },
    );
    h.details['node-m'] = { status: 'DISCONNECTED' };
    h.ownStatus.mockResolvedValue({
      available: true,
      on: false,
      node_typeid: 'compute_node-node-m',
      machine_name: 'MacBook Pro',
    });
    h.listAccessKeys.mockResolvedValue([{ id: 'k1', label: 'iCloud Keychain', code: '3f9ac271', request_id: null }]);
  });

  it('shows the machine once: its own card, named, with the access-key line; the hub node card and its Connect are gone', async () => {
    renderHome();

    expect((await screen.findByTestId('sandbox-access-key-state')).textContent).toBe(
      'Access key set · remote control off',
    );
    const cards = screen.getAllByTestId('sandbox-card');
    expect(cards).toHaveLength(1);
    expect(cards[0].getAttribute('data-node-id')).toBe('local-1');
    expect(screen.getByTestId('sandbox-name').textContent).toBe('MacBook Pro');
    expect(screen.queryByTestId('machine-connect')).toBeNull();
    expect(screen.getByTestId('machine-filter-all').textContent).toContain('(1)');
  });

  it('on the hub, a machine no device was added to keeps its card, its line and Connect a shell', async () => {
    h.hubOnly = true;
    h.sandboxes.shift();
    h.remoteStatus.mockResolvedValue({ open: false, devices_count: 0, device: 'unknown' });
    renderHome();

    expect((await screen.findByTestId('sandbox-access-key-state')).textContent).toBe(
      'Access key set · remote control off',
    );
    expect(screen.getByTestId('sandbox-name').textContent).toBe('@MacBook Pro');
    expect(screen.getByTestId('machine-connect').textContent).toBe('Connect a shell');
    expect(h.ownStatus).not.toHaveBeenCalled();
  });

  it('on the hub, a machine with this phone on its list says Locked and offers Unlock', async () => {
    h.hubOnly = true;
    h.sandboxes.shift();
    h.remoteStatus.mockResolvedValue({ open: false, devices_count: 1, device: 'approved', running: false });
    renderHome();

    expect((await screen.findByTestId('remote-access-line')).textContent).toBe('Remote control · LockedUnlock');
    expect(h.remoteStatus).toHaveBeenCalledWith('compute_node-node-m', 'dev-1');
    expect(screen.queryByTestId('sandbox-access-key-state')).toBeNull();
  });
});

describe("which listed node is a person's own machine", () => {
  it('reads the provider from either field, and falls back to the enrolment stamp when a list names none', async () => {
    const { isUserMachine, isLocalMachine } =
      await vi.importActual<typeof import('@src/hooks/use-sandboxes')>('@src/hooks/use-sandboxes');
    const node = (fields: Record<string, unknown>) => fields as never;

    expect(isUserMachine(node({ node_provider: 'user_machine' }))).toBe(true);
    expect(isUserMachine(node({ node_provider_type: 'user_machine' }))).toBe(true);
    expect(isUserMachine(node({ node_config: { machine_id: 'm-1' } }))).toBe(true);
    expect(isUserMachine(node({ node_provider_type: 'e2b', node_config: { machine_id: 'm-1' } }))).toBe(false);
    expect(isUserMachine(node({ node_provider: 'e2b' }))).toBe(false);
    expect(isUserMachine(node({}))).toBe(false);
    expect(isLocalMachine(node({ node_provider_type: 'local_machine' }))).toBe(true);
    expect(isLocalMachine(node({ node_provider: 'user_machine', name: '@MacBook Pro' }))).toBe(false);
  });
});
