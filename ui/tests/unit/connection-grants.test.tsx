import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterAll, expect, it } from 'vitest';
import { ConnectionKind, ConnectionState, dataContext } from '@sdk';
import { LazyAsset, lazyAssets } from '@sdk/lazy';
import { EnvStatusEnum, EnvVarType } from '@sdk/models/env_var';
import { entityEnvQueryKey } from '@sdk/react/hooks/useEntityEnv';
import { ConnectionsManager } from '@src/components/connections-manager';

const connections = lazyAssets.key(LazyAsset.Connections);
afterAll(() => lazyAssets.client.removeQueries({ queryKey: connections, exact: true }));

it('shows each Drive account’s granted permissions when their configured scopes match', () => {
  const client = new QueryClient({ defaultOptions: { queries: { enabled: false } } });
  const scopes = ['drive.readonly', 'userinfo.email'];
  const google = { name: 'google', ref_name: 'google_credentials', var_type: EnvVarType.OAUTH_PROVIDER_ID };
  client.setQueryData(entityEnvQueryKey(dataContext.userTypeId ?? undefined), {
    values: [{ ...google, var_status: EnvStatusEnum.AVAILABLE, oauth_scopes: scopes }],
  });
  const drive = { provider: 'google', display_name: 'Google', group: 'drive', scopes };
  const held = { kind: ConnectionKind.OAuth, connected: true, state: ConnectionState.Connected };
  lazyAssets.client.setQueryData(connections, [
    { ...drive, ...held, account_key: 'work', granted_scopes: ['drive.readonly'] },
    { ...drive, ...held, account_key: 'home', granted_scopes: ['drive'] },
  ]);

  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ConnectionsManager />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const permissions = (id: string) => screen.getByTestId(`connection-scopes-${id}`).textContent;
  expect([permissions('google'), permissions('google:drive:home')]).toEqual(['drive.readonly', 'drive']);
});
