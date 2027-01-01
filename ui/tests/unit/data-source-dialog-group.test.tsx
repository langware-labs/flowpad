/**
 * A driver group is ONE choice for a person ("WhatsApp") with several ways to it. The picker shows one
 * tile for the group; its setup phase shows a card per member, each its live `profile()` (never
 * hardcoded here) — a member not available on this hub cannot be picked — and the chosen way is
 * connected with one button named for the group.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Agent, DataDriver, DataSource, FieldType, TypeId } from '@sdk';

const hoisted = vi.hoisted(() => ({ specs: [] as unknown[] }));
vi.mock('@src/components/data-sources/use-source-specs', async (original) => ({
  ...(await original<typeof import('@src/components/data-sources/use-source-specs')>()),
  useSourceSpecs: () => ({
    specs: hoisted.specs,
    specFor: (name: string) => (hoisted.specs as { name: string }[]).find((s) => s.name === name),
  }),
}));
vi.mock('@src/hooks/use-cloud-login-gate', () => ({ useCloudLoginGate: () => () => Promise.resolve({ ok: true }) }));
vi.mock('@src/notifications', () => ({
  notify: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() },
}));
vi.mock('@src/components/quick-create/QuickCreatePanel', () => ({
  TILE_TIP_DELAY: 0,
  TileSection: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  DesktopTile: ({ label, onClick, ...rest }: { label: string; onClick: () => void }) => (
    <button type="button" onClick={onClick} {...rest}>
      {label}
    </button>
  ),
}));

import { DataSourceDialog } from '@src/components/data-sources/DataSourceDialog';
import { sourceChoices } from '@src/components/data-sources/use-source-specs';
import { TooltipProvider } from '@src/components/ui/tooltip';

const AGENT_ID = '33333333-3333-4333-8333-333333333333';
const WIZARD = [{ stage: 'connect', label: 'Connect', wizard: 'x-connect' }];

function spec(fields: Partial<DataDriver> & { name: string }) {
  return new DataDriver({ title: fields.name, sends: true, ...fields } as never);
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function open() {
  render(
    <TooltipProvider>
      <DataSourceDialog open onOpenChange={vi.fn()} owner={new TypeId(Agent.type, AGENT_ID)} />
    </TooltipProvider>,
  );
}

describe('a driver group', () => {
  const ours = spec({
    name: 'ours',
    title: 'Ours — no setup',
    group: 'Chat',
    group_order: 0,
    group_icon_name: 'WhatsApp',
    icon_name: 'Flowpad',
    default_name: 'Our chat agent',
    setup_wizards: WIZARD,
  } as never);
  const own = spec({
    name: 'own',
    title: 'Your own bot',
    group: 'Chat',
    group_order: 1,
    group_icon_name: 'WhatsApp',
    icon_name: 'WhatsApp',
    setup_wizards: WIZARD,
  } as never);
  hoisted.specs = [own, ours, spec({ name: 'slack', title: 'Slack' })];

  it('is one tile whose phase shows each way as its live card, connected with one button', async () => {
    vi.spyOn(DataDriver.prototype, 'profile').mockImplementation(function (this: DataDriver) {
      return Promise.resolve(this.name === 'ours' ? { available: true, name: 'Flow', number: '+1 555 0100' } : {});
    });
    open();

    expect(screen.getByTestId('provider-group-Chat')).toBeInTheDocument();
    expect(screen.queryByTestId('provider-ours')).toBeNull();
    expect(screen.queryByTestId('provider-own')).toBeNull();

    fireEvent.click(screen.getByTestId('provider-group-Chat'));
    const cards = screen.getAllByTestId(/^group-member-(ours|own)$/);
    expect(cards.map((c) => c.dataset.testid)).toEqual(['group-member-ours', 'group-member-own']);
    await waitFor(() => expect(screen.getByTestId('group-member-number-ours')).toHaveTextContent('Flow · +1 555 0100'));

    // The way OURS is the group's glyph badged with its own; your own bot's is the plain group glyph.
    expect(screen.getByTestId('group-member-icon-ours')).toBeInTheDocument();
    expect(screen.queryByTestId('group-member-icon-own')).toBeNull();

    fireEvent.click(screen.getByTestId('group-member-ours'));
    expect(screen.getByLabelText(/Data source name/)).toHaveValue('Our chat agent');
    expect(screen.getByRole('button', { name: 'Connect Chat' })).toBeInTheDocument();
  });

  it('walks in steps: each step replaces the last, and an earlier crumb goes back to it', () => {
    vi.spyOn(DataDriver.prototype, 'profile').mockResolvedValue({});
    open();
    const crumbs = () => screen.getByTestId('step-crumbs').textContent;
    expect(crumbs()).toBe('Data sources');

    fireEvent.click(screen.getByTestId('provider-group-Chat'));
    expect(crumbs()).toBe('Data sources' + 'Chat');
    expect(screen.queryByTestId('provider-group-Chat')).toBeNull(); // the grid gave way, not scrolled under

    fireEvent.click(screen.getByTestId('group-member-own'));
    expect(crumbs()).toBe('Data sources' + 'Chat' + 'Your own bot');
    expect(screen.queryByTestId('group-choice')).toBeNull();
    expect(screen.getByLabelText(/Data source name/)).toHaveValue('Your own bot'); // no default_name: its title

    fireEvent.click(screen.getByTestId('step-crumb-1')); // back to the ways to connect
    expect(screen.getByTestId('group-choice')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('step-crumb-0')); // back to the grid
    expect(screen.getByTestId('provider-group-Chat')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('provider-slack')); // an ungrouped provider goes straight to its form
    expect(crumbs()).toBe('Data sources' + 'Slack');
    expect(screen.getByLabelText(/Data source name/)).toHaveValue('Slack');
  });

  it('cannot pick a way the hub does not offer, and says why', async () => {
    vi.spyOn(DataDriver.prototype, 'profile').mockImplementation(function (this: DataDriver) {
      return Promise.resolve(this.name === 'ours' ? { available: false, detail: 'Not on your hub yet.' } : {});
    });
    open();
    fireEvent.click(screen.getByTestId('provider-group-Chat'));

    await waitFor(() => expect(screen.getByTestId('group-member-ours')).toBeDisabled());
    expect(screen.getByTestId('group-member-ours')).toHaveTextContent('Not on your hub yet.');
    expect(screen.getByTestId('group-member-own')).toBeEnabled();
  });

  it('names a new source the way its card said — the one name the driver gives what it creates', async () => {
    const profile = vi.spyOn(DataDriver.prototype, 'profile').mockImplementation(function (this: DataDriver) {
      return Promise.resolve(this.name === 'own' ? { available: true, default_name: "Eran's inbox" } : {});
    });
    open();
    fireEvent.click(screen.getByTestId('provider-group-Chat'));
    await waitFor(() => expect(profile).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 0)); // the card's profile has landed

    fireEvent.click(screen.getByTestId('group-member-own'));
    expect(screen.getByLabelText(/Data source name/)).toHaveValue("Eran's inbox");
  });

  it('the form step takes its own height; the grid and the ways keep the fixed one', () => {
    vi.spyOn(DataDriver.prototype, 'profile').mockResolvedValue({});
    open();
    const dialog = () => screen.getByRole('dialog');
    expect(dialog().className).not.toContain('h-auto');

    fireEvent.click(screen.getByTestId('provider-group-Chat'));
    expect(dialog().className).not.toContain('h-auto');

    fireEvent.click(screen.getByTestId('group-member-own'));
    expect(dialog().className).toContain('h-auto'); // a few fields, no dead space under them
  });
});

it('offers no "Open to all" in the form', () => {
  hoisted.specs = [spec({ name: 'bot' })];
  const source = new DataSource({ name: 'Bot', provider: 'bot' });
  render(
    <TooltipProvider>
      <DataSourceDialog open editing={source} onOpenChange={vi.fn()} />
    </TooltipProvider>,
  );
  expect(screen.queryByLabelText('Open to all')).toBeNull();
});

it("lists a field's choices with the sign-in of the source being edited", async () => {
  const channel = { type: FieldType.TEXT, label: 'Channel', choices: true };
  hoisted.specs = [spec({ name: 'chat', config: { channel } } as never)];
  const source = new DataSource({ id: AGENT_ID, name: 'Chat', provider: 'chat', config: {} } as never);
  const choices = vi.spyOn(DataSource, 'choices').mockResolvedValue({ items: [], detail: '' });
  render(
    <TooltipProvider>
      <DataSourceDialog open editing={source} onOpenChange={vi.fn()} />
    </TooltipProvider>,
  );
  fireEvent.click(screen.getByTestId('ds-choice-channel'));

  await waitFor(() => expect(choices).toHaveBeenCalled());
  expect(choices.mock.calls[0].at(-1)).toBe(source.id);
});

/** A channel a multi-channel driver offers as its own choice: a tile like any other, whose form is the
 *  driver's own, already set to that channel and asking only for what the channel needs. */
describe("a driver's offered channel", () => {
  const field = (label: string, extra = {}) => ({ type: FieldType.TEXT, label, ...extra });

  it('is its own tile: the form is preset, named for the channel, and asks only for its fields', () => {
    hoisted.specs = [
      spec({
        name: 'worker',
        title: 'Worker transport',
        config: { service: field('Service'), mailbox: field('Mailbox'), profile: field('Browser') },
        offers: [{ key: 'chat', title: 'Chat', preset: { service: 'chat' }, fields: ['profile'] }],
      } as never),
    ];
    open();
    fireEvent.click(screen.getByTestId('provider-worker:chat'));

    expect(screen.getByLabelText(/Data source name/)).toHaveValue('Chat');
    expect(screen.getByLabelText(/Browser/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Service/)).toBeNull();
    expect(screen.queryByLabelText(/Mailbox/)).toBeNull();

    // What the tile asks for is required, though the driver's own form does not require it.
    fireEvent.click(screen.getByRole('button', { name: /^(Add|Connect)/ }));
    expect(screen.getByText('Browser is required.')).toBeInTheDocument();
  });
});

describe("a way to connect the driver's own channel", () => {
  const dependencies = { chat: { credential: 'chat_bot', vars: { TOKEN: 'BOT_TOKEN' } } };
  const offer = {
    key: 'bot',
    title: 'Your own bot',
    fields: ['channel'],
    hints: { channel: 'Where your bot answers.' },
    dependencies,
  };
  const chat = spec({
    name: 'chat',
    title: 'Chat',
    offers: [offer],
    config: {
      channel: { type: FieldType.TEXT, label: 'Channel', hint: 'Empty: everything.' },
      other: { type: FieldType.TEXT, label: 'Other' },
    },
    config_schema: { properties: { channel: { default: '' } } },
  } as never);

  it('is never a tile; it signs in first, its form asks only its fields, and the source keeps its own sign-in', async () => {
    hoisted.specs = [chat];
    const token = { value: 'BOT_TOKEN', label: 'Bot token', hint: '', secret: true, file: false, command: '' };
    const asked = { ways: [token], guide: 'Make an app.', refused: '' };
    const signIn = vi
      .spyOn(DataSource, 'signIn')
      .mockResolvedValueOnce(asked)
      .mockResolvedValueOnce({ ...asked, refused: 'invalid_auth' })
      .mockResolvedValue({ ...asked, ways: [] });
    expect(sourceChoices([chat]).map((c) => c.key)).toEqual(['chat']);
    const saved: DataSource[] = [];
    vi.spyOn(DataSource.prototype, 'save').mockImplementation(function (this: DataSource) {
      saved.push(this);
      return Promise.resolve(this);
    });
    render(
      <TooltipProvider>
        <DataSourceDialog
          open
          onOpenChange={vi.fn()}
          owner={new TypeId(Agent.type, AGENT_ID)}
          initial={{ key: 'chat', label: 'Chat', iconName: '', spec: chat, offer, picked: true }}
          variant="channel"
        />
      </TooltipProvider>,
    );
    const give = async (value: string) => {
      fireEvent.change(await screen.findByTestId('ask-choice-input'), { target: { value } });
      fireEvent.click(screen.getByTestId('ask-choice-submit'));
    };
    await give('typo');
    expect(await screen.findByText('invalid_auth')).toBeInTheDocument();
    expect(screen.queryByLabelText(/Channel/)).toBeNull(); // no field before the sign-in its list is read with
    await give('good');
    expect(await screen.findByLabelText(/Data source name/)).toHaveValue('Chat');
    expect(signIn).toHaveBeenLastCalledWith('chat', 'bot', `agent-${AGENT_ID}`, 'BOT_TOKEN=good');
    expect(screen.queryByLabelText(/Other/)).toBeNull();
    expect(screen.getByLabelText(/Channel\s*\*/)).toHaveValue(''); // starts empty, so it is marked required
    expect(screen.getByText('Where your bot answers.')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Add source' }));
    expect(saved).toEqual([]); // the channel is required
    fireEvent.change(screen.getByLabelText(/Channel/), { target: { value: 'C1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add source' }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toMatchObject({ provider: 'chat', config: { channel: 'C1' }, dependencies });
  });
});
