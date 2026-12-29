/**
 * A help request sent before its diagnosis ended keeps its words, and says live where the diagnosis stands: a sent
 * message never changes, so "on its way" written in it would stay there after the diagnosis arrived.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ messages: [] as unknown[] }));
vi.mock('@src/components/conversation/conversation-messages-query', () => ({
  useConversationMessages: () => h.messages,
}));

import { DiagnosisAvailability, FlowMessageKind, textBeforeDiagnosis } from '@sdk';
import { RequestDiagnosisStatus } from '@src/components/conversation/RequestDiagnosisStatus';

const request = { kind: FlowMessageKind.HELP_REQUEST, text: 'It froze\n\nDiagnosis: on its way', attachment: [] };
const diagnosis = (text: string) => ({ kind: FlowMessageKind.DIAGNOSIS, text, attachment: [] });
afterEach(cleanup);

describe('a help request sent before its diagnosis ended', () => {
  it.each([
    ['on its way while none arrived', [request], DiagnosisAvailability.ON_ITS_WAY],
    ['ready once it arrived', [request, diagnosis('Likely: the terminal')], DiagnosisAvailability.READY],
    [
      'could not run when it gave nothing',
      [request, diagnosis('The diagnosis could not run. You can still report it.')],
      DiagnosisAvailability.FAILED,
    ],
  ])('says %s', (_name, messages, availability) => {
    h.messages = messages;
    render(<RequestDiagnosisStatus conversationId="c1" />);
    expect(screen.getByTestId('diagnosis-availability')).toHaveAttribute('data-availability', availability);
  });

  it('drops only that line, and only from a request', () => {
    expect(textBeforeDiagnosis(request)).toBe('It froze');
    expect(textBeforeDiagnosis({ ...request, text: 'It froze\n\nDiagnosis: the disk is full' })).toBeNull();
    expect(textBeforeDiagnosis({ ...request, kind: FlowMessageKind.USER })).toBeNull();
  });
});
