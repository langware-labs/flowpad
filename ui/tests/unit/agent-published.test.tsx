/**
 * Where an agent is published, and sharing it from there: a card per cloud deployment, and Share on it -- by name, by
 * codes or by the public link.
 */
import '@testing-library/jest-dom/vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Agent, AgentMode, cloudManager, credentialsService, dataManager, Deployment, Project } from '@sdk';

const nav = vi.hoisted(() => ({ openDock: vi.fn(), rows: [] as unknown[] }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: nav, currentDock: null }),
}));
vi.mock('@src/hooks/entity-hooks', async (original) => ({
  ...(await original<object>()),
  useEntitiesQuery: () => ({ data: nav.rows, refetch: () => Promise.resolve(undefined) }),
}));
vi.mock('@src/components/llm-endpoints/use-llm-endpoints', () => ({
  useLlmEndpoints: () => ({
    endpoints: [
      { id: 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee', name: 'Course', enabled: true, isAllowedAction: () => true },
    ],
    isLoading: false,
  }),
}));
const removeMember = vi.hoisted(() => vi.fn());
vi.mock('@src/hooks/use-members', () => ({
  useMembers: (typeId: { type: string } | null) => ({
    members: (typeId && rosters[typeId.type]) ?? [],
    ready: true,
    removeMember,
    refresh: () => Promise.resolve(),
  }),
}));

import { AgentPublished } from '@src/components/assets/editor/agent-profile/AgentPublished';
import { __resetActivityStoreForTest, handleActivitySnapshot } from '@src/store/activity-store';

const AGENT_ID = '33333333-3333-4333-8333-333333333333';
const PROJECT_ID = '44444444-4444-4444-8444-444444444444';
const CLOUD_ID = '22222222-2222-4222-8222-222222222222';
const OTHER_ID = '55555555-5555-4555-8555-555555555555';
const LINK = `https://app.flowpad.ai/open-pc/${AGENT_ID}`;

const deployment = (mode: AgentMode, state = 'running', local = false) =>
  new Deployment({
    id: local ? '11111111-1111-4111-8111-111111111111' : CLOUD_ID,
    name: local ? 'brief (local)' : 'brief-1',
    parent_type_id: `project-${PROJECT_ID}`,
    main_agent_id: `agent-${AGENT_ID}`,
    agent_mode: mode,
    target: { provider: local ? 'local' : 'e2b', scope: 'machine' },
    status: { sync_state: 'current', provider_state: state },
  } as never);

/** One this computer has changes for. */
const running = (mode: AgentMode) => {
  const behind = deployment(mode);
  behind.source_revision = 'a'.repeat(40);
  const localVersion = vi.spyOn(behind, 'localVersion');
  localVersion.mockResolvedValue({ commit: 'b', newer: 0, uncommitted: 2, unpushed: 0 });
  return { behind, localVersion };
};

let settings: Record<string, unknown> | null;
let calls: [string, Record<string, unknown>][];
let namesRefused: boolean;
let requirements: object[];
/** The visitor stamp, and the rosters of the agent and of its project. */
let stamp: string[];
let rosters: Record<string, object[]>;
beforeEach(() => {
  stamp = ['reader'];
  rosters = {};
  requirements = [
    // Half set, and one asked for by name: both reach the machine all the same.
    { kind: 'credential', name: 'stripe', vars: ['STRIPE_KEY', 'STRIPE_HOOK'] },
    { kind: 'variable', name: 'PLAIN' },
  ];
  settings = null;
  namesRefused = false;
  calls = [];
  vi.spyOn(cloudManager, 'cloudAppUrl', 'get').mockReturnValue('https://app.flowpad.ai');
  vi.spyOn(dataManager, 'callAction').mockImplementation((info) => {
    const action = info.fullActionUrl.split('/').pop() as string;
    const body = (info.bodyParameters ?? {}) as Record<string, unknown>;
    calls.push([action, body]);
    if (action === 'enable_public_deployments') settings = { ...body, allow_visitor_deployment: true };
    if (action === 'disable_public_deployments') settings = { ...settings, allow_visitor_deployment: false };
    if (action === 'rename_public_code' && namesRefused) return Promise.reject(new Error('the hub is offline'));
    if (action === 'add_public_codes')
      return Promise.resolve({ codes: [{ id: 'c1', code: 'ABCD-EFGH', last4: 'EFGH', name: '' }] });
    if (action === 'requirements') return Promise.resolve(requirements);
    if (action === 'visitor' && info.method === 'PUT') stamp = body.roles as string[];
    if (action === 'visitor' && info.method === 'DELETE') stamp = [];
    if (action === 'secrets') return Promise.resolve({ secrets: [{ name: 'OWN_KEY' }] });
    if (action === 'public_deployments') return Promise.resolve({ settings, codes: [], deployments: [] });
    return Promise.resolve({ audience: 'visitor', roles: stamp });
  });
});
afterEach(() => {
  cleanup();
  nav.openDock.mockReset();
  vi.restoreAllMocks();
});

function show(...rows: Deployment[]) {
  nav.rows = rows;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentPublished
        agent={new Agent({ id: AGENT_ID, name: 'brief', project_id: PROJECT_ID } as never)}
        onPublish={() => undefined}
      />
    </QueryClientProvider>,
  );
}
const body = (action: string) => calls.find(([name]) => name === action)?.[1];

describe('Published', () => {
  it('a publish still on its way, after a refresh, is said instead of "Not published yet"', async () => {
    const deploy = { activity_id: 'a', path: 'deploy', subject_entity: `project-${PROJECT_ID}`, children: [] };
    handleActivitySnapshot({ ...deploy, seq: 1, state: 'running' } as never);
    show();
    expect(await screen.findByTestId('agent-publishing')).toBeInTheDocument();
    act(() => handleActivitySnapshot({ ...deploy, seq: 2, state: 'completed' } as never));
    expect(screen.getByTestId('agent-published-empty')).toBeInTheDocument();
    __resetActivityStoreForTest();
  });

  it('a card opens its deployment in the project; this computer is not one', async () => {
    show(deployment(AgentMode.Shared, 'planned'), deployment(AgentMode.Shared, 'running', true));
    const card = await screen.findByTestId('hub-items-card');
    expect(card).toHaveTextContent('brief-1');
    expect(card).toHaveTextContent('Shared');
    // Refused, or with no machine yet: never "Running".
    expect(within(card).getByTestId('item-state')).toHaveTextContent('Starting');
    fireEvent.click(card);
    expect(nav.openDock.mock.calls[0][0]).toMatchObject({
      pointer: `${PROJECT_ID}/project-deployments`,
      options: { deployment: CLOUD_ID },
    });
  });

  it('a machine behind has its own Update, which says that it commits', async () => {
    const { behind } = running(AgentMode.Shared);
    const update = vi.spyOn(behind, 'update').mockResolvedValue({ pending_upgrade: { send_id: 's' } } as never);
    show(behind);
    const button = await screen.findByTestId('item-action-update');
    expect(button.title).toContain('commits and pushes');
    fireEvent.click(button);
    expect(update).toHaveBeenCalledWith({ publish: true, commitChanges: true, now: true });
    await waitFor(() => expect(button).toBeDisabled());
    expect(nav.openDock).not.toHaveBeenCalled();
  });

  it('a private deployment has no one machine to bring, so it offers no Update', async () => {
    const { behind, localVersion } = running(AgentMode.Private);
    show(behind);
    expect(await screen.findByTestId('item-action-share')).toBeInTheDocument();
    expect(screen.queryByTestId('item-action-update')).toBeNull();
    expect(localVersion).not.toHaveBeenCalled();
  });
});

describe('Share a shared deployment', () => {
  /** Everyone enters the one machine: none is made for them, so none is limited or paid for. */
  const noMachineEach = () => {
    for (const id of ['share-max', 'share-cap', 'share-no-source']) expect(screen.queryByTestId(id)).toBeNull();
  };

  it('by codes, saying what whoever comes in can do there', async () => {
    vi.spyOn(Project.prototype, 'secretNames').mockResolvedValue([]);
    vi.spyOn(credentialsService, 'status').mockResolvedValue({ credentials: [] } as never);
    show(deployment(AgentMode.Shared));
    fireEvent.click(await screen.findByTestId('item-action-share'));
    const dialog = await screen.findByTestId('share-deployment-dialog');
    expect(dialog).toHaveTextContent('works on the same machine, and can see and change everything on it');
    await waitFor(() => expect(screen.getByTestId('share-keys-notice')).toHaveTextContent('OWN_KEY'));
    expect(screen.getByTestId('share-people-input')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('share-choose-codes')).toBeEnabled());
    noMachineEach();
    fireEvent.click(screen.getByTestId('share-choose-codes'));
    expect(dialog).toHaveTextContent('Every code opens the same machine.');
    noMachineEach();
    await waitFor(() => expect(screen.getByTestId('share-generate')).toBeEnabled());
    fireEvent.click(screen.getByTestId('share-generate'));
    expect(await screen.findByTestId('share-code')).toHaveTextContent(/#code=ABCD-EFGHCopy$/);
    expect(body('enable_public_deployments')).toEqual({ mode: 'code', deployment_id: CLOUD_ID });
  });

  it('by the public link', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: () => Promise.resolve() } });
    show(deployment(AgentMode.Shared));
    fireEvent.click(await screen.findByTestId('item-action-share'));
    await waitFor(() => expect(screen.getByTestId('share-choose-link')).toBeEnabled());
    fireEvent.click(screen.getByTestId('share-choose-link'));
    expect(screen.getByTestId('share-link')).toHaveValue(LINK);
    noMachineEach();
    await waitFor(() => expect(screen.getByTestId('share-link-copy')).toBeEnabled());
    fireEvent.click(screen.getByTestId('share-link-copy'));
    await waitFor(() => expect(body('enable_public_deployments')).toEqual({ mode: 'link', deployment_id: CLOUD_ID }));
    vi.unstubAllGlobals();
  });

  it("is not offered on the owner's own machine", async () => {
    const own = deployment(AgentMode.Shared);
    own.target.provider = 'user_machine';
    show(own);
    expect(await screen.findByTestId('hub-items-card')).toBeInTheDocument();
    expect(screen.queryByTestId('item-action-share')).toBeNull();
  });

  it('is not offered to someone who may not add people to it', async () => {
    const theirs = deployment(AgentMode.Shared);
    Object.assign(theirs, { expand: { roles: ['runner'], allowed_actions: ['read', 'use'] } });
    show(theirs);
    await screen.findByTestId('hub-items-card');
    expect(screen.queryByTestId('item-action-share')).toBeNull();
  });
});

describe('Shared before it had a deployment to share from', () => {
  it('is said until sharing is turned off in its dialog', async () => {
    settings = { allow_visitor_deployment: true, mode: 'code', deployment_id: null, max_deployments: 3, cap_usd: 2 };
    show();
    fireEvent.click(await screen.findByTestId('agent-shared-manage'));
    fireEvent.click(await screen.findByTestId('agent-autolaunch-allow'));
    await waitFor(() => expect(settings?.allow_visitor_deployment).toBe(false));
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    await waitFor(() => expect(screen.queryByTestId('agent-shared-before')).toBeNull());
  });
});

describe('Shared as an agent, before its deployments were', () => {
  const confirm = async (row: string) => {
    fireEvent.click(await screen.findByTestId(`agent-viewer-remove-${row}`));
    fireEvent.click(await screen.findByRole('button', { name: 'Remove' }));
  };

  it('names who was added to it, not whoever sees it through the project, and takes them out', async () => {
    const roles = ['reader'];
    const team = { user_id: 'u-team', name: 'Teammate', roles };
    rosters = {
      agent: [{ user_id: 'u-noa', name: 'Noa', roles }, team, { user_id: 'u-own', name: 'Owner', roles: ['owner'] }],
      project: [team],
    };
    stamp = [];
    show();
    const list = await screen.findByTestId('agent-viewers');
    expect(
      within(list)
        .getAllByRole('listitem')
        .map((row) => row.textContent),
    ).toEqual(['Noa']);
    await confirm('u-noa');
    await waitFor(() => expect(removeMember).toHaveBeenCalledWith('u-noa'));
  });

  it('closes the link to viewers, and keeps what a deployment shared since opened by the same link', async () => {
    show();
    await screen.findByTestId('agent-viewer-remove-link');
    stamp = ['reader', 'runner'];
    await confirm('link');
    await waitFor(() => expect(screen.queryByTestId('agent-viewers')).toBeNull());
    expect(stamp).toEqual(['runner']);
  });

  it('a link with nothing else on it is closed whole', async () => {
    show();
    await confirm('link');
    await waitFor(() => expect(screen.queryByTestId('agent-viewers')).toBeNull());
    expect(stamp).toEqual([]);
  });
});

describe('Share a private deployment', () => {
  it('names the keys of a credential the agent needs by its name alone', async () => {
    requirements = [{ kind: 'credential', name: 'jira', vars: [] }];
    vi.spyOn(Project.prototype, 'secretNames').mockResolvedValue(['JIRA_TOKEN', 'UNUSED']);
    const jira = { name: 'jira', scope: 'user', vars: [{ env_var: 'JIRA_TOKEN' }] };
    const status = vi.spyOn(credentialsService, 'status').mockResolvedValue({ credentials: [jira] } as never);
    show(deployment(AgentMode.Private));
    fireEvent.click(await screen.findByTestId('item-action-share'));
    await waitFor(() => expect(screen.getByTestId('share-keys-notice')).toHaveTextContent('JIRA_TOKEN, OWN_KEY'));
    cleanup();
    status.mockRejectedValue(new Error('offline'));
    show(deployment(AgentMode.Private));
    fireEvent.click(await screen.findByTestId('item-action-share'));
    await waitFor(() => expect(screen.getByTestId('share-keys-notice')).toHaveTextContent('could not be read'));
  });

  it('says which keys everyone let in can read, before anyone is', async () => {
    vi.spyOn(Project.prototype, 'secretNames').mockResolvedValue(['STRIPE_KEY', 'PLAIN', 'UNUSED']);
    vi.spyOn(credentialsService, 'status').mockResolvedValue({ credentials: [] } as never);
    show(deployment(AgentMode.Private));
    fireEvent.click(await screen.findByTestId('item-action-share'));
    await waitFor(() =>
      expect(screen.getByTestId('share-keys-notice')).toHaveTextContent('STRIPE_KEY, PLAIN, OWN_KEY'),
    );
  });

  it('keys that could not be read are still said to be readable', async () => {
    vi.spyOn(Project.prototype, 'secretNames').mockRejectedValue(new Error('offline'));
    vi.spyOn(credentialsService, 'status').mockResolvedValue({ credentials: [] } as never);
    show(deployment(AgentMode.Private));
    fireEvent.click(await screen.findByTestId('item-action-share'));
    await waitFor(() => expect(screen.getByTestId('share-keys-notice')).toHaveTextContent('could not be read'));
  });

  it('names the hub refuses do not hold the person on the codes: a second Done leaves without them', async () => {
    namesRefused = true;
    show(deployment(AgentMode.Private));
    fireEvent.click(await screen.findByTestId('item-action-share'));
    await waitFor(() => expect(screen.getByTestId('share-choose-codes')).toBeEnabled());
    fireEvent.click(screen.getByTestId('share-choose-codes'));
    await waitFor(() => expect(screen.getByTestId('share-generate')).toBeEnabled());
    fireEvent.click(screen.getByTestId('share-generate'));
    fireEvent.change(await screen.findByTestId('share-code-name'), { target: { value: 'Noa' } });
    fireEvent.click(screen.getByTestId('share-done'));
    expect(await screen.findByTestId('share-error')).toHaveTextContent('Press Done again');
    await waitFor(() => expect(screen.getByTestId('share-done')).toBeEnabled());
    fireEvent.click(screen.getByTestId('share-done'));
    expect(screen.queryByTestId('share-deployment-dialog')).toBeNull();
  });

  it('codes: turned on for this deployment, each a link with the code in its fragment, names kept on Done', async () => {
    show(deployment(AgentMode.Private));
    fireEvent.click(await screen.findByTestId('item-action-share'));
    const codes = await screen.findByTestId('share-choose-codes');
    await waitFor(() => expect(codes).toBeEnabled());
    fireEvent.click(codes);
    await waitFor(() => expect(screen.getByTestId('share-generate')).toBeEnabled());
    fireEvent.click(screen.getByTestId('share-generate'));
    expect(await screen.findByTestId('share-code')).toHaveTextContent(`${LINK.replace('https://', '')}#code=ABCD-EFGH`);
    expect(body('enable_public_deployments')).toMatchObject({ mode: 'code', deployment_id: CLOUD_ID, cap_usd: 2 });
    expect(body('add_public_codes')).toEqual({ count: 3 });
    fireEvent.change(screen.getByTestId('share-code-name'), { target: { value: 'Noa' } });
    fireEvent.click(screen.getByTestId('share-done'));
    await waitFor(() => expect(screen.queryByTestId('share-deployment-dialog')).toBeNull());
    expect(body('rename_public_code')).toEqual({ code_id: 'c1', name: 'Noa' });
  });

  it('the public link is on only once it is copied, and codes made after it leave it on', async () => {
    const written = vi.fn(() => Promise.resolve());
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: written } });
    show(deployment(AgentMode.Private));
    fireEvent.click(await screen.findByTestId('item-action-share'));
    await waitFor(() => expect(screen.getByTestId('share-choose-link')).toBeEnabled());
    fireEvent.click(screen.getByTestId('share-choose-link'));
    expect(screen.getByTestId('share-link')).toHaveValue(LINK);
    await waitFor(() => expect(screen.getByTestId('share-link-copy')).toBeEnabled());
    expect(body('enable_public_deployments')).toBeUndefined();
    fireEvent.click(screen.getByTestId('share-link-copy'));
    await waitFor(() => expect(body('enable_public_deployments')).toMatchObject({ mode: 'link' }));
    await waitFor(() => expect(screen.getByTestId('share-back')).toBeEnabled());
    calls = [];
    fireEvent.click(screen.getByTestId('share-back'));
    fireEvent.click(await screen.findByTestId('share-choose-codes'));
    await waitFor(() => expect(screen.getByTestId('share-generate')).toBeEnabled());
    fireEvent.click(screen.getByTestId('share-generate'));
    await screen.findByTestId('share-code');
    expect(body('enable_public_deployments')).toMatchObject({ mode: 'link' });
    vi.unstubAllGlobals();
  });

  it('shared from another deployment already: says from where; people are still added here, by name', async () => {
    settings = { allow_visitor_deployment: true, mode: 'code', deployment_id: OTHER_ID, max_deployments: 3 };
    vi.spyOn(Deployment, 'getById').mockResolvedValue({ id: OTHER_ID, name: 'brief-0' } as never);
    show(deployment(AgentMode.Private));
    fireEvent.click(await screen.findByTestId('item-action-share'));
    expect(await screen.findByTestId('share-elsewhere')).toHaveTextContent('already shared from brief-0');
    expect(screen.queryByTestId('share-choose-codes')).toBeNull();
    expect(screen.getByTestId('share-people-input')).toBeInTheDocument();
  });
});
