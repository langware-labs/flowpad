/**
 * Managing a shared agent: it reads `public_deployments` from the hub and shows the saved settings, the open link and
 * each visitor's machine.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// The endpoints this account sees; a test sets them. The tab offers only those it may ALLOCATE from.
const llmEndpoints: { current: unknown[] } = { current: [] };
vi.mock('@src/components/llm-endpoints/use-llm-endpoints', () => ({
  useLlmEndpoints: () => ({ endpoints: llmEndpoints.current }),
}));
const members = vi.hoisted(() => ({ roster: [] as object[] }));
vi.mock('@src/hooks/use-members', () => ({ useMembers: () => ({ members: members.roster }) }));

const { Agent, AgentMode, cloudManager, dataManager, Deployment } = await import('@sdk');
const { AgentAutoLaunchTab } = await import('@src/components/assets/editor/agent-profile/AgentAutoLaunchTab');

const AGENT_ID = '11111111-2222-4333-8444-555555555555';
const HUB = 'https://staging.flowpad.ai';
const PAYLOAD = {
  settings: {
    allow_visitor_deployment: true,
    mode: 'code',
    max_deployments: 3,
    wrong_code_limit_per_hour: 100,
    llm_source: null,
    cap_usd: null,
  },
  codes: [
    {
      id: 'c1',
      last4: 'MJHT',
      name: 'Noa',
      state: 'in_use',
      node_typeid: 'compute_node-1',
      created_at: '',
      last_used_at: null,
    },
    { id: 'c2', last4: 'QQQQ', state: 'revoked', node_typeid: null, created_at: '', last_used_at: null },
    { id: 'c3', last4: 'ZZZZ', name: '', state: 'unused', node_typeid: null, created_at: '', last_used_at: null },
  ],
  deployments: [
    {
      node_typeid: 'compute_node-1',
      name: 'box',
      status: 'PAUSED',
      code_id: 'c1',
      code_last4: 'MJHT',
      created_date: null,
      last_used_at: null,
      it_enabled: true,
      machine_size: 'md',
    },
    {
      node_typeid: 'compute_node-2',
      name: 'box2',
      status: 'READY',
      code_id: null,
      code_last4: null,
      created_date: null,
      last_used_at: null,
    },
  ],
};

let urls: string[];
let bodies: Record<string, unknown>[];
beforeEach(() => {
  urls = [];
  bodies = [];
  vi.spyOn(cloudManager, 'cloudAppUrl', 'get').mockReturnValue(HUB);
  vi.spyOn(dataManager, 'callAction').mockImplementation((info) => {
    urls.push(info.fullActionUrl);
    bodies.push((info.bodyParameters ?? {}) as Record<string, unknown>);
    if (info.fullActionUrl.endsWith('/public_deployments')) return Promise.resolve(PAYLOAD);
    if (info.fullActionUrl.endsWith('/it_sessions')) {
      const body = (info.bodyParameters ?? {}) as { targets: string[]; on: boolean };
      return Promise.resolve({ boxes: [{ node_typeid: body.targets[0], on: body.on }] });
    }
    return Promise.resolve({ audience: 'visitor', roles: ['reader'] });
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const tab = () => <AgentAutoLaunchTab agent={new Agent({ id: AGENT_ID, name: 'q' })} />;

/** Opens a line's ⋯ menu. */
const rowMenu = (row: HTMLElement) => {
  fireEvent.keyDown(within(row).getByTestId('agent-invite-row-more'), { key: 'Enter' });
  return screen.findByRole('menu');
};

describe('AgentAutoLaunchTab', () => {
  afterEach(() => {
    llmEndpoints.current = [];
  });

  it('on a shared deployment: which codes were used, and nothing about machines of their own', async () => {
    const DEPLOYMENT_ID = '22222222-2222-4222-8222-222222222222';
    const [used, , unused] = PAYLOAD.codes;
    const answer = {
      settings: { ...PAYLOAD.settings, deployment_id: DEPLOYMENT_ID },
      codes: [{ ...used, node_typeid: null }, unused],
      deployments: [],
    };
    vi.spyOn(dataManager, 'callAction').mockImplementation((info) => {
      urls.push(info.fullActionUrl);
      bodies.push((info.bodyParameters ?? {}) as Record<string, unknown>);
      return Promise.resolve(
        info.fullActionUrl.endsWith('/public_deployments') ? answer : { audience: 'visitor', roles: ['runner'] },
      );
    });
    const deployment = new Deployment({
      id: DEPLOYMENT_ID,
      name: 'brief-1',
      agent_mode: AgentMode.Shared,
      target: { provider: 'e2b', scope: 'machine' },
      status: { sync_state: 'current', provider_state: 'running' },
    } as never);
    render(<AgentAutoLaunchTab agent={new Agent({ id: AGENT_ID, name: 'q' })} deployment={deployment} />);

    const usedRow = (await screen.findByTestId('agent-invite-used')).closest('li') as HTMLElement;
    expect(screen.getAllByText('Not used yet')).toHaveLength(1);
    expect(screen.getByTestId('agent-invite-count')).toHaveTextContent('2 codes');
    expect(screen.getByTestId('agent-invite-summary')).toHaveTextContent(/^Only with a codeEdit$/);
    expect(screen.getByTestId('agent-autolaunch-consent')).toHaveTextContent('works on the same machine');
    for (const id of ['agent-autolaunch-no-source', 'invite-machine-size']) expect(screen.queryByTestId(id)).toBeNull();

    // Opening it to anyone with the link needs no budget.
    fireEvent.click(screen.getByTestId('agent-invite-edit-settings'));
    expect(screen.queryByTestId('agent-autolaunch-cap')).toBeNull();
    fireEvent.click(screen.getByTestId('agent-autolaunch-mode-link'));
    await waitFor(() => expect(screen.getByTestId('agent-autolaunch-update')).toBeEnabled());
    fireEvent.click(screen.getByTestId('agent-autolaunch-update'));
    await waitFor(() => expect(urls.some((u) => u.endsWith('/enable_public_deployments'))).toBe(true));
    expect(bodies[urls.findIndex((u) => u.endsWith('/enable_public_deployments'))]).toEqual({
      mode: 'link',
      deployment_id: DEPLOYMENT_ID,
      wrong_code_limit_per_hour: 100,
    });

    // A revoke puts out whoever came in with it: the machine itself stays.
    await rowMenu(usedRow);
    fireEvent.click(screen.getByTestId('agent-invite-revoke'));
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('whoever came in with it is out');
  });

  it('offers the endpoints this account may allocate from, not the ones it only reads or administers', async () => {
    llmEndpoints.current = [
      {
        id: 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
        name: 'Begin School budget',
        enabled: true,
        isAllowedAction: (a: string) => a === 'allocate',
      },
      { id: 'bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee', name: 'Read only', enabled: true, isAllowedAction: () => false },
      { id: 'cccccccc-bbbb-4ccc-8ddd-eeeeeeeeeeee', name: 'Switched off', enabled: false, isAllowedAction: () => true },
    ];
    render(tab());
    fireEvent.click(await screen.findByTestId('agent-invite-edit-settings'));
    const picker = screen.getByTestId('agent-autolaunch-source');
    expect(picker).toHaveTextContent('Begin School budget');
    expect(picker).not.toHaveTextContent('Read only');
    expect(picker).not.toHaveTextContent('Switched off');
  });

  it('shows the saved settings and every visitor box', async () => {
    render(tab());

    expect(await screen.findByTestId('agent-autolaunch-allow')).toHaveAttribute('data-state', 'checked');
    expect(screen.getByTestId('agent-autolaunch-consent')).toHaveTextContent(/Git history.*email addresses/);
    expect(screen.getByTestId('agent-autolaunch-link-copy')).toHaveAttribute('title', `${HUB}/open-pc/${AGENT_ID}`);
    // Settings read as one line; the form opens on Edit.
    expect(screen.getByTestId('agent-invite-summary')).toHaveTextContent('Only with a code · up to 3 machines');
    fireEvent.click(screen.getByTestId('agent-invite-edit-settings'));
    expect(screen.getByTestId('agent-autolaunch-mode-code')).toHaveAttribute('data-state', 'checked');
    expect(screen.getByTestId('agent-autolaunch-max')).toHaveValue(3);
    // Saved and shown agree: nothing to save.
    expect(screen.getByTestId('agent-autolaunch-update')).toBeDisabled();
    expect(screen.getByTestId('agent-autolaunch-codes')).toHaveTextContent('New code');
    // Revoked codes are gone; a used code and an unused one each get a line.
    expect(screen.getByTestId('agent-invite-count')).toHaveTextContent('2 codes · 2 machines');
    expect(screen.queryByText('••••QQQQ')).toBeNull();

    const rows = screen.getAllByTestId('agent-autolaunch-deployment');
    expect(rows).toHaveLength(2);
    // Each machine says its code, its size and its state; a row with no size from the hub shows none.
    expect(rows[0]).toHaveTextContent('••••MJHT');
    expect(rows[0]).toHaveTextContent('Medium');
    expect(rows[0]).toHaveTextContent('Paused');
    expect(within(rows[1]).getByTestId('invite-machine-size')).toBeEmptyDOMElement();
    expect(rows[1]).toHaveTextContent('Link visitor');
    expect(rows[1]).toHaveTextContent('Running');
    expect(screen.getAllByTestId('agent-invite-name')[0]).toHaveValue('Noa');
    expect(await rowMenu(rows[0])).toHaveTextContent('Resume');
  });

  it('sharing that could not be read is said, never shown as off', async () => {
    vi.spyOn(dataManager, 'callAction').mockRejectedValue(new Error('offline'));
    render(tab());
    expect(await screen.findByTestId('agent-autolaunch-unread')).toHaveTextContent('Try again');
    expect(screen.queryByTestId('agent-autolaunch-allow')).toBeNull();
  });

  it('cannot be turned on before what visitors already hold is known: the grant is written whole', async () => {
    llmEndpoints.current = [{ id: 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee', enabled: true, isAllowedAction: () => true }];
    let answer: (grant: unknown) => void = () => undefined;
    vi.spyOn(dataManager, 'callAction').mockImplementation((info) =>
      info.fullActionUrl.endsWith('/public_deployments')
        ? Promise.resolve({ settings: null, codes: [], deployments: [] })
        : new Promise((resolve) => (answer = resolve)),
    );
    render(tab());
    expect(await screen.findByTestId('agent-autolaunch-allow')).toBeDisabled();
    answer({ audience: 'visitor', roles: ['reader'] });
    await waitFor(() => expect(screen.getByTestId('agent-autolaunch-allow')).toBeEnabled());
  });

  it('saving keeps the help desk, the API budget and the wrong-code limit it does not show', async () => {
    const kept = {
      wrong_code_limit_per_hour: 7,
      helpdesk_project_id: '44444444-4444-4444-8444-444444444444',
      api_source: 'api_endpoint-55555555-5555-4555-8555-555555555555',
      api_limits: { cost_usd_total: 1 },
    };
    const settings = { ...PAYLOAD.settings, ...kept, llm_source: 'llm_endpoint-a', cap_usd: 2 };
    vi.spyOn(dataManager, 'callAction').mockImplementation((info) => {
      urls.push(info.fullActionUrl);
      bodies.push((info.bodyParameters ?? {}) as Record<string, unknown>);
      return Promise.resolve(
        info.fullActionUrl.endsWith('/public_deployments')
          ? { ...PAYLOAD, settings }
          : { audience: 'visitor', roles: ['runner'] },
      );
    });
    render(tab());
    fireEvent.click(await screen.findByTestId('agent-invite-edit-settings'));
    fireEvent.change(screen.getByTestId('agent-autolaunch-max'), { target: { value: '9' } });
    await waitFor(() => expect(screen.getByTestId('agent-autolaunch-update')).toBeEnabled());
    fireEvent.click(screen.getByTestId('agent-autolaunch-update'));
    await waitFor(() => expect(urls.some((u) => u.endsWith('/enable_public_deployments'))).toBe(true));
    expect(bodies[urls.findIndex((u) => u.endsWith('/enable_public_deployments'))]).toMatchObject({
      ...kept,
      max_deployments: 9,
    });
  });

  it("another deployment's codes are not managed here, even while its sharing is off; people by name are said", async () => {
    const shared = (settings: object, codes = PAYLOAD.codes) => {
      const next = { ...PAYLOAD, codes, deployments: [], settings: { ...PAYLOAD.settings, ...settings } };
      vi.spyOn(dataManager, 'callAction').mockImplementation((info) =>
        Promise.resolve(
          info.fullActionUrl.endsWith('/public_deployments')
            ? next
            : info.fullActionUrl.endsWith('/secrets')
              ? { secrets: [{ name: 'OWN_KEY' }] }
              : { audience: 'visitor', roles: [] },
        ),
      );
    };
    const deployment = new Deployment({
      id: '22222222-2222-4222-8222-222222222222',
      name: 'mine',
      agent_mode: AgentMode.Private,
      target: { provider: 'e2b', scope: 'machine' },
    } as never);
    const here = () => <AgentAutoLaunchTab agent={new Agent({ id: AGENT_ID, name: 'q' })} deployment={deployment} />;
    members.roster = [{ user_id: 'u2', email: 'ozzie@example.com', roles: ['runner'] }];
    const off = { allow_visitor_deployment: false, deployment_id: '66666666-6666-4666-8666-666666666666' };

    shared(off);
    render(here());
    expect(await screen.findByTestId('agent-autolaunch-elsewhere')).toBeInTheDocument();
    expect(screen.queryByTestId('agent-invite-lines')).toBeNull();
    cleanup();

    // Nothing of it is left: sharing can start here, and says who has access without it and which keys they read.
    shared(off, []);
    render(here());
    expect(await screen.findByTestId('agent-autolaunch-allow')).toBeInTheDocument();
    expect(screen.getByTestId('agent-named-people')).toHaveTextContent('1 person was added by name, and keeps access');
    expect(await screen.findByTestId('share-keys-notice')).toHaveTextContent('OWN_KEY');
  });

  it.each([true, false])("on the owner's own machine what is open (%s) is only closed", async (open) => {
    const id = '22222222-2222-4222-8222-222222222222';
    const settings = { ...PAYLOAD.settings, allow_visitor_deployment: open, deployment_id: id };
    vi.spyOn(dataManager, 'callAction').mockImplementation((info) =>
      Promise.resolve(
        info.fullActionUrl.endsWith('/public_deployments')
          ? { settings, codes: PAYLOAD.codes.slice(2), deployments: [] }
          : { audience: 'visitor', roles: ['runner'] },
      ),
    );
    const deployment = new Deployment({
      id,
      name: 'mine',
      agent_mode: AgentMode.Shared,
      target: { provider: 'user_machine', scope: 'machine' },
    } as never);
    render(<AgentAutoLaunchTab agent={new Agent({ id: AGENT_ID, name: 'q' })} deployment={deployment} />);

    expect(await screen.findByTestId('agent-invite-unused')).toBeInTheDocument();
    expect(screen.queryAllByTestId('agent-autolaunch-allow')).toHaveLength(open ? 1 : 0);
    expect(screen.getByTestId('agent-autolaunch-consent')).toHaveTextContent('It is your own machine');
    for (const gone of ['agent-autolaunch-codes', 'agent-invite-edit-settings'])
      expect(screen.queryByTestId(gone)).toBeNull();
  });

  it('an unused code has only Revoke to offer', async () => {
    render(tab());
    const unused = await screen.findByTestId('agent-invite-unused');
    expect(unused).toHaveTextContent('••••ZZZZ');
    expect(unused).toHaveTextContent('Not used yet');
    expect((await rowMenu(unused)).textContent).toBe('Revoke');
  });

  it('renames an invite on blur through rename_public_code', async () => {
    render(tab());
    const [name] = await screen.findAllByTestId('agent-invite-name');
    fireEvent.change(name, { target: { value: 'Amit' } });
    fireEvent.blur(name);
    await waitFor(() => expect(urls.some((u) => u.endsWith('/rename_public_code'))).toBe(true));
    expect(bodies[urls.findIndex((u) => u.endsWith('/rename_public_code'))]).toEqual({ code_id: 'c1', name: 'Amit' });
  });

  it("a machine's menu says whether it takes IT messages, and one click flips it", async () => {
    render(tab());
    const rows = await screen.findAllByTestId('agent-autolaunch-deployment');
    fireEvent.keyDown(screen.getByTestId('agent-invite-more'), { key: 'Enter' });
    expect(await screen.findByTestId('it-message-send-open')).toHaveTextContent('Send IT message');
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('menu')).toBeNull());

    const itItem = async (row: HTMLElement) => within(await rowMenu(row)).getByTestId('it-sessions-state');

    const enabled = await itItem(rows[0]);
    expect(enabled).toHaveTextContent('IT messages: on'); // reported by the hub on first load
    fireEvent.click(enabled);
    await waitFor(() => expect(bodies.at(-1)).toEqual({ targets: ['compute_node-1'], on: false }));
    expect(urls.at(-1)).toMatch(new RegExp(`/agent/${AGENT_ID}/it_sessions$`));
    await waitFor(() => expect(screen.queryByRole('menu')).toBeNull());
    expect(await itItem(rows[0])).toHaveAttribute('data-it-enabled', 'false');
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('menu')).toBeNull());

    const unknown = await itItem(rows[1]);
    expect(unknown).toHaveAttribute('data-it-enabled', 'unknown'); // the hub never saw it: a click enables it
    fireEvent.click(unknown);
    await waitFor(() => expect(bodies.at(-1)).toEqual({ targets: ['compute_node-2'], on: true }));
  });
});
