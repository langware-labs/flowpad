/**
 * What an automation wrote says so wherever it is listed: `Automations : what it does : how it ended : name`, on the
 * Stream Inbox row (desktop and phone), on a person's row it answered privately, and in the title of the arrival notice.
 */
import { cleanup, render, screen } from '@testing-library/react';
import { TooltipProvider } from '@radix-ui/react-tooltip';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Conversation, dataManager, FlowMessage, type AutomationMark, type TypeId } from '@sdk';

const { phone } = vi.hoisted(() => ({ phone: { on: false } }));
vi.mock('@src/hooks/use-mobile', async (load) => ({
  ...(await load<typeof import('@src/hooks/use-mobile')>()),
  useIsMobile: () => phone.on,
}));
vi.mock('@src/components/tags/MessageTags', async (load) => ({
  ...(await load<typeof import('@src/components/tags/MessageTags')>()),
  MessageTags: () => null,
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() }, currentDock: null }),
  useNavigationActions: () => ({ openDock: vi.fn() }),
}));

import { AutomationPrefix, automationOf } from '@src/components/automations/AutomationPrefix';
import { NotificationTitle } from '@src/components/conversation/NotificationWidget';
import { ConversationListRow } from '@src/components/stream-inbox-view/StreamInboxView';

const CONVERSATION = '0d1f7c2e-5a4b-4c3d-9e8f-1a2b3c4d5e6f';
const MESSAGE = '5b0f6f1e-3c1a-4c55-9a51-3a0f7f0d6a11';
const FAILED: AutomationMark = {
  trigger_id: '8c2d4b7a-1e9f-4b3c-8d6e-2f4a5b6c7d81',
  name: 'Back up the notes folder',
  action: 'run_script',
  status: 'failed',
  why: 'This automation runs every day at 3:00 AM.',
  run_id: 'r-1',
};
const DONE: AutomationMark = { ...FAILED, name: 'Invoice helper', status: 'done' };

/** As the server sends it: what a row reads is what the SDK kept of it. */
const said = (over: Record<string, unknown> = {}) =>
  new FlowMessage({
    id: MESSAGE,
    conversation_id: CONVERSATION,
    kind: 'automation_result',
    text: 'The script stopped',
    sender_name: 'Me',
    automation: FAILED,
    ...over,
  } as never);

function serve(message: FlowMessage) {
  vi.spyOn(dataManager, 'getByTypeIdFromCache').mockImplementation(((t: TypeId) => (t.id === MESSAGE ? message : null)) as never);
  vi.spyOn(dataManager, 'subscribe').mockReturnValue(() => {});
  vi.spyOn(dataManager, 'getByTypeId').mockImplementation(((t: TypeId) => Promise.resolve(t.id === MESSAGE ? message : null)) as never);
}

function row(over: { automation?: boolean; privateAnswer?: AutomationMark } = {}) {
  const conv = new Conversation({
    id: CONVERSATION,
    title: over.automation ? FAILED.name : 'Invoice 2291',
    message_ids: JSON.stringify([{ typeid: `flow_message-${MESSAGE}`, ts: '2026-10-15T08:00:00+00:00' }]),
    message_count: 1,
    ...(over.automation ? { channel: 'automations', channel_source_id: `trigger-${FAILED.trigger_id}` } : {}),
  });
  render(
    <ConversationListRow
      conv={conv}
      revision="1"
      isFocused={false}
      cloudUserId={null}
      mobile={phone.on}
      privateAnswer={over.privateAnswer}
      attributionFor={() => null}
      known={() => ({ name: '', isMe: false, trusted: false })}
      refSetter={vi.fn()}
      onArchive={vi.fn()}
      onUnarchive={vi.fn()}
      onToggleRead={vi.fn()}
      onRequestDelete={vi.fn()}
      onVisibilityChange={vi.fn()}
    />,
    { wrapper: TooltipProvider },
  );
}
const text = (id: string) => screen.getByTestId(id).textContent;

beforeEach(() => void (phone.on = false));
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('what an automation wrote', () => {
  it('starts with what it does and how it ended; a run that went well says no outcome', () => {
    const { rerender } = render(<AutomationPrefix mark={FAILED} />);
    expect(text('automation-prefix')).toBe('Automations:Run script:Failed:');
    rerender(<AutomationPrefix mark={DONE} />);
    expect(text('automation-prefix')).toBe('Automations:Run script:');
    rerender(<AutomationPrefix mark={{ ...FAILED, action: null }} />);
    expect(text('automation-prefix'), 'deleted since').toBe('Automations:Failed:');
  });

  it('has no outcome once a person wrote after it, and a conversation no automation wrote in has none', () => {
    const person = said({ kind: 'user', automation: null });
    expect(automationOf(said(), said())).toMatchObject({ status: 'failed' });
    expect(automationOf(person, said())).toMatchObject({ name: FAILED.name, status: null });
    expect(automationOf(person, person)).toBeNull();
  });

  it('is a Stream Inbox row from Flowpad, on a phone with its outcome before the name', () => {
    serve(said());
    row({ automation: true });
    expect(text('stream-inbox-row-sender')).toContain('Flowpad');
    expect(text('stream-inbox-row-subject-line')).toBe(
      'Automations:Run script:Failed:Back up the notes folder—The script stopped',
    );
    cleanup();
    phone.on = true;
    row({ automation: true });
    expect(text('stream-inbox-row-sender')).toBe('Automations:Run script');
    expect(text('stream-inbox-row-subject-line')).toBe('Failed:Back up the notes folder');
  });

  it.each([false, true])("on a person's row says it answered privately, and the row stays theirs (phone: %s)", (on) => {
    phone.on = on;
    serve(said({ kind: 'user', automation: null, sender_name: 'Noa Barak', text: 'Invoice attached' }));
    row({ privateAnswer: DONE });
    expect(text('stream-inbox-row-sender')).toContain('Noa Barak');
    expect(text('stream-inbox-row-private-answer')).toContain('Automations:Run script:Invoice helper');
  });

  it("is the title of its arrival notice; a person's message keeps the notice's own", () => {
    const about = { kind: 'conversation.message', conversation: CONVERSATION, message: MESSAGE };
    serve(said());
    const { container } = render(<NotificationTitle about={about} title="as sent" />);
    expect(container.textContent).toBe('Automations:Run script:FailedBack up the notes folder');
    cleanup();
    serve(said({ kind: 'user', automation: null }));
    expect(render(<NotificationTitle about={about} title="Noa Barak" />).container.textContent).toBe('Noa Barak');
  });
});
