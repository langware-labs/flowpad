/**
 * The Vibe "Ask for help" button and its dialog.
 *
 * - A typed-but-never-Entered email must still count as the picked person.
 * - The button is the tasks' "needs you" button: it lists and counts the tasks that wait on me, in any
 *   project; with no open task it asks anew.
 * - Asking the same person again in the same project offers the open conversation.
 * - Asking is a 3-card wizard (what is wrong → diagnosis & context → who gets it), then ONE
 *   `ask-for-help` call (recipients, files multipart): the backend writes the conversation and its one
 *   help request message, and delivers it.
 */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ tasks: [] as unknown[], conversations: [] as unknown[], openDock: vi.fn(), openPage: vi.fn() }));
// The queries are the seam; the selection is real.
vi.mock('@src/hooks/use-my-vibe-tasks', async (orig) => {
  const real = await orig<typeof import('@src/hooks/use-my-vibe-tasks')>();
  return {
    ...real,
    useMyVibeTasks: () => {
      const tasks = h.tasks as never; // every project: the hook has no project filter
      const conversations = h.conversations as never;
      // What I asked (rows) and what others asked of me (incoming), as the hook answers.
      const outgoing = real.vibeTaskRows(real.openHelpTasks(tasks, 'me@x.com'), conversations);
      const incoming = real.vibeTaskRows(real.incomingHelpTasks(tasks, 'me@x.com'), conversations);
      return { rows: outgoing, incoming, local: [] };
    },
  };
});
vi.mock('@src/hooks/use-cloud-authed', () => ({ useCloudAuthed: () => true }));
vi.mock('@src/hooks/use-cloud-login-gate', () => ({ useCloudLoginGate: () => () => Promise.resolve({ ok: true }) }));
vi.mock('@src/services/privacy-guard', () => ({ guardCloudAction: () => true }));
// The annotator is a popup; markup is its own concern — here it hands the image back as-is.
vi.mock('@src/components/image-annotator/annotate-files', () => ({
  annotateImageFiles: (files: File[]) => Promise.resolve({ files, caption: '' }),
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: h.openDock, openPage: h.openPage }, currentDock: null }),
  useNavigationActions: () => ({ openDock: h.openDock }),
  useCurrentDock: () => null,
}));

import { dataContext, dataManager, RuntimeKind, Task, TaskKind } from '@sdk';
import { queryClient } from '@sdk/lazy';
import { runtimeCaps } from '@sdk/utils/runtime';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';
import { AskForHelpButton } from '@src/components/help/AskForHelpButton';
import { AskForHelpDialog } from '@src/components/help/AskForHelpDialog';
import { NeedsYouProvider } from '@src/components/needs-you/use-needs-you';
import { png } from '../utils/ask-for-help';

afterEach(() => {
  cleanup();
  h.tasks = [];
  h.conversations = [];
  h.openDock.mockReset();
  h.openPage.mockReset();
  queryClient.clear();
  vi.restoreAllMocks();
});

const ME = 'me@x.com';
const P1 = '11111111-1111-4111-8111-111111111111';
const P2 = '22222222-2222-4222-8222-222222222222';

function helpTask(over: Record<string, unknown> = {}) {
  return new Task({
    id: crypto.randomUUID(),
    type: 'task',
    title: 'Popout button is disabled',
    kind: TaskKind.VIBE,
    status: 'to_do',
    project_id: P1,
    reporter: ME,
    assignee: 'bob@x.com',
    shared_context_entities: ['conversation-c0000001-0000-4000-8000-000000000001'],
    ...over,
  });
}

describe('ContactPicker', () => {
  it('takes a typed email as the person when the field loses focus', () => {
    const onChange = vi.fn();
    render(<ContactPicker value={[]} onChange={onChange} />);

    const input = screen.getByTestId('contact-input');
    fireEvent.change(input, { target: { value: 'alice@example.com' } });
    fireEvent.blur(input);

    expect(onChange).toHaveBeenCalledWith([{ email: 'alice@example.com', name: null }]);
  });
});

/** Write what is wrong — the one screen holds everything else already. */
function describeIt(text = 'Popout button is disabled') {
  fireEvent.change(screen.getByTestId('vibe-assign-notes'), { target: { value: text } });
}

function pickPerson(email: string) {
  const person = screen.getByTestId('vibe-assign-person');
  fireEvent.change(person, { target: { value: email } });
  fireEvent.blur(person);
}

describe('AskForHelpDialog — one screen', () => {
  it('everything is on one screen, and sending needs something written', async () => {
    vi.spyOn(dataManager, 'callAction').mockResolvedValue({ desks: [], default_state: 'known' });
    render(<AskForHelpDialog open onOpenChange={() => {}} projectId={null} origin="vibe" />);

    expect(screen.getByTestId('vibe-assign-submit')).toBeDisabled();
    expect(screen.getByTestId('ask-for-help-run-diagnosis')).toBeInTheDocument();
    expect(screen.getByTestId('vibe-assign-person')).toBeInTheDocument();
    expect(screen.getByTestId('ask-for-help-helpdesk-button')).toBeInTheDocument();
    describeIt('it broke');
    // Sending waits for the recipients: only they say whether the request may go to a person.
    await waitFor(() => expect(screen.getByTestId('vibe-assign-submit')).toBeEnabled());
  });

  it('to nobody it stays private and the button reads Diagnose; a person makes it Diagnose and Send', async () => {
    vi.spyOn(dataManager, 'callAction').mockResolvedValue({ desks: [], default_state: 'not_configured' });
    render(<AskForHelpDialog open onOpenChange={() => {}} projectId={null} origin="vibe" />);
    describeIt();

    expect(await screen.findByTestId('ask-for-help-private')).toBeInTheDocument();
    expect(screen.getByTestId('vibe-assign-submit')).toHaveTextContent(/^Diagnose$/);
    pickPerson('bob@x.com');
    expect(screen.getByTestId('vibe-assign-submit')).toHaveTextContent('Diagnose and Send');
  });

  it('an image dropped on the dialog is attached', async () => {
    render(<AskForHelpDialog open onOpenChange={() => {}} projectId={null} origin="vibe" />);
    fireEvent.drop(screen.getByTestId('vibe-assign-notes'), { dataTransfer: { files: [png('dropped.png', 16)] } });
    expect(await screen.findByText('dropped.png')).toBeInTheDocument();
  });

  it('an image pasted into the box is attached', async () => {
    render(<AskForHelpDialog open onOpenChange={() => {}} projectId={null} origin="vibe" />);
    const shot = png('pasted.png', 16);
    fireEvent.paste(screen.getByTestId('vibe-assign-notes'), {
      clipboardData: {
        items: [{ kind: 'file', type: 'image/png', getAsFile: () => shot }],
        files: [shot],
        getData: () => '',
      },
    });
    expect(await screen.findByText('pasted.png')).toBeInTheDocument();
  });
});

describe('AskForHelpButton — the current task button', () => {
  it('with no open help task, a click asks anew', async () => {
    render(<AskForHelpButton projectId={P1} sessionTypeId={null} origin="vibe" />);

    fireEvent.click(screen.getByTestId('vibe-assign-task'));

    // The dialog is a lazy chunk: wait for it to load.
    expect(await screen.findByTestId('ask-for-help-form')).toBeInTheDocument();
  });

  it('lists and counts what waits on me, in any project; the rest of my open tasks is on My tasks', async () => {
    const asked = helpTask({ title: 'shared with me', reporter: null, assignee: ME });
    h.tasks = [
      helpTask(), // mine, waiting on its helper
      asked, // the helper's received copy: no reporter, assigned to me
      helpTask({ title: 'fixed, says the helper', status: 'waiting_reply', project_id: P2 }),
      helpTask({ title: 'done one', status: 'done' }),
      helpTask({ title: 'asked by someone else', reporter: 'carol@x.com' }),
    ];
    render(
      <NeedsYouProvider>
        <AskForHelpButton projectId={P1} sessionTypeId={null} origin="vibe" />
      </NeedsYouProvider>,
    );
    expect(screen.getByTestId('vibe-help-count')).toHaveTextContent('2');
    act(() => {
      fireEvent.click(screen.getByTestId('vibe-assign-task'));
    });
    const list = await screen.findByTestId('vibe-help-tasks');
    expect(list).toHaveTextContent('Tasks need you');
    expect(screen.getAllByTestId('needs-you-item').map((row) => row.dataset.key)).toHaveLength(2);
    expect(list).toHaveTextContent('shared with me');
    expect(list).toHaveTextContent('fixed, says the helper');

    fireEvent.click(screen.getAllByTestId('needs-you-open')[0]);
    expect(h.openDock.mock.calls[0][0].toUrl()).toContain(`task-${asked.id}`);

    fireEvent.click(screen.getByTestId('vibe-assign-task'));
    fireEvent.click(await screen.findByTestId('needs-you-expand'));
    expect(h.openPage).toHaveBeenCalledWith('desk', 'my-tasks');
  });

  it('with only a request that waits on the desk the list is empty, and still leads on', async () => {
    const ticket = { conversation_id: 'ticket-1', kind: 'desk', status: 'open', title: 'Login fails', unread: 0 };
    vi.spyOn(dataManager, 'callAction').mockResolvedValue({ requests: [ticket] });
    render(<AskForHelpButton projectId={P1} sessionTypeId={null} origin="vibe" />);
    await waitFor(() => expect(screen.getByTestId('vibe-assign-task')).toHaveAttribute('title', 'Your help requests'));
    fireEvent.click(screen.getByTestId('vibe-assign-task'));
    expect(await screen.findByTestId('needs-you-empty')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('needs-you-expand'));
    expect(h.openPage).toHaveBeenCalledWith('desk', 'my-tasks');
  });

  it('on the hub, which keeps no task file, both lists open the conversation, and nothing is put off', async () => {
    vi.spyOn(dataContext, 'caps', 'get').mockReturnValue(runtimeCaps(RuntimeKind.HUB));
    const mine = helpTask();
    const asked = helpTask({ title: 'asked of me', reporter: null, assignee: ME });
    h.tasks = [mine, asked];
    render(
      <NeedsYouProvider>
        <AskForHelpButton projectId={P1} sessionTypeId={null} origin="top_bar" />
      </NeedsYouProvider>,
    );
    expect(screen.getByTestId('vibe-help-count')).toHaveTextContent('1');
    fireEvent.click(screen.getByTestId('vibe-assign-task'));
    expect(await screen.findByTestId('vibe-help-tasks')).toHaveTextContent('asked of me');
    expect(screen.queryByTestId('needs-you-dismiss')).toBeNull();
    fireEvent.click(screen.getByTestId('needs-you-open'));
    expect(h.openDock.mock.calls[0][0].toUrl()).toContain(`conversation/${asked.conversationId}`);

    cleanup();
    render(<AskForHelpButton projectId={P1} sessionTypeId={null} origin="footer" asText />);
    fireEvent.click(screen.getByTestId('footer-ask-for-help'));
    fireEvent.click(await screen.findByTestId(`my-open-request-${mine.id}`));
    expect(h.openDock.mock.calls[1][0].toUrl()).toContain(`conversation/${mine.conversationId}`);
  });

  it("the footer's words open the same dialog, and a request asked there raises the number at once", async () => {
    const ticket = { conversation_id: 'ticket-1', kind: 'desk', title: 'Login fails', status: 'open', unread: 0 };
    let requests: unknown[] = [];
    vi.spyOn(dataManager, 'callAction').mockImplementation(((action: { name: string }) =>
      Promise.resolve(
        action.name === 'help-requests' ? { requests } : { desks: [], default_state: 'known' },
      )) as never);
    render(<AskForHelpButton projectId={P1} sessionTypeId={null} origin="footer" asText />);

    const words = screen.getByTestId('footer-ask-for-help');
    expect(words).toHaveTextContent(/^Ask for help$/);
    fireEvent.click(words);
    expect(await screen.findByTestId('ask-for-help-form')).toBeInTheDocument();
    requests = [ticket];
    fireEvent.click(screen.getByText('Cancel')); // the dialog closes the same way after a request is sent

    expect(await screen.findByTestId('footer-help-count')).toHaveTextContent('1');
    // The number is the length of the list behind it.
    fireEvent.click(screen.getByTestId('footer-ask-for-help'));
    expect(await screen.findByTestId('my-open-requests')).toHaveTextContent('Login fails');
  });

  it('keeps asking anew from the list', async () => {
    h.tasks = [helpTask()];
    render(<AskForHelpButton projectId={P1} sessionTypeId={null} origin="vibe" />);
    fireEvent.click(screen.getByTestId('vibe-assign-task'));
    fireEvent.click(await screen.findByTestId('needs-you-new'));
    expect(await screen.findByTestId('ask-for-help-form')).toBeInTheDocument();
  });
});

describe('AskForHelpDialog — asking again', () => {
  const renderWith = (email: string, task: Record<string, unknown> = {}, onOpenExisting = vi.fn()) => {
    const row = { task: helpTask(task), conversationId: 'c0000001-0000-4000-8000-000000000001' };
    render(
      <AskForHelpDialog
        open
        onOpenChange={() => {}}
        projectId={P1}
        sessionTypeId={null}
        origin="vibe"
        openTasks={[row]}
        onOpenExisting={onOpenExisting}
      />,
    );
    describeIt();
    pickPerson(email);
    return { row, onOpenExisting };
  };

  it('offers the open conversation with the same person (whatever the case of the email)', () => {
    const { row, onOpenExisting } = renderWith('Bob@X.com');

    fireEvent.click(screen.getByTestId('vibe-assign-open-existing'));

    expect(onOpenExisting).toHaveBeenCalledWith(row);
  });

  it('offers nothing for a request to the same person in another project', () => {
    renderWith('bob@x.com', { project_id: P2 });

    expect(screen.queryByTestId('vibe-assign-already-asked')).not.toBeInTheDocument();
  });

  it('offers nothing for someone not yet asked', () => {
    renderWith('carol@x.com');

    expect(screen.queryByTestId('vibe-assign-already-asked')).not.toBeInTheDocument();
  });

  /** Write what is wrong, run `before`, pick bob, send; returns the one `ask-for-help` call. */
  async function submit(before: () => void | Promise<void> = () => {}) {
    const calls: unknown[] = [];
    // eslint-disable-next-line @typescript-eslint/require-await -- the mock stands in for an async action
    vi.spyOn(dataManager, 'callAction').mockImplementation(async (info) => {
      if (info.name === 'ask-for-help') {
        calls.push(info.bodyParameters);
        return {
          conversation_id: 'conv-9',
          task_id: 't-9',
          message_id: 'm-9',
          delivery: { header: 'sent', body: null, failure: null },
          shared: true,
          context_shared: true,
        };
      }
      if (info.name === 'help-request-preview') return { title: 'Popout disabled', items: [] };
      return { desks: [], default_state: 'known' };
    });
    render(<AskForHelpDialog open onOpenChange={() => {}} projectId={P1} sessionTypeId={null} origin="vibe" />);
    describeIt();
    await before();
    pickPerson('bob@x.com');
    await waitFor(() => expect(screen.getByTestId('vibe-assign-submit')).toBeEnabled());
    act(() => {
      fireEvent.click(screen.getByTestId('vibe-assign-submit'));
    });
    await waitFor(() => expect(calls).toHaveLength(1));
    return calls[0];
  }

  it('asking a person is one request, to them, from this project; the server titles it', async () => {
    const body = (await submit()) as Record<string, unknown>;
    expect(body).toMatchObject({
      recipients: [{ kind: 'person', email: 'bob@x.com' }],
      text: 'Popout button is disabled',
      project_id: P1,
      origin: 'vibe',
      send: 'when_diagnosed',
    });
    expect(typeof body.conversation_id).toBe('string'); // the asker's id: a resend is the same request
  });

  it('runs the diagnosis and shares the context by default', async () => {
    const body = (await submit()) as Record<string, unknown>;
    expect(body).toMatchObject({ diagnose: true, share_context: true, left_out: [] });
  });

  it('unticking them asks without a diagnosis and keeps the context here', async () => {
    const body = (await submit(() => {
      fireEvent.click(screen.getByTestId('ask-for-help-run-diagnosis'));
      fireEvent.click(screen.getByTestId('ask-for-help-share-context'));
    })) as Record<string, unknown>;
    expect(body).toMatchObject({ diagnose: false, share_context: false });
  });

  it('a diagnosis already taken goes as it stands, and nothing is diagnosed again', async () => {
    const calls: Record<string, unknown>[] = [];
    // eslint-disable-next-line @typescript-eslint/require-await -- the mock stands in for an async action
    vi.spyOn(dataManager, 'callAction').mockImplementation(async (info) => {
      if (info.name === 'ask-for-help') {
        calls.push(info.bodyParameters as Record<string, unknown>);
        return {
          conversation_id: 'c',
          task_id: null,
          message_id: 'm',
          delivery: { header: 'sent', body: null, failure: null },
        };
      }
      if (info.name === 'help-request-preview') return { title: 'Hub down', items: [] };
      return { desks: [{ kind: 'desk', desk_project_id: 'd1', name: 'Support' }], default_state: 'known' };
    });
    render(
      <AskForHelpDialog
        open
        onOpenChange={() => {}}
        projectId={P1}
        origin="footer"
        diagnosisId="diag-1"
        initialTitle="Hub down"
      />,
    );
    await screen.findByTestId('ask-for-help-desks');
    fireEvent.click(screen.getByTestId('vibe-assign-submit'));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toMatchObject({
      diagnosis_id: 'diag-1',
      diagnose: false,
      recipients: [{ kind: 'desk', desk_project_id: 'd1' }],
    });
  });

  it('a file picked with "+" rides with the request', async () => {
    const shot = new File([new Uint8Array([1, 2, 3])], 'shot.png', { type: 'image/png' });
    const form = (await submit(() => {
      fireEvent.change(screen.getByTestId('vibe-assign-attach-input'), { target: { files: [shot] } });
    })) as FormData;

    expect(form.getAll('files').map((f) => (f as File).name)).toEqual(['shot.png']);
    expect(JSON.parse(form.get('request') as string).recipients[0].email).toBe('bob@x.com');
  });
});
