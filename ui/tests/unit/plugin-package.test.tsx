/**
 * A plugin from the side of the person who uses it: the page it is installed from, what Install agrees to, and its
 * row in the project afterwards.
 */
import '@testing-library/jest-dom/vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Project, type DependencyState, type InstallRequest, type PluginPackage, type PublishedPlugin } from '@sdk';

import { AddAssetDialogRoot } from '@src/components/install/AddAssetDialog';
import { installRequestStore } from '@src/components/install/install-request-store';
import { ProjectDependenciesCard } from '@src/components/project-home/ProjectDependenciesCard';
import { packageSub } from '@src/components/project-plugins/PluginPackage';
import { TooltipProvider } from '@src/components/ui/tooltip';
import { PublishedPluginView } from '@src/components/project-plugins/PublishedPluginView';

const TYPEID = 'agent_plugin-bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const part = (kind: string, name: string, more = {}) => ({
  kind,
  name,
  description: '',
  host: '',
  event: '',
  tool: '',
  agents: [],
  ...more,
});

const PLUGIN = {
  typeid: TYPEID,
  name: 'support-kit',
  version: '1.4.0',
  description: 'Triage tickets.',
  author: 'Alex Stone',
  repo: 'northwind/support-kit',
  branch: 'release',
  released_at: new Date().toISOString(),
  notes: 'New skill: weekly-report.',
  parts: [
    part('skill', 'triage-ticket'),
    part('skill', 'draft-reply'),
    part('mcp', 'helpdesk', { host: 'mcp.northwind.example' }),
    part('hook', 'mask-secrets', { event: 'PreToolUse', tool: 'send_reply', agents: ['claude', 'copilot'] }),
  ],
  asks: ['HELPDESK_KEY'],
  commands: {
    claude: ['claude plugin marketplace add northwind/support-kit', 'claude plugin install support-kit@northwind'],
  },
} as unknown as PublishedPlugin;
const ROW = {
  typeid: TYPEID,
  type: 'agent_plugin',
  name: 'support-kit',
  description: 'Triage tickets.',
  source_project_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
  source_project_name: 'support-kit',
  plugin: PLUGIN,
} as unknown as InstallRequest;

const HERE: PluginPackage = {
  typeid: TYPEID,
  name: 'support-kit',
  version: '1.4.0',
  counts: { skill: 3, mcp: 1, hook: 1 },
  asks: [{ name: 'HELPDESK_KEY', credential: 'credential-cccccccc-cccc-4ccc-8ccc-cccccccccccc', entered: true }],
  runs: ['mask-secrets'],
  runs_on: true,
  newer: '',
  newer_notes: '',
};

const show = (ui: React.ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <TooltipProvider>{ui}</TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );

afterEach(() => {
  cleanup();
  installRequestStore.close();
  vi.restoreAllMocks();
});

describe('the page a plugin is installed from', () => {
  it('says how to get it, what is in it, what it asks for and what runs by itself', async () => {
    vi.spyOn(Project, 'getPublishedAsset').mockResolvedValue(ROW);
    show(
      <>
        <PublishedPluginView typeid={TYPEID} notFound="gone" />
        <AddAssetDialogRoot />
      </>,
    );
    const parts = await screen.findByTestId('discover-plugin-parts');
    for (const words of ['2 skills', '1 MCP server', 'helpdesk, at mcp.northwind.example', 'Your own helpdesk key'])
      expect(parts).toHaveTextContent(words);
    expect(parts).toHaveTextContent('mask-secrets, before send_reply, on Claude Code and Copilot');
    expect(screen.getByTestId('discover-plugin-claude')).toHaveTextContent(
      'claude plugin install support-kit@northwind',
    );
    expect(screen.queryByTestId('discover-plugin-codex')).toBeNull();
    // What Install agrees to is said again before it is pressed.
    await userEvent.click(screen.getByTestId('install-button'));
    const agrees = await screen.findByTestId('add-asset-plugin');
    expect(agrees).toHaveTextContent('It runs by itself: mask-secrets, before send_reply');
    expect(agrees).toHaveTextContent('It asks for your own helpdesk key');
  });

  it('is not a plugin nobody published', async () => {
    vi.spyOn(Project, 'getPublishedAsset').mockRejectedValue(new Error('404'));
    show(<PublishedPluginView typeid={TYPEID} notFound="gone" />);
    expect(await screen.findByText('gone')).toBeInTheDocument();
  });
});

describe('its row in the project', () => {
  const row = (plugin: Partial<PluginPackage>) => {
    const dependency = {
      name: 'support-kit',
      source: 'git+https://github.com/northwind/support-kit#release',
      required: true,
      path: '.',
      state: 'ready',
      local_path: '/w/support-kit',
      plugin: { ...HERE, ...plugin },
    } as DependencyState;
    const project = {
      id: '0f3c2a1b-4d5e-4f60-8a7b-9c0d1e2f3a4c',
      include_dirs: [],
      context_dir_infos: [],
      dependencies: vi.fn(() => Promise.resolve({ dependencies: [dependency], warnings: [], resolving: false })),
      resolveDependencies: vi.fn(() => Promise.resolve([])),
      turnOnPlugin: vi.fn(() => Promise.resolve()),
    };
    show(<ProjectDependenciesCard project={project as unknown as Project} />);
    return project;
  };

  it('asks for the key first, and shows a version instead of an address', async () => {
    row({ asks: [{ ...HERE.asks[0], entered: false }], runs_on: false });
    expect(await screen.findByTestId('plugin-package-key')).toHaveTextContent('Enter your helpdesk key');
    expect(screen.getByTestId('dependency-row')).toHaveTextContent('1.4.0Plugin · 3 skills, 1 MCP server and more');
    expect(screen.getByTestId('dependency-row')).not.toHaveTextContent('git+https');
    expect(screen.queryByTestId('plugin-package-turn-on')).toBeNull();
  });

  it('turns on what runs by itself only when the person says so', async () => {
    const project = row({ runs_on: false });
    expect(await screen.findByTestId('plugin-package-sub')).toHaveTextContent('mask-secrets: off on this computer');
    await userEvent.click(screen.getByTestId('plugin-package-turn-on'));
    await waitFor(() => expect(project.turnOnPlugin).toHaveBeenCalledWith('support-kit'));
  });

  it('updates this plugin and no other package', async () => {
    const project = row({ newer: '1.5.0', newer_notes: 'triage-ticket suggests an owner.\nMore.' });
    expect(await screen.findByTestId('plugin-package-sub')).toHaveTextContent(
      '1.5.0 is out: triage-ticket suggests an owner.',
    );
    await userEvent.click(screen.getByTestId('plugin-package-update'));
    await waitFor(() =>
      expect(project.resolveDependencies).toHaveBeenCalledWith({ update: true, only: 'support-kit' }),
    );
  });

  it('says nothing after the version when a release has no notes', () => {
    expect(packageSub({ ...HERE, newer: '1.5.0' })).toBe('1.5.0 is out');
  });
});
