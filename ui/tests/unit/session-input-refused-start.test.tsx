import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';

import { SessionInput } from '@src/components/session-input/session-input';

afterEach(cleanup);

it.each([
  [false, 'Write the release notes'],
  [true, ''],
])('when a start resolves to %s the box holds "%s"', async (started, left) => {
  render(<SessionInput onSubmit={() => Promise.resolve(started)} />);
  const box = screen.getByRole<HTMLTextAreaElement>('textbox');
  fireEvent.change(box, { target: { value: 'Write the release notes' } });
  await act(async () => fireEvent.click(screen.getByTestId('session-input-submit')));
  expect(box.value).toBe(left);
});
