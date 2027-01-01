import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FlowMessage, RemoteWorkerSession, RemoteWorkerSessionStatus } from '@sdk';

vi.mock('@sdk/react/hooks', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@sdk/react/hooks')>();
  return { ...actual, useAuth: vi.fn(), useEntitiesQuery: vi.fn() };
});
vi.mock('@src/hooks/entity-hooks/useEntity', () => ({ useEntity: vi.fn() }));
vi.mock('@src/components/conversation/MessageComposer', () => ({
  MessageComposer: (props: { draft?: unknown; liveSessionId?: string }) => (
    <div data-testid={props.draft ? 'mock-draft-composer' : 'mock-composer'} data-session={props.liveSessionId ?? ''} />
  ),
}));
vi.mock('@src/components/conversation/ConversationHeaderSession', () => ({
  ConversationHeaderSession: (props: { testIdPrefix?: string; launchOnly?: boolean }) => (
    <div data-testid={`${props.testIdPrefix}-launch-toolbar`} data-launch-only={String(!!props.launchOnly)} />
  ),
}));

import { useAuth, useEntitiesQuery } from '@sdk/react/hooks';
import { useEntity } from '@src/hooks/entity-hooks/useEntity';
import { LiveSessionView } from '@src/components/collaboration/LiveSessionView';
import { sessionTitle } from '@src/components/conversation/session-turns';

const SID = 'a1a1a1a1-0000-4000-8000-000000000001';
const HOST = 'a0a0a0a0-0000-4000-8000-000000000002';
const GUEST = 'b0b0b0b0-0000-4000-8000-000000000003';
const START = 'f1f1f1f1-0000-4000-8000-000000000004';

function session(over: Partial<RemoteWorkerSession> = {}) {
  return new RemoteWorkerSession({
    id: SID,
    conversation_id: 'c0c0c0c0-0000-4000-8000-000000000005',
    status: RemoteWorkerSessionStatus.IDLE,
    host_user_id: HOST,
    guest_user_id: GUEST,
    host_name: 'Sam',
    guest_name: 'Dana',
    starting_message_id: START,
    project_id: 'd0d0d0d0-0000-4000-8000-000000000006',
    ...over,
  } as Partial<RemoteWorkerSession>);
}

const promptMsg = (id: string, text: string, over: Partial<FlowMessage> = {}) =>
  new FlowMessage({
    id,
    remote_worker_session_id: SID,
    attachment: [{ attachment_type: 'prompt', data: text }],
    ...over,
  } as Partial<FlowMessage>);
const replyMsg = (id: string, text: string, over: Partial<FlowMessage> = {}) =>
  new FlowMessage({
    id,
    remote_worker_session_id: SID,
    attachment: [{ attachment_type: 'type_id', data: 'prompt_completion-r1', prompt_preview: text }],
    ...over,
  } as Partial<FlowMessage>);

function arrange(s: RemoteWorkerSession, messages: FlowMessage[], viewer: string) {
  vi.mocked(useEntity).mockReturnValue({ data: s, refetch: vi.fn() } as never);
  vi.mocked(useEntitiesQuery).mockReturnValue({ data: messages } as never);
  vi.mocked(useAuth).mockReturnValue({ cloudUser: { id: viewer } } as never);
}

describe('LiveSessionView header', () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(() => cleanup());

  it.each([RemoteWorkerSessionStatus.PENDING, RemoteWorkerSessionStatus.IDLE])(
    'a teammate who is neither side only reads a %s session',
    (status) => {
      arrange(session({ status }), [], 'e0e0e0e0-0000-4000-8000-000000000009');
      render(<LiveSessionView sessionId={SID} />, { wrapper: MemoryRouter });
      expect(screen.getByTestId('live-session-status-line').textContent).toContain('Sam');
      for (const id of ['approve', 'decline', 'cancel-request', 'disconnect', 'reply-policy', 'role'])
        expect(screen.queryByTestId(`live-session-${id}`)).toBeNull();
      expect(screen.queryByTestId('mock-composer')).toBeNull();
    },
  );

  it('titles the session after the prompt that opened it', () => {
    arrange(
      session(),
      [
        promptMsg(START, 'Run flow index status\nand summarize'),
        promptMsg('f2f2f2f2-0000-4000-8000-000000000007', 'why?'),
      ],
      GUEST,
    );
    render(
      <MemoryRouter>
        <LiveSessionView sessionId={SID} />
      </MemoryRouter>,
    );
    expect(screen.getByTestId('live-session-title').textContent).toBe('Run flow index status');
    // the message menu's "start a worker on this message", beside Disconnect
    expect(screen.getByTestId('live-session-launch-toolbar')).toBeTruthy();
  });

  it('neither side is offered a way to auto-approve future sessions; both see the reply-policy select', () => {
    arrange(session(), [promptMsg(START, 'go')], HOST);
    render(
      <MemoryRouter>
        <LiveSessionView sessionId={SID} />
      </MemoryRouter>,
    );
    expect(screen.queryByTestId('live-session-standing-grant')).toBeNull();
    // between turns the host reads what the session is doing, not the raw "idle"
    expect(screen.getByText(/on your machine · waiting for instructions/)).toBeTruthy();
    expect(screen.queryByText(/auto-approve/i)).toBeNull();
    expect(screen.getByTestId('live-session-reply-policy')).toBeTruthy();
    expect(screen.queryByTestId('live-session-pause')).toBeNull();
    cleanup();
    arrange(session(), [promptMsg(START, 'go')], GUEST);
    render(
      <MemoryRouter>
        <LiveSessionView sessionId={SID} />
      </MemoryRouter>,
    );
    expect(screen.queryByTestId('live-session-standing-grant')).toBeNull();
    expect(screen.getByTestId('live-session-reply-policy')).toBeTruthy();
  });

  it('a review draft reply renders the draft composer for the host, a sent reply renders as a line', () => {
    arrange(
      session({ reply_policy: 'review' }),
      [
        promptMsg(START, 'go'),
        replyMsg('e0e0e0e0-0000-4000-8000-000000000008', 'draft answer', { delivery_status: 'draft' }),
      ],
      HOST,
    );
    render(
      <MemoryRouter>
        <LiveSessionView sessionId={SID} />
      </MemoryRouter>,
    );
    expect(screen.getByTestId('live-session-review-draft')).toBeTruthy();
    expect(screen.getByTestId('mock-draft-composer')).toBeTruthy();
    cleanup();
    arrange(
      session(),
      [promptMsg(START, 'go'), replyMsg('e1e1e1e1-0000-4000-8000-000000000009', 'sent answer')],
      GUEST,
    );
    render(
      <MemoryRouter>
        <LiveSessionView sessionId={SID} />
      </MemoryRouter>,
    );
    const reply = screen.getByTestId('live-session-reply');
    // Rendered as markdown, not a raw <pre>.
    expect(reply.querySelector('[data-testid="live-session-reply-body"]')?.textContent?.trim()).toBe('sent answer');
    expect(reply.querySelector('pre')).toBeNull();
    // Which side it came from is said on the reply itself.
    expect(reply.getAttribute('data-side')).toMatch(/^(local|remote)$/);
    expect(reply.textContent).toContain('Claude Code');
    expect(screen.getByTestId('mock-composer').getAttribute('data-session')).toBe(SID);
  });

  it('sessionTitle keeps the first line, truncated', () => {
    expect(sessionTitle('a\nb')).toBe('a');
    expect(sessionTitle('x'.repeat(100), 10)).toBe('xxxxxxxxx…');
  });
});
