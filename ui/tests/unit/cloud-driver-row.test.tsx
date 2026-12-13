/** The key menu's cloud rows: one per cloud driver, its sign-in on this computer and Login / Logout. */
import '@testing-library/jest-dom/vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { CloudDriver, credentialsService, type CloudAccessState } from '@sdk';

const gcp = new CloudDriver({ id: '0b5c6a0e-7f0f-4c0e-9a55-0e7f6a1d2c3b', name: 'gcp', title: 'Google Cloud', icon: 'brands.gcp' });
let rows: CloudDriver[] = [gcp];

vi.mock('@src/hooks/entity-hooks', () => ({ useEntitiesQuery: () => ({ data: rows }) }));

import { CloudRows } from '@src/components/footer/SecretManagerChip';

const access = (over: Partial<CloudAccessState>): CloudAccessState => ({
  state: 'signed_out', account: '', can_login: false, can_logout: false, detail: '', ...over,
});

const show = () => {
  vi.spyOn(credentialsService, 'cloudLink').mockResolvedValue({ link: null, default: null, effective: null });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <CloudRows projectId="p-1" />
    </QueryClientProvider>,
  );
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  rows = [gcp];
});

it('a signed-out command line offers Login, and shows who is signed in after it', async () => {
  vi.spyOn(gcp, 'access').mockResolvedValue(access({ can_login: true }));
  const login = vi.spyOn(gcp, 'login').mockResolvedValue(access({ state: 'signed_in', account: 'dana@acme.com', can_logout: true }));
  show();

  fireEvent.click(await screen.findByTestId('cloud-driver-row-gcp-login'));

  expect(await screen.findByTestId('cloud-driver-row-gcp-logout')).toBeInTheDocument();
  expect(login).toHaveBeenCalledOnce();
  const row = screen.getByTestId('cloud-driver-row-gcp');
  expect(row).toHaveTextContent('Google Cloud');
  expect(row).toHaveTextContent('signed in');
  expect(row).toHaveTextContent('dana@acme.com');
  expect(screen.getByTestId('secret-manager-cloud-change')).toHaveTextContent('Link');
});

it('a failed sign-in says why and keeps Login', async () => {
  vi.spyOn(gcp, 'access').mockResolvedValue(access({ can_login: true }));
  vi.spyOn(gcp, 'login').mockResolvedValue(access({ can_login: true, detail: 'the browser page was closed' }));
  show();

  fireEvent.click(await screen.findByTestId('cloud-driver-row-gcp-login'));

  expect(await screen.findByText('the browser page was closed')).toBeInTheDocument();
  expect(screen.getByTestId('cloud-driver-row-gcp-login')).toBeInTheDocument();
});

it('a command line that is not installed has no button, and no driver leaves the link alone', async () => {
  vi.spyOn(gcp, 'access').mockResolvedValue(access({ state: 'not_installed' }));
  show();
  await vi.waitFor(() => expect(screen.getByTestId('cloud-driver-row-gcp')).toHaveTextContent('not installed here'));
  expect(screen.queryByTestId('cloud-driver-row-gcp-login')).toBeNull();

  cleanup();
  rows = [];
  show();
  expect(await screen.findByTestId('secret-manager-row-cloud')).toHaveTextContent('not linked');
});

it('its login can be linked to a browser of this computer', async () => {
  const browsers = [{ id: 'chrome:Profile 2', name: 'Work' }];
  vi.spyOn(gcp, 'access').mockResolvedValue(access({ can_login: true, browsers }));
  const link = vi.spyOn(gcp, 'linkBrowser').mockResolvedValue(access({ can_login: true, browsers, browser: 'chrome:Profile 2' }));
  show();

  const picker = (await screen.findByTestId('cloud-driver-row-gcp-browser')) as HTMLSelectElement;
  expect(picker.value).toBe('');
  fireEvent.change(picker, { target: { value: 'chrome:Profile 2' } });

  await vi.waitFor(() => expect((screen.getByTestId('cloud-driver-row-gcp-browser') as HTMLSelectElement).value).toBe('chrome:Profile 2'));
  expect(link).toHaveBeenCalledWith('chrome:Profile 2');
});
