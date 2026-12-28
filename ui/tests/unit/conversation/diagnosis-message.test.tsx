/**
 * A diagnosis is sent under the id of the person whose machine ran it, but they did not write it; and the header that
 * floats over a follow-up message never covers the words its text starts with.
 */
import { cleanup, render } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DIAGNOSIS_FILE, FlowMessageKind, HELP_REQUEST_FILE, type FlowMessage } from '@sdk/entities/flow-message';

const h = vi.hoisted(() => ({ dir: 'rtl' }));
vi.mock('@src/contexts/locale-context', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useLocaleInfo: () => ({ code: h.dir === 'rtl' ? 'he' : 'en-US', dir: h.dir }),
}));

const { messageSummary } = await import('@src/components/conversation/ChannelMessageExtras');
const { MessageBubble } = await import('@src/components/conversation/MessageBubble');
const { diagnosisSenderName } = await import('@src/components/conversation/participant-display');

const carrying = (...files: string[]) => files.map((f) => ({ attachment_type: 'FILE', data: `data/${f}` }));
const sent = (over: object) => ({ sender_id: 'u1', sender_name: 'Shani', text: 'Likely: …', ...over }) as FlowMessage;

describe('who a diagnosis is from', () => {
  it.each([
    ['a diagnosis', sent({ kind: FlowMessageKind.DIAGNOSIS }), 'Flowpad Diagnosis'],
    ['a diagnosis whose kind the hub dropped', sent({ attachment: carrying(DIAGNOSIS_FILE) }), 'Flowpad Diagnosis'],
    ['a request that took its diagnosis in', sent({ attachment: carrying(HELP_REQUEST_FILE, DIAGNOSIS_FILE) }), null],
    ['what the person wrote', sent({ kind: FlowMessageKind.USER }), null],
  ])('%s', (_name, fm, name) => {
    expect(diagnosisSenderName(fm)).toBe(name);
    expect(messageSummary(fm, 'Someone').sender).toBe(name ?? 'Shani');
  });
});

describe('the header over a follow-up message', () => {
  afterEach(cleanup);
  it.each([
    ['rtl', 'Close that terminal tab', 'right-1'],
    ['rtl', 'סגרי את הטאב', 'left-1'],
    ['ltr', 'Close that terminal tab', 'right-1'],
    ['ltr', 'סגרי את הטאב', 'left-1'],
  ])('in a %s interface, over "%s", sits at %s', (dir, content, side) => {
    h.dir = dir;
    const message = { role: 'recipient' as const, content, sender_id: 'u1', timestamp: '2026-12-28T13:00:00Z' };
    const { container } = render(
      <MemoryRouter>
        <MessageBubble message={message} senderName="Shani" continuation />
      </MemoryRouter>,
    );
    expect(container.querySelector('.absolute.top-0')?.classList).toContain(side);
  });
});
