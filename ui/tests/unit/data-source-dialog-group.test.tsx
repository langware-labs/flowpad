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

it('opened on one setting of the driver asks for it, also where a guided setup asks for the rest', () => {
  const driver = spec({
    name: 'own',
    title: 'Your own bot',
    setup_wizards: WIZARD,
    config: {
      base_url: { type: FieldType.TEXT, label: 'API base URL', advanced: true },
      number: { type: FieldType.TEXT, label: 'Number' },
    },
  } as never);
  hoisted.specs = [driver];
  const own = { key: 'own', label: 'Your own bot', iconName: '', spec: driver, picked: true };
  render(
    <TooltipProvider>
      <DataSourceDialog open onOpenChange={vi.fn()} initial={own as never} variant="channel" focus="base_url" />
    </TooltipProvider>,
  );
  expect(screen.getByLabelText(/API base URL/)).toBeInTheDocument();
  expect(screen.queryByLabelText(/Number/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Add and set up' }));
  expect(screen.getByText('API base URL is required.')).toBeInTheDocument();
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
