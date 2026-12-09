import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ConversationParticipant } from '@sdk';
import { NewConversationDialog } from '@src/components/new-conversation-dialog/NewConversationDialog';

const stable = vi.hoisted(() => ({
  nav: { navigation: { openDock: () => undefined, openDockOnThisPage: () => undefined } },
  ctx: { project: { id: 'p-oss' }, user: null },
  projects: { projects: [{ id: 'p-oss', displayName: 'flowpad-oss' }] },
  auth: { cloudUser: null, localUser: { name: 'Me' }, user: null },
  sender: { send: vi.fn(), busy: false, error: null, resetDraft: () => undefined },
  people: [] as ConversationParticipant[],
  task: {
    assign: vi.fn(),
    linkConversation: vi.fn(),
    carriedBy: vi.fn((p: object) => ({ ...p, carried: 'task-1' })),
  },
  create: vi.fn(),
}));
vi.mock('@sdk', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  Task: { createWithFreeTitle: stable.create },
}));
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => stable.nav }));
vi.mock('@src/hooks/useContext', () => ({ useContext: () => stable.ctx }));
vi.mock('@src/hooks/use-projects', () => ({ useProjects: () => stable.projects }));
vi.mock('@sdk/react/hooks', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useAuth: () => stable.auth,
}));
vi.mock('@src/hooks/use-send-to-conversation', () => ({ useSendToConversation: () => stable.sender }));
// Radix Select does not open in jsdom; a native select stands in for it (value + onValueChange).
vi.mock('@src/components/ui/select', () => ({
  Select: ({
    value,
    onValueChange,
    children,
  }: {
    value: string;
    onValueChange: (v: string) => void;
    children: React.ReactNode;
  }) => (
    <select data-testid="task-owner-select" value={value} onChange={(e) => onValueChange(e.target.value)}>
      {children}
    </select>
  ),
  SelectTrigger: () => null,
  SelectValue: () => null,
  SelectContent: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  SelectItem: ({ value, children }: { value: string; children: React.ReactNode }) => (
    <option value={value}>{children}</option>
  ),
}));
vi.mock('@src/components/conversation/SendProgressNotice', () => ({ SendProgressNotice: () => null }));
vi.mock('@src/components/contact-picker/ContactPicker', () => ({
  ContactPicker: ({ onChange }: { onChange: (ps: ConversationParticipant[]) => void }) => (
    <button type="button" onClick={() => onChange(stable.people)}>
      add-participants
    </button>
  ),
}));

const BOB = { email: 'bob@example.com', name: 'Bob' };
const DANA = { email: 'dana@example.com', name: 'Dana' };

function fill(people: ConversationParticipant[]) {
  stable.people = people;
  stable.sender.send.mockResolvedValue('conversation-1');
  stable.create.mockResolvedValue(stable.task);
  render(<NewConversationDialog open onClose={() => undefined} />);
  fireEvent.click(screen.getByText('add-participants'));
  fireEvent.change(screen.getByTestId('initial-message-input'), { target: { value: 'review the copy' } });
}
const create = () => fireEvent.click(screen.getByRole('button', { name: 'Create' }));
const tick = () => fireEvent.click(screen.getByRole('checkbox'));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('NewConversationDialog — Create task', () => {
  it('creates no task when the box is not ticked', async () => {
    fill([BOB]);
    create();
    await waitFor(() => expect(stable.sender.send).toHaveBeenCalledTimes(1));
    expect(stable.create).not.toHaveBeenCalled();
  });

  it('gives the task to the one participant, in the new conversation', async () => {
    fill([BOB]);
    tick();
    expect(screen.queryByTestId('task-owner-select')).toBeNull();
    create();
    await waitFor(() => expect(stable.task.linkConversation).toHaveBeenCalledWith('conversation-1'));
    expect(stable.create.mock.calls[0][0]).toMatchObject({ description: 'review the copy' });
    expect(stable.task.assign).toHaveBeenCalledWith(BOB, { notify: false });
    // The opening message carries the task: that is how the receiver's side finds it.
    const [, payload] = stable.sender.send.mock.calls[0];
    expect(payload).toMatchObject({ text: 'review the copy', carried: 'task-1' });
  });

  it('creates one task however many times Create is clicked while the first is still going', async () => {
    fill([BOB]);
    let finish: (t: typeof stable.task) => void = () => undefined;
    stable.create.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    tick();
    for (let i = 0; i < 5; i++) fireEvent.click(screen.getByTestId('new-conversation-submit'));
    finish(stable.task);
    await waitFor(() => expect(stable.task.linkConversation).toHaveBeenCalled());
    expect(stable.create).toHaveBeenCalledTimes(1);
  });

  it('asks for the owner among several participants, the first by default', async () => {
    fill([BOB, DANA]);
    tick();
    const select = screen.getByTestId('task-owner-select') as HTMLSelectElement;
    expect(select.value).toBe(BOB.email);
    fireEvent.change(select, { target: { value: DANA.email } });
    create();
    await waitFor(() => expect(stable.task.assign).toHaveBeenCalledWith(DANA, { notify: false }));
  });
});
