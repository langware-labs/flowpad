import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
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
vi.mock('@src/components/assets/editor/agent-profile/AgentPlacesColumn', () => ({
  AgentPlacesColumn: () => <div data-testid="agent-places" />,
}));
vi.mock('@src/components/assets/editor/agent-profile/use-agent-places', () => ({
  useAgentPlaces: () => ({ places: [], settled: true, reload: () => Promise.resolve() }),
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
vi.mock('@src/navigation/useDockNavigation', async () => {
  const { useState } = await import('react');
  type Dock = { options: Record<string, string | null>; withOption: (k: string, v: string | null) => Dock };
  const dock = (options: Dock['options']): Dock => ({ options, withOption: (k, v) => dock({ ...options, [k]: v }) });
  return {
    useDockNavigation: () => {
      const [currentDock, openDock] = useState(() => dock({}));
      return { navigation: { openDock }, currentDock };
    },
  };
});
vi.mock('@sdk/react/hooks', async (original) => ({
  ...(await original<object>()),
  useProject: () => ({ project: null }),
}));
afterEach(() => {
  cleanup();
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
    <MemoryRouter>
      <TooltipProvider>
        <AgentProfileEditor agent={agent} mainRef={mainRef} />
      </TooltipProvider>
    </MemoryRouter>,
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

const openInstructions = async () =>
  fireEvent.mouseDown(await screen.findByTestId('agent-tab-instructions'), { button: 0 });

describe('Agent profile document adapter', () => {
  it('sends one typed occurrence patch and no raw or entity write', async () => {
    const f = fixture();
    await openInstructions();
    const prompt = await screen.findByRole('textbox', { name: 'System prompt' });
    fireEvent.change(prompt, { target: { value: 'My prompt' } });
    fireEvent.blur(prompt);
    await waitFor(() => expect(f.update).toHaveBeenCalledTimes(1));
    expect(f.update).toHaveBeenCalledWith({ expected_revision: 'first', body: 'My prompt' });
    expect(f.rawWrite).not.toHaveBeenCalled();
    expect(f.entitySave).not.toHaveBeenCalled();
  });
  it('a blur with nothing changed writes nothing and is not an edit', async () => {
    const f = fixture();
    await openInstructions();
    fireEvent.blur(await screen.findByRole('textbox', { name: 'System prompt' }));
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

describe('Chief of Staff checkbox', () => {
  it('writes chief_of_staff to the card and only then offers the staff roster', async () => {
    const f = fixture();
    const toggle = await screen.findByRole('switch', { name: 'Chief of Staff' });
    expect(screen.queryByText(/Staff \(sub-agents/)).toBeNull();
    fireEvent.click(toggle);
    await waitFor(() =>
      expect(f.update).toHaveBeenCalledWith({ expected_revision: 'first', set_fields: { chief_of_staff: true } }),
    );
    await screen.findByText(/Staff \(sub-agents/);
  });
});

describe('Auto prompt', () => {
  it('is its own field, shown and saved with auto-launch off', async () => {
    const f = fixture({ auto_launch: false, auto_launch_prompt: 'Say hello' });
    const field = await screen.findByRole('textbox', { name: 'Auto prompt' });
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

  it('stays put when auto-launch is switched, which still writes auto_launch', async () => {
    const f = fixture({ auto_launch: true, auto_launch_prompt: 'Say hello' });
    await screen.findByRole('textbox', { name: 'Auto prompt' });
    expect(screen.getAllByRole('textbox', { name: 'Auto prompt' })).toHaveLength(1);
    // The once-per-project rule is always explained under the switch.
    expect(screen.getByText(/Once per project, the first time it is opened/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('switch', { name: 'Auto-launch on project open' }));
    await waitFor(() =>
      expect(f.update).toHaveBeenCalledWith({ expected_revision: 'first', set_fields: { auto_launch: false } }),
    );
    expect(screen.getAllByRole('textbox', { name: 'Auto prompt' })).toHaveLength(1);
    expect(screen.getByRole('textbox', { name: 'Auto prompt' })).toHaveValue('Say hello');
  });
});

describe('Unreadable definition', () => {
  it('shows the error in the definition column and still renders the deployments and More', async () => {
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
      <MemoryRouter>
        <TooltipProvider>
          <AgentProfileEditor agent={agent} mainRef={mainRef} />
        </TooltipProvider>
      </MemoryRouter>,
    );
    const alert = await screen.findByTestId('agent-definition-error');
    expect(alert).toHaveTextContent('document is not implemented on the hub');
    // The header carries the agent's channels line (the stream inbox header's bar), definition or not.
    expect(screen.getByTestId('agent-header-channels')).toContainElement(screen.getByTestId('attached-channels'));
    expect(screen.getByTestId('agent-more')).toBeInTheDocument();
    await openInstructions();
    expect(screen.getByRole('textbox', { name: 'System prompt' })).toBeDisabled();
    // Deployments sit on their own tab and stay reachable with no definition.
    fireEvent.mouseDown(screen.getByTestId('agent-tab-deployments'));
    expect(await screen.findByTestId('agent-places')).toBeInTheDocument();
  });
});

describe('Who sees deployments', () => {
  it('a reader sees no New deployment, no Deployments tab and no Deploy', async () => {
    fixture({}, { expand: { roles: ['reader'], allowed_actions: ['agent.read'] } });
    await screen.findByTestId('agent-tab-summary');
    expect(screen.queryByTestId('agent-new-deployment')).toBeNull();
    expect(screen.queryByTestId('agent-tab-deployments')).toBeNull();
    expect(screen.queryByTestId('agent-summary-deployments')).toBeNull();
  });
  it('an admin deploys like the owner', async () => {
    fixture({}, { expand: { roles: ['admin'], allowed_actions: ['agent.read', 'agent.public_deployments'] } });
    expect(await screen.findByTestId('agent-new-deployment')).toBeInTheDocument();
    expect(screen.getByTestId('agent-tab-deployments')).toBeInTheDocument();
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
      <MemoryRouter initialEntries={['/dock/hub']}>
        <TooltipProvider>
          <Routes>
            <Route path="/dock/hub" element={<AgentProfileEditor agent={agent} mainRef={mainRef} />} />
            <Route path="/launch" element={<Where />} />
          </Routes>
        </TooltipProvider>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByTestId('agent-run'));
    expect(await screen.findByTestId('where')).toHaveTextContent(`/launch?agent=${agent.id}`);
  });
});
