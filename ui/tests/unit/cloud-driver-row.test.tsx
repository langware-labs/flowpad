/** A cloud account's row: who is signed in on this computer, and the project, the browser and Sign out behind ⋯. */
import '@testing-library/jest-dom/vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import {
  CLOUD_DRIVER_CHANGED_TAG,
  CloudDriver,
  credentialsService,
  type CloudAccessState,
  type CloudLink,
  type SecretManagerInfo,
} from '@sdk';
import { EventBus } from '@sdk/tags/EventBus';

const gcp = new CloudDriver({
  id: '0b5c6a0e-7f0f-4c0e-9a55-0e7f6a1d2c3b', name: 'gcp', title: 'Google Cloud', icon: 'brands.gcp',
  console_url: 'https://console.example/home?project={project}',
  // Its manifest, as every row carries it: a field must not take the place of a method.
  login: { darwin: 'gcloud auth login' }, logout: 'gcloud auth revoke', status: 'gcloud auth print-access-token', account: 'gcloud config get account',
});
let drivers: CloudDriver[] = [gcp];
vi.mock('@src/hooks/entity-hooks', () => ({ useEntitiesQuery: () => ({ data: drivers }) }));
const external = vi.hoisted(() => ({ openExternal: vi.fn() }));
vi.mock('@src/lib/open-external', () => external);

import { ProjectCloudProjectCard } from '@src/components/project-home/ProjectCloudProjectCard';
import { CloudAccountRow } from '@src/components/credentials/CloudAccountRow';

const access = (over: Partial<CloudAccessState>): CloudAccessState => ({
  state: 'signed_out', account: '', can_login: false, can_logout: false, detail: '', waiting: false, failed: false, ...over,
});
const OUT = access({ can_login: true });
const IN = access({ state: 'signed_in', account: 'dana@acme.com', can_logout: true });

const show = (what: 'row' | 'card' = 'row', link: CloudLink | null = null) => {
  vi.spyOn(credentialsService, 'cloudLink').mockResolvedValue({ link, default: null, effective: link });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      {what === 'row' ? <CloudAccountRow projectId="p-1" driver={gcp} /> : <ProjectCloudProjectCard project={{ id: 'p-1' } as never} />}
    </QueryClientProvider>,
  );
};
const row = () => screen.getByTestId('cloud-driver-row-gcp');
const state = (is: string) => waitFor(() => expect(row()).toHaveAttribute('data-state', is));
const more = () => fireEvent.keyDown(screen.getByTestId('cloud-driver-row-gcp-more'), { key: 'Enter' });

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  drivers = [gcp];
});

it('Sign in asks in the browser and then says who is signed in; Sign out is in ⋯', async () => {
  vi.spyOn(gcp, 'access').mockResolvedValue(OUT);
  let finish: (now: CloudAccessState) => void = () => {};
  vi.spyOn(gcp, 'signIn').mockReturnValue(new Promise((done) => (finish = done)));
  const logout = vi.spyOn(gcp, 'signOut').mockResolvedValue(OUT);
  show();

  fireEvent.click(await screen.findByTestId('cloud-driver-row-gcp-open'));
  expect(row()).toHaveTextContent('Finish in your browser');
  act(() => finish(IN));
  await state('open');
  expect(row()).toHaveTextContent('Google Cloud· dana@acme.comSigned in');
  expect(screen.queryByTestId('cloud-driver-row-gcp-open')).toBeNull();

  more();
  fireEvent.click(await screen.findByTestId('cloud-driver-row-gcp-logout'));
  await state('shut');
  expect(logout).toHaveBeenCalledOnce();
});

it('a sign-in that another window started can be cancelled here', async () => {
  vi.spyOn(gcp, 'access').mockResolvedValue(access({ can_login: true, waiting: true }));
  const cancel = vi.spyOn(gcp, 'cancel').mockResolvedValue(OUT);
  show();
  fireEvent.click(await screen.findByTestId('cloud-driver-row-gcp-cancel'));
  await state('shut');
  expect(cancel).toHaveBeenCalledOnce();
});

it('a failed sign-in says why and is offered again', async () => {
  vi.spyOn(gcp, 'access').mockResolvedValue(OUT);
  vi.spyOn(gcp, 'signIn').mockResolvedValue(access({ can_login: true, failed: true, detail: 'the browser page was closed' }));
  show();
  fireEvent.click(await screen.findByTestId('cloud-driver-row-gcp-open'));
  expect(await screen.findByText('the browser page was closed')).toBeInTheDocument();
  expect(screen.getByTestId('cloud-driver-row-gcp-open')).toHaveTextContent('Try again');
});

it('a missing command line is installed from the row', async () => {
  const asked = vi.spyOn(gcp, 'access').mockResolvedValue(access({ state: 'not_installed' }));
  vi.spyOn(credentialsService, 'listManagers').mockResolvedValue([{ name: 'gcp', cloud_provider: 'gcp' }] as SecretManagerInfo[]);
  const install = vi.spyOn(credentialsService, 'installManager').mockResolvedValue({ ok: true, detail: '' });
  show();
  fireEvent.click(await screen.findByTestId('cloud-driver-row-gcp-install'));
  asked.mockResolvedValue(OUT);
  await state('shut');
  expect(install).toHaveBeenCalledWith('gcp');
});

it.each([
  ['another window signed in', () => void EventBus.emit(CLOUD_DRIVER_CHANGED_TAG, 'cloud_driver:gcp', {}), [true, expect.any(AbortSignal)]],
  ['back from a sign-in in a terminal', () => void window.dispatchEvent(new Event('focus')), []],
])('a sign-in made elsewhere shows: %s', async (_why, happens, how) => {
  const asked = vi.spyOn(gcp, 'access').mockResolvedValue(OUT);
  show();
  await state('shut');
  asked.mockResolvedValue(IN);
  act(happens);
  await state('open');
  expect(asked).toHaveBeenLastCalledWith(...how); // told by the backend, it reads what is known: no `gcloud` per window
});

it('the browser it signs in with is picked by name, the computer’s own first', async () => {
  const browsers = [{ id: 'chrome:Profile 2', name: 'Work' }];
  vi.spyOn(gcp, 'access').mockResolvedValue({ ...OUT, browsers, default_browser: 'Google Chrome' });
  const link = vi.spyOn(gcp, 'linkBrowser').mockResolvedValue({ ...OUT, browsers, browser: 'chrome:Profile 2' });
  show();
  await state('shut');
  more();
  const entry = await screen.findByTestId('cloud-driver-row-gcp-browser');
  expect(entry).toHaveTextContent('Sign in withGoogle Chrome');
  fireEvent.keyDown(entry, { key: 'ArrowRight' });
  expect(await screen.findByTestId('cloud-driver-row-gcp-browser-default')).toHaveAttribute('aria-checked', 'true');
  fireEvent.click(screen.getByTestId('cloud-driver-row-gcp-browser-chrome:Profile 2'));
  expect(link).toHaveBeenCalledWith('chrome:Profile 2');
});

it('the project’s page shows its cloud project, picked in ⋯ and kept for new projects unless told not to', async () => {
  const asked = vi.spyOn(gcp, 'access').mockResolvedValue(IN);
  vi.spyOn(credentialsService, 'cloudProjects').mockResolvedValue({
    choices: ['acme-prod', 'acme-dev'].map((v) => ({ value: v, label: v, detail: '' })),
  } as never);
  const save = vi.spyOn(credentialsService, 'setCloudLink').mockImplementation((_p, link) => Promise.resolve({ link, default: null, effective: link }));
  show('card', { provider: 'gcp', project_id: 'acme-prod' });
  await state('open');
  await waitFor(() => expect(row()).toHaveTextContent('Google Cloud· acme-prodSigned in'));

  more();
  fireEvent.click(await screen.findByTestId('cloud-driver-row-gcp-open-page'));
  expect(external.openExternal).toHaveBeenCalledWith('https://console.example/home?project=acme-prod');

  more();
  fireEvent.keyDown(await screen.findByTestId('cloud-driver-row-gcp-project'), { key: 'ArrowRight' });
  fireEvent.click(await screen.findByTestId('cloud-driver-row-gcp-project-as-default'));
  fireEvent.click(screen.getByTestId('cloud-driver-row-gcp-project-acme-dev'));
  await waitFor(() => expect(row()).toHaveTextContent('acme-dev'));
  expect(save).toHaveBeenCalledWith('p-1', { provider: 'gcp', project_id: 'acme-dev' }, false);

  cleanup();
  asked.mockResolvedValue(OUT);
  show('card');
  await state('shut');
  expect(row()).toHaveTextContent('no project');
  more();
  expect(await screen.findByTestId('cloud-driver-row-gcp-project')).toHaveAttribute('title', 'Sign in first');
});

it('no cloud driver here: the card says so', () => {
  drivers = [];
  show('card');
  expect(screen.getByTestId('project-cloud-none')).toBeInTheDocument();
});
