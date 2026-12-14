/**
 * A user pastes `sm.get_secret(<ENV VAR NAME>)` into the chat. The bubble is drawn by ExecutionMessage
 * (isUser) -> MarkdownView, whose rehypeRaw reads `<ENV VAR NAME>` as an HTML tag and rehypeSanitize then
 * drops it — the placeholder disappears from the user's own message. It must show exactly as typed.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { FlowData, FlowElementTypes } from '@sdk';
import ExecutionMessage from '@src/components/entity-execution-panel/execution-message/execution-message';

const TEXT = 'sm.get_secret(<ENV VAR NAME>)\nuse the secret manager on the <other side>, given the <env name>';

afterEach(cleanup);

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.typed_angle_placeholders.rules: FAILING? a user's <placeholder>
//       vanished - read this tag's rules before touching MarkdownView's rawHtml
// flowpad:endcapsule tag
describe('ExecutionMessage — a user message', () => {
  it('keeps <angle placeholders> as typed', () => {
    const flowData = new FlowData(FlowElementTypes.USER_MESSAGE, TEXT, { i: '1', t: Date.now(), role: 'user' });
    const { container } = render(<ExecutionMessage flowData={flowData} isUser />);
    const shown = container.textContent ?? '';
    expect(shown).toContain('<ENV VAR NAME>');
    expect(shown).toContain('<other side>');
    expect(shown).toContain('<env name>');
  });
});
