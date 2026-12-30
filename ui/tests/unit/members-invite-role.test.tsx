import { cleanup, fireEvent, render as rtlRender, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { TypeId } from '@sdk';
import { MembersAvatarStack } from '@src/components/conversation/MembersAvatarStack';

/** The members popover sits in the app's router: a team in its address bar links to the team's page. */
const render = (ui: React.ReactElement) => rtlRender(ui, { wrapper: MemoryRouter });

const addMembers = vi.fn();
let myRole = 'owner';
let ariRole = 'admin';

vi.mock('@sdk/react/hooks', () => ({
  useAuth: () => ({ cloudUser: { id: 'me-id', email: 'me@example.com' }, currentUser: null }),
  useContext: () => ({ cloudLoginAvailable: true, isDesktop: true }),
  useProject: () => ({ project: null }),
}));

vi.mock('@src/hooks/use-members', () => ({
  useMembers: () => ({
    members: [
      { user_id: 'me-id', email: 'me@example.com', name: 'Me', roles: [myRole] },
      { user_id: 'dana-id', email: 'dana@example.com', name: 'Dana', roles: ['reader'] },
      { user_id: 'ari-id', email: 'ari@example.com', name: 'Ari', roles: [ariRole] },
    ],
    addMembers,
    removeMember: vi.fn(),
    setRole: vi.fn(),
    refresh: vi.fn(),
    available: true,
    reason: 'available',
    updating: false,
    stale: false,
  }),
}));

vi.mock('@src/hooks/use-login-required', () => ({
  useLoginRequired: () => ({ checkLoginAndProceed: () => true, showLoginDialog: false, closeLoginDialog: vi.fn() }),
}));
vi.mock('@src/components/login-required-dialog', () => ({ ActionType: { MEMBERS: 'members' }, default: () => null }));
vi.mock('@src/components/conversation/useLocalUser', () => ({
  useLocalUser: () => ({ localUser: { id: 'me-id', email: 'me@example.com' } }),
}));

// The address book (contact store). Bob Stone is known only by hub id — the
// hub doesn't disclose other people's emails to a non-admin.
const CONTACTS = [
  { id: 'u-noa', email: 'noa@example.com', name: 'Noa' },
  { id: 'u-bob', email: 'bob@example.com', name: 'Bob' },
  { id: 'u-stone', user_id: 'hub-id-only', email: null, name: 'Bob Stone' },
];
vi.mock('@src/components/contact-picker/use-contacts', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/components/contact-picker/use-contacts')>()),
  useContacts: () => ({ contacts: CONTACTS, refetch: vi.fn() }),
}));
vi.mock('@src/components/contact-picker/use-contacts-groups', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/components/contact-picker/use-contacts-groups')>()),
  useContactsGroups: () => ({ groups: [], refetch: vi.fn() }),
}));
// The address-book modal is its own concern — stand in with a button that ticks
// the hub-id-only contact onto the (controlled) list.
vi.mock('@src/components/contact-picker/AddressBookButton', () => ({
  AddressBookButton: ({
    value,
    onChange,
  }: {
    value: { email?: string | null; user_id?: string; name?: string | null }[];
    onChange: (next: { email?: string | null; user_id?: string; name?: string | null }[]) => void;
  }) => (
    <button
      type="button"
      data-testid="address-book-tick-stone"
      onClick={() => onChange([...value, { user_id: 'hub-id-only', name: 'Bob Stone' }])}
    />
  ),
}));

const PROJECT = new TypeId('project', '11111111-1111-4111-8111-111111111111');
const PROJECT_ROLES = ['reader', 'admin'];

function openInvite(inviteRoles?: readonly string[]) {
  render(<MembersAvatarStack typeId={PROJECT} inviteRoles={inviteRoles} />);
  fireEvent.click(screen.getByTestId('members-avatar-stack'));
}

const input = () => screen.getByTestId('members-invite-input');
const addRole = () => screen.getByTestId('members-invite-role');
const rowRole = (key: string) => screen.getByTestId(`members-invite-role-${key}`);
// The roles picker: a button carrying its chosen roles (`data-value`) and its offer (`data-roles`).
const options = (picker: HTMLElement) => (picker.dataset.roles ?? '').split(',').filter(Boolean);
const roleValue = (picker: HTMLElement) => picker.dataset.value ?? '';
const applyButton = () => screen.getByTestId('members-invite-submit');

function type(text: string) {
  fireEvent.change(input(), { target: { value: text } });
}
/** Make `role` the add row's only role: tick it, then untick the rest. */
function setRole(picker: () => HTMLElement, role: string) {
  const testId = picker().dataset.testid;
  const pick = (r: string) => {
    fireEvent.keyDown(picker(), { key: 'Enter' });
    fireEvent.click(screen.getByTestId(`${testId}-${r}`));
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
  };
  if (!roleValue(picker()).split(',').includes(role)) pick(role);
  for (const r of roleValue(picker()).split(',')) if (r && r !== role) pick(r);
}
function chooseRole(role: string) {
  setRole(addRole, role);
}
/** Enter in the address bar: lists a full email, or the one contact the text names. */
function add() {
  fireEvent.keyDown(input(), { key: 'Enter' });
}
/** Pick a contact from the address bar's list. */
function pick(contactId: string) {
  fireEvent.click(screen.getByTestId(`contact-option-${contactId}`));
}

describe('invite form — pick a role, pick who from the address bar, Apply', () => {
  beforeEach(() => {
    addMembers.mockReset();
    myRole = 'owner';
  });

  describe('role selector', () => {
    it('offers member and admin to an owner, defaulting to member', () => {
      openInvite(PROJECT_ROLES);

      expect(roleValue(addRole())).toBe('reader');
      expect(options(addRole())).toEqual(['reader', 'admin']);
    });

    it('caps the offer below my own rank — an admin cannot grant admin', () => {
      myRole = 'admin';
      openInvite(PROJECT_ROLES);

      expect(options(addRole())).toEqual(['reader']);
    });

    it('does not let a project editor invite', () => {
      myRole = 'editor';
      openInvite(PROJECT_ROLES);

      expect(screen.queryByTestId('members-invite-form')).toBeNull();
    });

    it('shows a plain member the roster only — no invite form', () => {
      myRole = 'reader';
      openInvite(PROJECT_ROLES);

      expect(screen.queryByTestId('members-invite-form')).toBeNull();
    });

    it('tells the owner, and nobody else, what whoever edits the project can do, once somebody does', () => {
      const told = () => screen.queryByTestId('members-editor-access') !== null;
      ariRole = 'reader';
      openInvite(PROJECT_ROLES);
      const seen = [told()];
      chooseRole('admin');
      seen.push(told());
      cleanup();

      ariRole = 'admin'; // on the roster already
      openInvite(PROJECT_ROLES);
      seen.push(told());
      cleanup();

      myRole = 'admin';
      openInvite(PROJECT_ROLES);
      expect([...seen, told()]).toEqual([false, true, true, false]);
    });

    it('renders no role selector when the surface passes no roles', () => {
      openInvite();
      type('noa@example.com');
      add();

      expect(screen.queryByTestId('members-invite-role')).toBeNull();
      expect(document.querySelector('[data-testid^="members-invite-role-"]')).toBeNull();
    });
  });

  describe('Add', () => {
    it('lists a typed email at the chosen role without calling the backend', () => {
      openInvite(PROJECT_ROLES);

      type('new@example.com');
      chooseRole('admin');
      add();

      expect(roleValue(rowRole('email:new@example.com'))).toBe('admin');
      expect(input().value).toBe('');
      expect(addMembers).not.toHaveBeenCalled();
    });

    it('takes the role whichever order it is picked in — role first, then email', () => {
      openInvite(PROJECT_ROLES);

      chooseRole('admin');
      type('new@example.com');
      add();

      expect(roleValue(rowRole('email:new@example.com'))).toBe('admin');
    });

    it('lists the contact picked from the address bar, which shows each one with their email', () => {
      openInvite(PROJECT_ROLES);

      // "Bob" names two contacts: the list tells them apart, and the pick decides.
      type('Bob');
      expect(screen.getByTestId('contact-option-u-bob').textContent).toContain('bob@example.com');
      pick('u-bob');

      expect(roleValue(rowRole('email:bob@example.com'))).toBe('reader');
      expect(addMembers).not.toHaveBeenCalled();
    });

    it('keeps each added person on their own row at their own role', () => {
      openInvite(PROJECT_ROLES);

      type('Noa');
      chooseRole('admin');
      add();
      type('Bob');
      chooseRole('reader');
      pick('u-bob');

      expect(roleValue(rowRole('email:noa@example.com'))).toBe('admin');
      expect(roleValue(rowRole('email:bob@example.com'))).toBe('reader');
      expect(screen.getByTestId('members-invite-count').textContent).toBe('2 to invite');
    });

    it('updates the role of someone already listed instead of listing them twice', () => {
      openInvite(PROJECT_ROLES);

      type('Noa');
      add();
      type('Noa');
      chooseRole('admin');
      add();

      expect(screen.getAllByTestId(/^members-invite-row-/)).toHaveLength(1);
      expect(roleValue(rowRole('email:noa@example.com'))).toBe('admin');
    });

    it('lists nobody for text that names no one', () => {
      openInvite(PROJECT_ROLES);

      type('nobody');
      add();

      expect(screen.queryByTestId('members-invite-list')).toBeNull();
      expect(input().value).toBe('nobody');
    });

    it('refuses someone already on the roster', () => {
      openInvite(PROJECT_ROLES);

      type('dana@example.com');
      add();

      expect(screen.getByRole('alert').textContent).toMatch(/Already a member/);
      expect(screen.queryByTestId('members-invite-list')).toBeNull();
    });

    it('lists an address-book pick at the add row role', () => {
      openInvite(PROJECT_ROLES);

      chooseRole('admin');
      fireEvent.click(screen.getByTestId('address-book-tick-stone'));

      expect(roleValue(rowRole('flowpad:hub-id-only'))).toBe('admin');
    });

    it('drops a row with its remove button', () => {
      openInvite(PROJECT_ROLES);

      type('Noa');
      add();
      fireEvent.click(screen.getByTestId('members-invite-remove-email:noa@example.com'));

      expect(screen.queryByTestId('members-invite-list')).toBeNull();
    });
  });

  describe('Apply', () => {
    it('is disabled while the list is empty', () => {
      openInvite(PROJECT_ROLES);

      expect(applyButton().disabled).toBe(true);
    });

    it('sends every listed person with their role in one batch, then clears the list', async () => {
      addMembers.mockResolvedValue(undefined);
      openInvite(PROJECT_ROLES);

      type('Noa');
      add();
      type('Bob');
      pick('u-bob');
      // A row's role can still change after it is listed.
      setRole(() => rowRole('email:noa@example.com'), 'admin');
      fireEvent.click(applyButton());

      await waitFor(() =>
        expect(addMembers).toHaveBeenCalledWith([
          { idOrEmail: 'noa@example.com', roles: ['admin'] },
          { idOrEmail: 'bob@example.com', roles: ['reader'] },
        ]),
      );
      await waitFor(() => expect(screen.queryByTestId('members-invite-list')).toBeNull());
    });

    it('invites a user-id-only contact by hub id instead of dropping them, regression for Bob Stone', async () => {
      // Regression: a contact with no email on file (the hub doesn't disclose
      // other people's emails) used to be silently dropped because the invite
      // path only ever collected emails.
      openInvite(PROJECT_ROLES);

      type('stone');
      add();
      setRole(() => rowRole('flowpad:hub-id-only'), 'admin');
      fireEvent.click(applyButton());

      await waitFor(() => expect(addMembers).toHaveBeenCalledWith([{ idOrEmail: 'hub-id-only', roles: ['admin'] }]));
      expect(screen.queryByRole('alert')).toBeNull();
    });

    it('sends no role when the surface offers no roles', async () => {
      openInvite();

      type('noa@example.com');
      add();
      fireEvent.click(screen.getByTestId('address-book-tick-stone'));
      fireEvent.click(applyButton());

      await waitFor(() =>
        expect(addMembers).toHaveBeenCalledWith([
          { idOrEmail: 'noa@example.com', roles: undefined },
          { idOrEmail: 'hub-id-only', roles: undefined },
        ]),
      );
    });

    it('keeps the list and shows the error when the backend refuses', async () => {
      addMembers.mockRejectedValue(new Error('Hub said no'));
      openInvite(PROJECT_ROLES);

      type('Noa');
      add();
      fireEvent.click(applyButton());

      expect((await screen.findByRole('alert')).textContent).toBe('Hub said no');
      expect(rowRole('email:noa@example.com')).toBeTruthy();
    });
  });
});

describe('roster — remove (✕) follows the hub ladder', () => {
  const CONVERSATION = new TypeId('conversation', '22222222-2222-4222-8222-222222222222');
  const removable = () => screen.queryAllByTestId('member-remove').map((b) => b.getAttribute('aria-label'));

  function openRoster(typeId: TypeId = PROJECT) {
    render(<MembersAvatarStack typeId={typeId} />);
    fireEvent.click(screen.getByTestId('members-avatar-stack'));
  }

  beforeEach(() => {
    myRole = 'owner';
  });

  it('lets a project owner remove everyone below them', () => {
    openRoster();

    expect(removable()).toEqual(['Remove Dana', 'Remove Ari']);
  });

  it('does not let a project editor remove members', () => {
    myRole = 'editor';
    openRoster();

    expect(removable()).toEqual([]);
  });

  it('lets a project admin remove a member, not a peer admin', () => {
    myRole = 'admin';
    openRoster();

    expect(removable()).toEqual(['Remove Dana']);
  });

  it('gives a plain project member no remove at all', () => {
    myRole = 'reader';
    openRoster();

    expect(removable()).toEqual([]);
  });

  it('keeps conversation removal owner-only, as the hub does', () => {
    myRole = 'admin';
    openRoster(CONVERSATION);
    expect(removable()).toEqual([]);
  });

  it('lets a conversation owner remove anyone else', () => {
    openRoster(CONVERSATION);

    expect(removable()).toEqual(['Remove Dana', 'Remove Ari']);
  });
});

describe('roster — change-role dropdown offers the backend share roles', () => {
  /** The backend's `share-roles` answer, as ProjectHome passes it. */
  const SHARE_ROLES = ['editor', 'reader', 'admin'];
  const rowOptions = (name: string) => options(screen.getByLabelText(`Change role of ${name}`));

  function openRoster(inviteRoles?: readonly string[]) {
    render(<MembersAvatarStack typeId={PROJECT} inviteRoles={inviteRoles} />);
    fireEvent.click(screen.getByTestId('members-avatar-stack'));
  }

  beforeEach(() => {
    myRole = 'owner';
  });

  it('offers an owner the share roles only — no reader', () => {
    openRoster(SHARE_ROLES);

    expect(rowOptions('Dana')).toEqual(['editor', 'reader', 'admin']);
  });

  it('caps the share roles below my rank — an editor may set member only', () => {
    myRole = 'editor';
    openRoster(SHARE_ROLES);

    expect(screen.queryByLabelText('Change role of Dana')).toBeNull();
  });

  it('falls back to the full ladder where the surface passes no roles', () => {
    openRoster();

    expect(rowOptions('Dana')).toEqual(['admin', 'editor', 'reader', 'runner']);
  });
});
