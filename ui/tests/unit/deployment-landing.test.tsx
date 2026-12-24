/**
 * `/deployment/<id>`, where an accepted invitation lands: a private deployment goes straight into the person's own
 * machine, a shared one into their conversation with its agent; whoever the hub refuses gets the generic landing.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentMode, Deployment } from '@sdk';

const talk = vi.hoisted(() => vi.fn<(deploymentId: string, name: string) => Promise<string>>());
vi.mock('@sdk', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@sdk')>()),
  ownDeploymentConversation: talk,
}));

const AGENT = 'agent-cac4b592-3aec-4609-b262-2637123216cc';
const CONVERSATION = '1b9d6bcd-bbfd-4b2d-9b5d-ab8dfbbd4bed';
const ID = 'a74e685c-348b-48fa-87fa-f84f742c7e06';
const URL = 'https://hub.example/open';
let deployment: Deployment;
vi.mock('@src/pages/entry/entry-shell', () => ({
  EntityLandingGate: ({ children }: { children: (e: unknown) => ReactNode }) => <>{children(deployment)}</>,
  EntityLandingView: () => <div data-testid="generic-landing" />,
  EntityNotFound: () => null,
}));
const { default: DeploymentLanding } = await import('@src/pages/entry/DeploymentLanding');

const refusal = (status: number) =>
  Object.assign(new Error('x'), { response: { status, data: { message: `refused ${status}` } } });

const originalLocation = window.location;
let assign: ReturnType<typeof vi.fn>;
let open: ReturnType<typeof vi.fn>;

beforeEach(() => {
  assign = vi.fn();
  Object.defineProperty(window, 'location', { configurable: true, value: { ...originalLocation, assign } });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  talk.mockReset();
  Object.defineProperty(window, 'location', { configurable: true, value: originalLocation });
});

function arrive(agent_mode: AgentMode, answer: () => Promise<string>, main_agent_id: string | null = AGENT) {
  deployment = new Deployment({
    id: ID,
    name: 'Movie Studio',
    agent_mode,
    main_agent_id,
    target: { provider: 'e2b', scope: 'hub' },
    status: { sync_state: 'current' },
  } as never);
  open = vi.fn(answer);
  deployment.openOwnMachine = open as never;
  render(
    <MemoryRouter initialEntries={[`/deployment/${ID}`]}>
      <Routes>
        <Route path="deployment/:deploymentId" element={<DeploymentLanding />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe('DeploymentLanding', () => {
  it('goes straight into the machine of the person who was invited', async () => {
    arrive(AgentMode.Private, () => Promise.resolve(URL));
    expect(screen.getByTestId('deployment-opening')).toHaveTextContent('Opening Movie Studio…');
    await waitFor(() => expect(assign).toHaveBeenCalledWith(URL));
    expect(open).toHaveBeenCalledTimes(1);
  });

  it('goes to the conversation with the agent of a shared deployment, and asks for no machine', async () => {
    talk.mockResolvedValue(CONVERSATION);
    arrive(AgentMode.Shared, () => Promise.resolve(URL));
    expect(screen.getByTestId('deployment-opening')).not.toHaveTextContent('of your own');
    await waitFor(() => expect(assign).toHaveBeenCalledWith(`/dock/hub/conversation/${CONVERSATION}`));
    expect(talk.mock.calls).toEqual([[ID, 'Movie Studio']]);
    expect(open).not.toHaveBeenCalled();
  });

  it('shows the generic landing on a shared deployment that is not theirs to use', async () => {
    talk.mockRejectedValue(refusal(404));
    arrive(AgentMode.Shared, () => Promise.resolve(URL));
    expect(await screen.findByTestId('generic-landing')).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  it('starts no conversation where no agent answers', () => {
    arrive(AgentMode.Shared, () => Promise.resolve(URL), null);
    expect(screen.getByTestId('generic-landing')).toBeInTheDocument();
    expect(talk).not.toHaveBeenCalled();
  });

  it('shows the generic landing to someone who was not invited', async () => {
    arrive(AgentMode.Private, () => Promise.reject(refusal(403)));
    expect(await screen.findByTestId('generic-landing')).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  it('says why it did not open, and tries again on a click', async () => {
    arrive(AgentMode.Private, () => (open.mock.calls.length > 1 ? Promise.resolve(URL) : Promise.reject(refusal(409))));
    expect(await screen.findByTestId('deployment-open-error')).toHaveTextContent('refused 409');
    fireEvent.click(screen.getByTestId('deployment-open-retry'));
    await waitFor(() => expect(assign).toHaveBeenCalledWith(URL));
  });
});
