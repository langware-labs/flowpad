/**
 * The Environment tab's env files: one line of chips, each named by whose file it is, and a `…`
 * with the list behind it — each file by name, owner and full path — where the project's declared
 * files are added and removed.
 */
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { CredentialScopeFile, CredentialsStatus, Project } from '@sdk';

const h = vi.hoisted(() => ({ openMachinePath: vi.fn(), refresh: vi.fn() }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openMachinePath: h.openMachinePath } }),
}));
vi.mock('@src/components/credentials/use-credentials', () => ({ useRefreshCredentials: () => h.refresh }));

import { EnvFilesLine, envFileLabel, envFileList } from '@src/components/credentials-view/EnvFilesChip';
import { envFileOwner, envFilesOf, type EnvFileEntry } from '@src/components/credentials-view/credential-rows';

const file = (over: Partial<CredentialScopeFile> & Pick<CredentialScopeFile, 'scope' | 'path'>): CredentialScopeFile => ({
  project_id: over.scope === 'project' ? 'p1' : null,
  environment: 'development',
  exists: true,
  blocked: false,
  block_code: null,
  block_reason: null,
  detected: [],
  ...over,
});

const status = (files: CredentialScopeFile[], environment = 'development'): CredentialsStatus =>
  ({ project_id: 'p1', environment, vault_enabled: true, credentials: [], files }) as unknown as CredentialsStatus;

const HOME = file({ scope: 'user', path: '/h/.env.local' });
const ROOT = file({ scope: 'project', path: '/p/.env.local' });
const BACKEND = { path: '/p/backend/.env', extra_path: 'backend/.env', exists: false, detected: [] };
const ROOT_WITH_BACKEND = { ...ROOT, fallbacks: [BACKEND] };

beforeEach(() => vi.clearAllMocks());
afterEach(() => cleanup());

describe('envFileList', () => {
  it('puts the project files first, the home folder last, and keeps a missing declared file removable', () => {
    const list = envFileList(status([HOME, ROOT_WITH_BACKEND]));

    expect(list.map(envFileLabel)).toEqual(['.env.local', 'backend/.env', '~/.env.local']);
  });

  it("tells a named instance's own file from the home file it falls back to, which no project declared", () => {
    const own = file({
      scope: 'user',
      path: '/h/.flow/instances/dev-1/home/.env.local',
      fallbacks: [{ path: '/h/.env.local', extra_path: '', exists: true, detected: [] }],
    });
    const list = envFileList(status([own]));

    expect(list.map((e) => [envFileLabel(e), e.path, e.extraPath])).toEqual([
      ['.env.local', '/h/.flow/instances/dev-1/home/.env.local', null],
      ['~/.env.local', '/h/.env.local', null],
    ]);
  });

  it('leaves out a scope file that does not exist', () => {
    expect(envFileList(status([file({ scope: 'project', path: '/p/.env.local', exists: false })]))).toEqual([]);
  });

  it('names a named environment by its own file', () => {
    const [entry] = envFilesOf(file({ scope: 'project', path: '/p/.env.staging.local', environment: 'staging' }));
    expect(envFileLabel(entry)).toBe('.env.staging.local');
  });
});

describe('EnvFilesLine', () => {
  const owner = (entry: EnvFileEntry) => envFileOwner(entry, 'storefront', 'Me');
  const line = (files: CredentialScopeFile[], project?: Project, environment?: string) =>
    render(<EnvFilesLine status={status(files, environment)} project={project} owner={owner} />);
  const all = () => userEvent.click(screen.getByTestId('credentials-env-files-all'));

  it('is one chip per file, named by whose it is, and a chip opens its file', async () => {
    line([HOME, ROOT_WITH_BACKEND]);

    const chips = screen.getByTestId('credentials-env-files');
    // Every file has its chip, and nothing can be added without a project: no `…`.
    expect(chips.textContent).toBe('Env files:storefrontstorefront · backend/.envMe');
    expect(screen.queryByTestId('credentials-env-files-all')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Me' }));
    expect(h.openMachinePath).toHaveBeenCalledWith('/h/.env.local', expect.anything());
    expect(screen.getByRole('button', { name: 'storefront · backend/.env' }).hasAttribute('disabled')).toBe(true);
  });

  it('lists each file by name, owner and full path behind …, and opens the one clicked', async () => {
    // The chips do not fit the line.
    const width = vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockReturnValue(500);
    line([HOME, ROOT]);
    width.mockRestore();

    expect(screen.getByTestId('credentials-env-files-all').textContent).toBe('…');
    await all();
    const user = screen.getByTestId('credentials-env-file-user');
    expect(user.textContent).toBe('~/.env.localMe/h/.env.local');
    expect(screen.getByTestId('credentials-env-file-project').textContent).toContain('storefront');

    await userEvent.click(user);
    expect(h.openMachinePath).toHaveBeenCalledWith('/h/.env.local', expect.anything());
  });

  it('adds and removes a project-declared file through the project', async () => {
    const setEnvFiles = vi.fn().mockResolvedValue({ env_files: [] });
    line([ROOT_WITH_BACKEND], { setEnvFiles } as unknown as Project);

    await all();
    await userEvent.type(screen.getByTestId('credentials-env-file-add-input'), 'web/.env{Enter}');
    expect(setEnvFiles).toHaveBeenLastCalledWith(['backend/.env', 'web/.env']);

    await userEvent.click(screen.getByTestId('credentials-env-file-remove-backend/.env'));
    expect(setEnvFiles).toHaveBeenLastCalledWith([]);
    expect(h.refresh).toHaveBeenCalledTimes(2);
  });

  it('offers no adding for a named environment — it never reads declared files', async () => {
    line([ROOT, HOME], {} as Project, 'staging');

    expect(screen.queryByTestId('credentials-env-files-all')).toBeNull();
  });
});
