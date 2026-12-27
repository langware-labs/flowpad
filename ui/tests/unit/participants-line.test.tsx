/**
 * One participants line for every conversation: a channel conversation's people and a Flowpad
 * roster draw the same way, each with the user's trust in them — and Trust goes through the SDK.
 */
import type { ReactElement } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render as renderBare, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Conversation, dataContext, Project, User } from '@sdk';

const state = vi.hoisted(() => ({ contacts: [] as unknown[], members: [] as unknown[], projects: [] as unknown[], me: 'me' }));
vi.mock('@src/components/contact-picker/use-contacts', () => ({ useContacts: () => ({ contacts: state.contacts }) }));
vi.mock('@src/hooks/use-members', () => ({ useMembers: () => ({ members: state.members }) }));
vi.mock('@src/hooks/use-projects', () => ({ useProjects: () => ({ projects: state.projects }) }));
vi.mock('@src/components/conversation/useLocalUser', () => ({ useLocalUser: () => ({ localUser: null }) }));
vi.mock('@src/components/conversation/channel-attribution', () => ({
  useChannelAttribution: () => ({ attributionForConversation: () => null, attributionForChannel: () => null }),
  SourceChip: ({ room }: { room?: string }) => room ?? null,
}));
const AGENT_POINTER = { viewType: 'agent', pointer: 'qa-cycle-manager' };
const DEPLOYMENT_ID = '77777777-7777-4777-8777-777777777777';
vi.mock('@sdk/react/hooks', async (importOriginal) => {
  const { Deployment } = await import('@sdk');
  // A deployment names its main agent; the deployment's own page is not where its name goes.
  const deployment = Object.assign(Object.create(Deployment.prototype), {
    main_agent_id: 'agent-55555555-5555-4555-8555-555555555555',
  });
  return {
    ...(await importOriginal<object>()),
    useAuth: () => ({ cloudUser: { id: state.me } }),
    useCloudStatus: () => ({ login: { user: null } }),
    // What an agent member acts for: the agent, whose page its name opens.
    useEntity: (typeId: { toString(): string } | null) => {
      const id = typeId?.toString() ?? '';
      return { data: id.startsWith('agent-') ? { dockPointer: AGENT_POINTER } : id.startsWith('deployment-') ? deployment : null };
    },
  };
});
const openDock = vi.hoisted(() => vi.fn());
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock }, currentDock: null }),
}));

vi.mock('@src/components/contact-picker/ContactsGroupDialog', () => ({
  ContactsGroupDialog: ({ initialMembers }: { initialMembers?: { address?: string }[] }) => (
    <div data-testid="group-dialog">{(initialMembers ?? []).map((m) => m.address).join(',')}</div>
  ),
}));

import { ParticipantsLine } from '@src/components/conversation/ParticipantsLine';

const render = (ui: ReactElement) => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrap = (el: ReactElement) => <QueryClientProvider client={client}>{el}</QueryClientProvider>;
  const view = renderBare(wrap(ui));
  return { ...view, rerender: (el: ReactElement) => view.rerender(wrap(el)) };
};

const channelConversation = () =>
  new Conversation({
    id: '33333333-3333-4333-8333-333333333333',
    channel: 'gmail',
    channel_spec: { transport: 'source' } as never,
    participants: [
      { channel: 'gmail', address: 'gadi@openrouter.example', name: 'Gadi Cohen' },
      { channel: 'gmail', address: 'Dana@Acme.example', name: 'Dana Levi' },
    ],
  });
const people = () => screen.getAllByTestId('participant');

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  Object.assign(state, { contacts: [], members: [], projects: [], me: 'me' });
});

describe("the assistant's switch on a help desk ticket", () => {
  const ticket = (over: object) =>
    new Conversation({
      id: '33333333-3333-4333-8333-333333333333',
      kind: 'helpdesk',
      remote: true,
      initiated_by: 'dana',
      channel: 'helpdesk',
      channel_spec: { transport: 'source' } as never,
      participants: [{ channel: 'helpdesk', address: 'dana', name: 'Dana Levi' }],
      assistant_enabled: true,
      ...over,
    } as never);
  const show = (over: object) => render(<ParticipantsLine conversation={ticket(over)} typeId={null} />);

  it('says the state and what it means, and asks the hub to change it', async () => {
    show({});
    const line = screen.getByTestId('assistant-toggle');
    expect(line.textContent).toBe('Assistant enabled');
    expect(line.title).toBe('The assistant answers Dana Levi. Picking the ticket up disables it.');
    cleanup();

    const setAssistant = vi.spyOn(Conversation.prototype, 'setAssistant').mockRejectedValue(new Error('hub is away'));
    show({ assistant_enabled: false, picked_up_by: ['me'] });
    expect(screen.getByTestId('assistant-toggle').textContent).toBe('Assistant disabled');
    fireEvent.click(screen.getByTestId('assistant-switch'));
    expect(setAssistant).toHaveBeenCalledWith(true);
    await waitFor(() => expect(screen.getByRole('alert').textContent).toBe('hub is away'));
  });

  it.each([
    ['a desk with no assistant, or a hub without the switch', { assistant_enabled: null }],
    ['the person who asked', { initiated_by: 'me' }],
    ['a closed ticket', { status: 'closed' }],
  ])('is not there for %s', (_who, over) => {
    show(over);
    expect(screen.getByTestId('participants-line')).toBeTruthy();
    expect(screen.queryByTestId('assistant-toggle')).toBeNull();
  });
});

describe('ParticipantsLine', () => {
  it('a channel conversation: name and address, a check for a trusted contact, untrusted + Trust for the rest', async () => {
    state.contacts = [
      new User({
        id: '11111111-1111-4111-8111-111111111111',
        trusted: true,
        profiles: [{ channel: 'gmail', address: 'dana@acme.example' }],
      }),
    ];
    const addContact = vi.spyOn(User, 'addContact').mockResolvedValue(new User({}));
    render(<ParticipantsLine conversation={channelConversation()} typeId={null} />);

    const [gadi, dana] = people();
    expect(gadi.textContent).toContain('Gadi Cohen<gadi@openrouter.example>');
    expect(within(gadi).getByTestId('untrusted-badge')).toBeTruthy();
    expect(within(dana).getByTestId('trusted-check')).toBeTruthy();
    expect(within(dana).queryByTestId('trust-button')).toBeNull();

    // One control: Trust takes the chip's place on hover, never beside it.
    expect(within(gadi).getByTestId('trust-button').parentElement).toBe(
      within(gadi).getByTestId('untrusted-badge').parentElement,
    );
    expect(within(gadi).getByTestId('trust-button').className).toContain('absolute');

    fireEvent.click(within(gadi).getByTestId('trust-button'));
    await waitFor(() =>
      expect(addContact).toHaveBeenCalledWith({
        name: 'Gadi Cohen',
        channel: 'gmail',
        address: 'gadi@openrouter.example',
        trusted: true,
      }),
    );
  });

  it('a Flowpad conversation draws its roster the same way, and trusts an existing contact in place', async () => {
    const noa = new User({ id: '22222222-2222-4222-8222-222222222222', user_id: 'hub-noa', email: 'noa@local.test' });
    const setTrusted = vi.spyOn(noa, 'setTrusted').mockResolvedValue();
    state.contacts = [noa];
    state.members = [
      { user_id: 'me', name: 'Me', email: 'me@local.test' },
      { user_id: 'hub-noa', name: 'Noa Levi', email: 'noa@local.test' },
    ];
    render(
      <ParticipantsLine
        conversation={new Conversation({ id: '44444444-4444-4444-8444-444444444444', channel: 'flowpad' })}
        typeId={null}
      />,
    );

    const [me, other] = people();
    expect(me.textContent).toContain('you');
    expect(within(me).queryByTestId('untrusted-badge')).toBeNull();
    expect(other.textContent).toContain('Noa Levi<noa@local.test>');
    fireEvent.click(within(other).getByTestId('trust-button'));
    await waitFor(() => expect(setTrusted).toHaveBeenCalledWith(true));
  });

  it('a help desk ticket: no ids on the line, and the user is "you", never untrusted', () => {
    const mine = '99999999-9999-4999-8999-999999999999';
    const guest = '88888888-8888-4888-8888-888888888888';
    state.me = mine;
    const conversation = channelConversation();
    conversation.channel_spec = { transport: 'source', address_kind: 'flowpad' } as never;
    conversation.participants = [
      { channel: 'helpdesk', address: guest, name: 'Shay' },
      { channel: 'helpdesk', address: mine, name: 'Eran' },
    ];
    render(<ParticipantsLine conversation={conversation} typeId={null} />);

    const [shay, me] = people();
    expect(shay.textContent).not.toContain(guest);
    expect(within(shay).getByTestId('untrusted-badge')).toBeTruthy();
    expect(me.textContent).toBe('Eranyou');
  });

  it("a Flowpad member's name opens their contact card", () => {
    state.contacts = [
      new User({ id: '22222222-2222-4222-8222-222222222222', user_id: 'hub-noa', name: 'Noa Levi', trusted: true }),
    ];
    state.members = [
      { user_id: 'me', name: 'Me', email: 'me@local.test' },
      { user_id: 'hub-noa', name: 'Noa Levi', email: 'noa@local.test' },
    ];
    render(
      <ParticipantsLine
        conversation={new Conversation({ id: '44444444-4444-4444-8444-444444444444', channel: 'flowpad' })}
        typeId={null}
      />,
    );

    const [, other] = people();
    fireEvent.click(within(other).getByTestId('participant-name'));
    expect(within(screen.getByTestId('contact-dialog')).getByTestId('contact-details')).toBeTruthy();
  });

  it('the hub runtime draws the people without trust: it is a fact of the desktop', () => {
    vi.spyOn(dataContext, 'caps', 'get').mockReturnValue({ ...dataContext.caps, localFiles: false });
    render(<ParticipantsLine conversation={channelConversation()} typeId={null} />);
    expect(people()).toHaveLength(2);
    expect(screen.queryByTestId('untrusted-badge')).toBeNull();
    expect(screen.queryByTestId('trust-button')).toBeNull();
  });

  it('a room conversation: the room is a chip of its own, and its project is named on what it holds', () => {
    const room = { channel: 'slack', address: 'C1', name: '#acme-dev' };
    const yossi = { channel: 'slack', address: 'U1', name: 'Yossi Katz' };
    state.projects = [
      new Project({ id: '55555555-5555-4555-8555-555555555555', name: 'acme', stakeholders: { rooms: [room], profiles: [yossi] } }),
    ];
    state.contacts = [new User({ id: '66666666-6666-4666-8666-666666666666', trusted: true, profiles: [yossi] })];
    render(
      <ParticipantsLine
        conversation={
          new Conversation({
            id: '77777777-7777-4777-8777-777777777777',
            channel: 'slack',
            channel_spec: { transport: 'source' } as never,
            address: 'C1',
            project_id: '55555555-5555-4555-8555-555555555555',
            room,
            participants: [yossi, { channel: 'slack', address: 'U2', name: 'Maya Stern' }],
          })
        }
        typeId={null}
      />,
    );
    expect(screen.getByTestId('room-chip').textContent).toContain('#acme-dev');
    const [first, second] = people();
    expect(people()).toHaveLength(2); // the room is not one of the people
    expect(screen.getAllByTestId('stakeholder-project-chip')).toHaveLength(2); // the room's, and Yossi's
    expect(within(first).getByTestId('stakeholder-project-chip').textContent).toBe('acme');
    expect(within(second).queryByTestId('stakeholder-project-chip')).toBeNull();
  });

  it('an agent in the roster: no trust mark, and its name opens the agent', () => {
    state.members = [
      {
        type: 'identity',
        id: '44444444-4444-4444-8444-444444444444',
        user_id: null,
        email: null,
        name: 'QA Cycle Manager',
        subject_typeid: 'agent-55555555-5555-4555-8555-555555555555',
        roles: ['reader', 'runner'],
      },
    ];
    render(<ParticipantsLine conversation={new Conversation({ id: '66666666-6666-4666-8666-666666666666' })} typeId={null} />);

    const [agent] = people();
    expect(within(agent).queryByTestId('untrusted-badge')).toBeNull();
    expect(within(agent).queryByTestId('trust-button')).toBeNull();
    fireEvent.click(within(agent).getByTestId('participant-name'));
    expect(openDock).toHaveBeenCalledWith(AGENT_POINTER);
  });

  it("a deployed agent's name opens the agent it runs, not the deployment", () => {
    state.members = [
      { type: 'identity', id: '88888888-8888-4888-8888-888888888888', name: 'QA bot', subject_typeid: `deployment-${DEPLOYMENT_ID}`, roles: ['reader'] },
    ];
    render(<ParticipantsLine conversation={new Conversation({ id: '66666666-6666-4666-8666-666666666666' })} typeId={null} />);

    fireEvent.click(within(people()[0]).getByTestId('participant-name'));
    expect(openDock).toHaveBeenLastCalledWith(AGENT_POINTER);
  });

  it("saves a channel conversation's people as a group", () => {
    render(<ParticipantsLine conversation={channelConversation()} typeId={null} />);

    fireEvent.click(screen.getByTestId('participants-save-group'));

    expect(screen.getByTestId('group-dialog').textContent).toBe('gadi@openrouter.example,Dana@Acme.example');
  });
});

describe('ParticipantsLine: adding people', () => {
  const emailConversation = (people: 'recipients' | 'none', title = 'Gmail') => {
    const conversation = channelConversation();
    conversation.channel_spec = { transport: 'source', people, title } as never;
    vi.spyOn(conversation, 'replyPeople').mockResolvedValue({ to: 'gadi@openrouter.example', cc: ['dana@acme.example'] });
    return conversation;
  };
  const line = () => screen.getByTestId('participants-line').textContent ?? '';

  it('email: reads as an address line, To who the reply goes to and Cc who it copies; only a Cc can be taken off', async () => {
    render(<ParticipantsLine conversation={emailConversation('recipients')} typeId={null} />);

    await waitFor(() => expect(line()).toMatch(/^To:.*Gadi Cohen.*Cc:.*Dana Levi/));
    expect(line()).not.toContain('Participants:');
    const [to, cc] = people();
    expect(within(to).queryByTestId('participant-remove')).toBeNull();
    expect(within(cc).getByTestId('participant-remove')).toBeTruthy();
  });

  it('email: answering an older message asks again, and To and Cc follow it', async () => {
    const conversation = emailConversation('recipients');
    const ask = vi
      .spyOn(conversation, 'replyPeople')
      .mockImplementation((id) =>
        Promise.resolve(
          id ? { to: 'dana@acme.example', cc: ['gadi@openrouter.example'] } : { to: 'gadi@openrouter.example', cc: ['dana@acme.example'] },
        ),
      );
    const { rerender } = render(<ParticipantsLine conversation={conversation} typeId={null} />);
    await waitFor(() => expect(line()).toMatch(/^To:.*Gadi Cohen.*Cc:.*Dana Levi/));

    rerender(<ParticipantsLine conversation={conversation} typeId={null} answeringId="older" />);
    await waitFor(() => expect(line()).toMatch(/^To:.*Dana Levi.*Cc:.*Gadi Cohen/));
    expect(ask).toHaveBeenLastCalledWith('older');
  });

  it('email: nobody to copy draws no Cc, and a Reply-To of its own is drawn by its address', async () => {
    const conversation = emailConversation('recipients');
    vi.spyOn(conversation, 'replyPeople').mockResolvedValue({ to: 'desk@acme.example', cc: [] });
    render(<ParticipantsLine conversation={conversation} typeId={null} />);

    await waitFor(() => expect(line()).toMatch(/^To:.*desk@acme.example/));
    expect(line()).not.toContain('Cc:');
  });

  it('email no reply can go out on: the people are its participants, and one can still be taken off', async () => {
    const conversation = emailConversation('recipients');
    vi.spyOn(conversation, 'replyPeople').mockResolvedValue({ to: '', cc: [] });
    render(<ParticipantsLine conversation={conversation} typeId={null} />);

    await waitFor(() => expect(screen.getAllByTestId('participant-remove')).toHaveLength(2));
    expect(line()).toMatch(/^Participants:/);
  });

  it('email: Add is offered beside the people, and one of them can be taken off', async () => {
    const conversation = emailConversation('recipients');
    const change = vi.spyOn(conversation, 'changePeople').mockResolvedValue(undefined);
    render(<ParticipantsLine conversation={conversation} typeId={null} />);

    const add = screen.getByTestId('conversation-add-people');
    expect(add.disabled).toBe(false);
    expect(screen.getByTestId('participants-line').contains(add)).toBe(true);

    fireEvent.click(await screen.findByTestId('participant-remove'));
    await waitFor(() => expect(change).toHaveBeenCalledWith({ remove: ['Dana@Acme.example'] }));
  });

  it('a refused removal says why on the line, in the words of the refusal, and runs once per click', async () => {
    const conversation = emailConversation('recipients');
    const why = 'your next reply answers Dana Levi, so they stay';
    // What the action call rejects with: axios' own status line, the reason in the response body.
    const refusal = Object.assign(new Error('Request failed with status code 422'), {
      isAxiosError: true,
      response: { status: 422, data: { message: why } },
    });
    let refuse = () => {};
    const change = vi
      .spyOn(conversation, 'changePeople')
      .mockImplementationOnce(() => new Promise((_, reject) => (refuse = () => reject(refusal))))
      .mockResolvedValue(undefined);
    render(<ParticipantsLine conversation={conversation} typeId={null} />);

    const remove = await screen.findByTestId('participant-remove');
    fireEvent.click(remove);
    fireEvent.click(remove);
    refuse();

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toBe(why);
    expect(screen.getByTestId('participants-line').contains(alert)).toBe(true);
    expect(change).toHaveBeenCalledTimes(1);

    // The next try clears it.
    fireEvent.click(remove);
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
  });

  it('a channel that keeps its own people: Add is disabled and says where they are added; nobody is removable', () => {
    render(<ParticipantsLine conversation={emailConversation('none', 'Slack')} typeId={null} />);

    const add = screen.getByTestId('conversation-add-people');
    expect(add.disabled).toBe(true);
    expect(add.title).toBe('People are added in Slack, not here.');
    expect(line()).toMatch(/^Participants:/);
    expect(screen.queryByTestId('participant-remove')).toBeNull();
  });

  it("Flowpad's own chat keeps its members control: no Add on the line", () => {
    state.members = [{ user_id: 'hub-noa', name: 'Noa Levi', email: 'noa@local.test' }];
    render(
      <ParticipantsLine
        conversation={new Conversation({ id: '44444444-4444-4444-8444-444444444444', channel: 'flowpad' })}
        typeId={null}
      />,
    );
    expect(screen.queryByTestId('conversation-add-people')).toBeNull();
  });
});
