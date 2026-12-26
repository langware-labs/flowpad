/** What a conversation shows while an agent starts, works, or could not start (`FlowMessage.handling_*`). */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { dataManager, FlowMessage, TypeId } from '@sdk';
import { afterEach, expect, it, vi } from 'vitest';
import { AgentWorkLines } from '@src/components/conversation/AgentWorkLines';

const ID = '550e8400-e29b-41d4-a716-446655440012';
const mark = (fields: object) =>
  new FlowMessage({
    id: ID,
    text: 'hi',
    sender_id: 'u',
    handling_by: 'Store helper',
    handling_at: new Date().toISOString(),
    ...fields,
  } as never);
const show = (...messages: FlowMessage[]) => render(<AgentWorkLines conversationId={ID} messages={messages} />);

afterEach(cleanup);

it.each([
  [{ handling_state: 'starting' }, 'Starting Store helper'],
  [{ handling_state: 'working' }, 'Store helper is working'],
  [{ handling_state: 'working', handling_doing: 'file_read', handling_detail: 'orders.csv' }, 'Readingorders.csv'],
])('says what the agent does: %o', (fields, text) => {
  show(mark(fields));
  expect(screen.getByTestId('chat-activity-line').textContent).toContain(text);
});

it('an agent that could not start is asked again for the same message', () => {
  const call = vi.spyOn(dataManager, 'callAction').mockResolvedValue({} as never);
  show(mark({ handling_state: 'failed', handling_at: null }));
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(call.mock.calls[0][0].bodyParameters).toEqual({ flow_message_id: ID });
});

it('an answered message, which arrives without the mark, shows no line', () => {
  const ref = (dataManager as any).getRef(new TypeId('flow_message', ID));
  Object.assign(ref, { entity: mark({ handling_state: 'working', handling_doing: 'file_read' }), status: 'READY' });
  (dataManager as any).onDataOp(`flow_message-${ID}`, 'update', { type: 'flow_message', id: ID, sender_id: 'u' });
  show(ref.entity);
  expect(screen.queryByTestId('chat-activity-line')).toBeNull();
});
