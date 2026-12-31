import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import * as hubRuntime from '@sdk/utils/hub-runtime';
import { Agent, FSRef, TypeId, type AssetDocument } from '@sdk';
import { AgentProfileEditor } from '@src/components/assets/editor/agent-profile/AgentProfileEditor';
import { TooltipProvider } from '@src/components/ui/tooltip';

vi.mock('@src/components/assets/editor/agent-profile/AgentScheduleSection', () => ({
  AgentScheduleSection: () => null,
}));
vi.mock('@src/components/stream-inbox-view/AttachedChannelsBar', () => ({
  AttachedChannelsBar: () => <div data-testid="attached-channels" />,
  useAttachedChannels: () => ({ rows: [], specFor: () => undefined, offers: [], loading: false }),
}));
// Where it is published, and the publish card, have their own tests.
vi.mock('@src/components/assets/editor/agent-profile/AgentPublished', () => ({
  AgentPublished: () => <div data-testid="agent-published" />,
}));
vi.mock('@src/components/assets/editor/agent-profile/NewDeploymentWizard', () => ({
  NewDeploymentWizard: (on: { onDeploying: () => void; onDeployed: () => void }) => (
    <button data-testid="publish-card" onFocus={on.onDeploying} onClick={() => on.onDeployed()} />
  ),
}));
vi.mock('@src/components/assets/editor/agent-profile/use-agent-places', () => ({
  useAgentPlaces: () => ({ places: [], settled: true, reload: () => Promise.resolve() }),
  isPublicPlace: () => false,
}));
const launcher = vi.hoisted(() => ({ launch: vi.fn() }));
vi.mock('@src/components/agents/use-agent-launcher', () => ({
  useAgentLauncher: () => ({ launch: launcher.launch, busyId: null }),
}));
vi.mock('@src/components/assets/editor/agent-profile/use-agent-mcp-sync', () => ({ useAgentMcpSync: () => undefined }));
// Milkdown needs a real browser; a textarea stands in for the markdown editor.
vi.mock('@src/components/milkdown-editor/MilkdownEditor', () => ({
  MilkdownEditor: ({
    content,
    onChange,
    editorMode,
    toolbarRight,
  }: {
    content: string;
    onChange: (v: string) => void;
    editorMode: string;
    toolbarRight?: React.ReactNode;
  }) => (
    <>
      {toolbarRight}
      <textarea
        aria-label="System prompt"
        value={content}
        disabled={editorMode === 'view'}
        onChange={(e) => onChange(e.target.value)}
      />
    </>
  ),
}));
// The editor's open tab lives in the URL (`?tab=`): a dock whose option a tab press sets.
const url = vi.hoisted(() => ({ options: {} as Record<string, string | null> }));
vi.mock('@src/navigation/useDockNavigation', async () => {
  const { useState } = await import('react');
  type Dock = { options: Record<string, string | null>; withOption: (k: string, v: string | null) => Dock };
  const dock = (options: Dock['options']): Dock => ({ options, withOption: (k, v) => dock({ ...options, [k]: v }) });
  return {
    useDockNavigation: () => {
      const [currentDock, openDock] = useState(() => dock({}));
      url.options = currentDock.options;
      return { navigation: { openDock }, currentDock };
    },
  };
});
vi.mock('@sdk/react/hooks', async (original) => ({
  ...(await original<object>()),
  useProject: () => ({ project: null }),
}));
afterEach(() => {
  vi.useRealTimers();
  cleanup();
  launcher.launch.mockReset();
  vi.restoreAllMocks();
});

function fixture(extraFields: Record<string, unknown> = {}, agentFields: Record<string, unknown> = {}) {
  const agent = new Agent({
    id: '11111111-1111-4111-8111-111111111111',
    name: 'profile',
    title: 'Original',
    enabled: true,
    ...agentFields,
  });
  const mainRef = new FSRef('/selected-copy/agent.md', new TypeId('compute_node', '@local'));
  let stored: AssetDocument = {
    body_ref: mainRef.toJSON(),
    raw_text: '',
    body: 'Original prompt',
    fields: { name: 'profile', title: 'Original', metadata: { owner: 'team' }, ...extraFields },
    body_start_line: 7,
    revision: 'first',
  };
  vi.spyOn(mainRef, 'readDocument').mockImplementation(() => Promise.resolve(stored));
  const update = vi.spyOn(mainRef, 'updateDocument').mockImplementation((patch) => {
    if (patch.expected_revision !== stored.revision)
      return Promise.reject(Object.assign(new Error('stale_document'), { status: 409 }));
    stored = {
      ...stored,
      body: patch.body ?? stored.body,
      fields: { ...stored.fields, ...patch.set_fields },
      revision: 'saved',
    };
    return Promise.resolve(stored);
  });
  const rawWrite = vi.spyOn(mainRef, 'write');
  const entitySave = vi.spyOn(agent, 'save');
  const markEdit = vi.spyOn(agent, 'markEdit').mockImplementation(() => undefined);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <TooltipProvider>
          <AgentProfileEditor agent={agent} mainRef={mainRef} />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return {
    update,
    rawWrite,
    entitySave,
    markEdit,
    externalEdit: () => {
      stored = { ...stored, revision: 'external', body: 'External' };
    },
  };
}

/** The settings are in the menu; a tab press shows its subject. */
const openSettings = async (tab: string) => {
  fireEvent.keyDown(await screen.findByTestId('agent-more-menu'), { key: 'Enter' });
  fireEvent.click(await screen.findByTestId('agent-settings-open'));
  fireEvent.mouseDown(await screen.findByTestId(`agent-tab-${tab}`), { button: 0 });
};

const openInstructions = async () => {
  await openSettings('instructions');
  return screen.findByRole('textbox', { name: 'System prompt' });
};

describe('Agent profile document adapter', () => {
  it('sends one typed occurrence patch and no raw or entity write', async () => {
    const f = fixture();
    const prompt = await openInstructions();
    fireEvent.change(prompt, { target: { value: 'My prompt' } });
    fireEvent.blur(prompt);
    await waitFor(() => expect(f.update).toHaveBeenCalledTimes(1));
    expect(f.update).toHaveBeenCalledWith({ expected_revision: 'first', body: 'My prompt' });
    expect(f.rawWrite).not.toHaveBeenCalled();
    expect(f.entitySave).not.toHaveBeenCalled();
  });
  it('a blur with nothing changed writes nothing and is not an edit', async () => {
    const f = fixture();
    fireEvent.blur(await openInstructions());
    fireEvent.blur(screen.getByRole('textbox', { name: 'Agent title' }));
    await new Promise((r) => setTimeout(r, 50));
    expect(f.update).not.toHaveBeenCalled();
    expect(f.markEdit).not.toHaveBeenCalled();
    fireEvent.change(screen.getByRole('textbox', { name: 'Agent title' }), { target: { value: 'Renamed' } });
    fireEvent.blur(screen.getByRole('textbox', { name: 'Agent title' }));
    await waitFor(() => expect(f.markEdit).toHaveBeenCalledTimes(1));
  });
  it('edits the prompt full screen and saves it once on exit', async () => {
    const f = fixture();
    await openInstructions();
    fireEvent.click(await screen.findByTestId('full-screen-open'));
    // One editor at a time: the inline one gives way to the full-screen one.
    expect(screen.getAllByRole('textbox', { name: 'System prompt' })).toHaveLength(1);
    fireEvent.change(screen.getByRole('textbox', { name: 'System prompt' }), { target: { value: 'Full prompt' } });
    fireEvent.click(screen.getByTestId('full-screen-exit'));
    await waitFor(() => expect(f.update).toHaveBeenCalledTimes(1));
    expect(f.update).toHaveBeenCalledWith({ expected_revision: 'first', body: 'Full prompt' });
    expect(screen.queryByTestId('full-screen-view')).toBeNull();
    expect(screen.getByRole('textbox', { name: 'System prompt' })).toHaveValue('Full prompt');
  });
  it('saves what was typed when another tab is opened, with no blur', async () => {
    const f = fixture();
    fireEvent.change(await openInstructions(), { target: { value: 'My prompt' } });
    fireEvent.mouseDown(screen.getByTestId('agent-tab-advanced'), { button: 0 });
    await waitFor(() => expect(f.update).toHaveBeenCalledWith({ expected_revision: 'first', body: 'My prompt' }));
    await waitFor(() => expect(f.markEdit).toHaveBeenCalledTimes(1));
  });
  it('saves by itself after the typing stops', async () => {
    const f = fixture();
    const prompt = await openInstructions();
    vi.useFakeTimers();
    fireEvent.change(prompt, { target: { value: 'My' } });
    await vi.advanceTimersByTimeAsync(1900);
    fireEvent.change(prompt, { target: { value: 'My prompt' } });
    await vi.advanceTimersByTimeAsync(1900);
    expect(f.update).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(200);
    vi.useRealTimers();
    expect(f.update).toHaveBeenCalledExactlyOnceWith({ expected_revision: 'first', body: 'My prompt' });
    expect(f.markEdit).toHaveBeenCalledTimes(1);
  });
  it('keeps a conflicting field draft and does not retry on another blur', async () => {
    const f = fixture();
    const title = await screen.findByRole('textbox', { name: 'Agent title' });
    fireEvent.change(title, { target: { value: 'My title' } });
    f.externalEdit();
    fireEvent.blur(title);
    await screen.findByText('File changed outside this editor. Your edits are preserved.');
    expect(title).toHaveValue('My title');
    fireEvent.blur(title);
    await waitFor(() => expect(f.update).toHaveBeenCalledTimes(1));
    expect(f.update).toHaveBeenCalledWith({ expected_revision: 'first', set_fields: { title: 'My title' } });
  });
});

describe('Chief of Staff', () => {
  it('writes chief_of_staff to the card and only then offers the staff roster', async () => {
    const f = fixture();
    await openSettings('advanced');
    const toggle = await screen.findByRole('switch', { name: 'Chief of Staff' });
    expect(screen.queryByText('Staff')).toBeNull();
    fireEvent.click(toggle);
    await waitFor(() =>
      expect(f.update).toHaveBeenCalledWith({ expected_revision: 'first', set_fields: { chief_of_staff: true } }),
    );
    await screen.findByText('Staff');
  });
});

describe('Say this first', () => {
  it('is its own field, shown and saved with auto-launch off', async () => {
    const f = fixture({ auto_launch: false, auto_launch_prompt: 'Say hello' });
    await openSettings('advanced');
    const field = await screen.findByRole('textbox', { name: 'Say this first' });
    expect(field).toHaveValue('Say hello');
    fireEvent.change(field, { target: { value: '  Summarize the notes  ' } });
    fireEvent.blur(field);
    await waitFor(() =>
      expect(f.update).toHaveBeenCalledWith({
        expected_revision: 'first',
        set_fields: { auto_launch_prompt: 'Summarize the notes' },
      }),
    );
  });

  it('keeps the lines of a text of several lines', async () => {
    const f = fixture({ auto_launch_prompt: 'First\nSecond' });
    await openSettings('advanced');
    const field = await screen.findByRole('textbox', { name: 'Say this first' });
    expect(field).toHaveValue('First\nSecond');
    fireEvent.change(field, { target: { value: 'First\nSecond\nThird' } });
    fireEvent.blur(field);
    await waitFor(() =>
      expect(f.update).toHaveBeenCalledWith({
        expected_revision: 'first',
        set_fields: { auto_launch_prompt: 'First\nSecond\nThird' },
      }),
    );
  });

  it('stays put when auto-launch is switched, which still writes auto_launch', async () => {
    const f = fixture({ auto_launch: true, auto_launch_prompt: 'Say hello' });
    await openSettings('advanced');
    fireEvent.click(await screen.findByRole('switch', { name: 'Open when the project opens' }));
    await waitFor(() =>
      expect(f.update).toHaveBeenCalledWith({ expected_revision: 'first', set_fields: { auto_launch: false } }),
    );
    expect(screen.getByRole('textbox', { name: 'Say this first' })).toHaveValue('Say hello');
  });
});

describe('Unreadable definition', () => {
  it('shows the error, keeps its fields read-only and still says where it is published', async () => {
    const agent = new Agent({
      id: '11111111-1111-4111-8111-111111111111',
      name: 'profile',
      title: 'Original',
      enabled: true,
    });
    const mainRef = new FSRef('/selected-copy/agent.json', new TypeId('compute_node', '@local'));
    vi.spyOn(mainRef, 'readDocument').mockRejectedValue(new Error('document is not implemented on the hub'));
    vi.spyOn(mainRef, 'exists').mockResolvedValue(true);
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <TooltipProvider>
            <AgentProfileEditor agent={agent} mainRef={mainRef} />
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const alert = await screen.findByTestId('agent-definition-error');
    expect(alert).toHaveTextContent('document is not implemented on the hub');
    // Where it is published needs no definition.
    expect(screen.getByTestId('agent-published')).toBeInTheDocument();
    expect(await openInstructions()).toBeDisabled();
  });
});

describe('Who may publish', () => {
  it('a reader sees only what the agent is', async () => {
    fixture({}, { expand: { roles: ['reader'], allowed_actions: ['agent.read'] } });
    expect(await screen.findByTestId('agent-tab-about')).toHaveAttribute('aria-selected', 'true');
    expect(screen.queryByTestId('agent-deploy')).toBeNull();
    expect(screen.queryByTestId('agent-published')).toBeNull();
    expect(screen.queryByTestId('agent-settings-back')).toBeNull();
  });
  it('an admin publishes like the owner, and lands on where it is published', async () => {
    fixture({}, { expand: { roles: ['admin'], allowed_actions: ['agent.read', 'agent.public_deployments'] } });
    await openSettings('harness');
    fireEvent.click(screen.getByTestId('agent-deploy'));
    expect(screen.getByTestId('agent-deploy')).toBeDisabled();
    expect(url.options.deploy).toBe('1');
    // Publishing: its dialog stays, and a refresh from here opens where it is published, not step one.
    fireEvent.focus(screen.getByTestId('publish-card'));
    expect(url.options.deploy).toBeNull();
    fireEvent.click(screen.getByTestId('publish-card'));
    expect(await screen.findByTestId('agent-published')).toBeInTheDocument();
  });
});

describe('Try it', () => {
  it('opens a session of the agent in its project; with no instructions it says why not', async () => {
    fixture({}, { project_id: '44444444-4444-4444-8444-444444444444' });
    fireEvent.click(await screen.findByTestId('agent-run'));
    expect(launcher.launch).toHaveBeenCalledWith(expect.any(Agent), '44444444-4444-4444-8444-444444444444');
    fireEvent.change(await openInstructions(), { target: { value: ' ' } });
    expect(screen.getByTestId('agent-run')).toBeDisabled();
    expect(screen.getByTestId('agent-run').title).toContain('instructions');
  });

  it('saves what was just typed before the chat opens, and opens none when that is refused', async () => {
    const f = fixture({}, { project_id: '44444444-4444-4444-8444-444444444444' });
    const prompt = await openInstructions();
    fireEvent.change(prompt, { target: { value: 'New prompt' } });
    fireEvent.click(screen.getByTestId('agent-run'));
    await waitFor(() => expect(launcher.launch).toHaveBeenCalledTimes(1));
    expect(f.update).toHaveBeenCalledWith({ expected_revision: 'first', body: 'New prompt' });
    expect(f.update.mock.invocationCallOrder[0]).toBeLessThan(launcher.launch.mock.invocationCallOrder[0]);

    f.externalEdit();
    fireEvent.change(prompt, { target: { value: 'Newer prompt' } });
    fireEvent.click(screen.getByTestId('agent-run'));
    await screen.findByText('File changed outside this editor. Your edits are preserved.');
    expect(launcher.launch).toHaveBeenCalledTimes(1);
  });
});

describe('A reader on the hub', () => {
  it('has a Run action that goes to the agent launch page', async () => {
    vi.spyOn(hubRuntime, 'isHubOnly').mockReturnValue(true);
    const agent = new Agent({
      id: '11111111-1111-4111-8111-111111111111',
      name: 'profile',
      title: 'Original',
      enabled: true,
      expand: { roles: ['reader'], allowed_actions: ['agent.read'] },
    });
    const mainRef = new FSRef('/selected-copy/agent.json', new TypeId('compute_node', '@local'));
    vi.spyOn(mainRef, 'readDocument').mockRejectedValue(new Error('document is not implemented on the hub'));
    const Where = () => <div data-testid="where">{useLocation().pathname + useLocation().search}</div>;
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={['/dock/hub']}>
          <TooltipProvider>
            <Routes>
              <Route path="/dock/hub" element={<AgentProfileEditor agent={agent} mainRef={mainRef} />} />
              <Route path="/launch" element={<Where />} />
            </Routes>
          </TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByTestId('agent-run'));
    expect(await screen.findByTestId('where')).toHaveTextContent(`/launch?agent=${agent.id}`);
  });
});
