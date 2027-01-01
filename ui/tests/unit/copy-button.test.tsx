/** The one copy control: a click replaces glyph and label with "Copied" for a moment — only if it copied. */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const copyToClipboard = vi.hoisted(() => vi.fn());
vi.mock('@sdk', () => ({ copyToClipboard }));

import { CopyButton } from '@src/components/ui/copy-button';

const click = () => act(async () => void fireEvent.click(screen.getByTestId('copy')));

describe('CopyButton', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it.each([undefined, 'Copy link'])('shows Copied, then goes back (label: %s)', async (label) => {
    copyToClipboard.mockResolvedValue(true);
    render(<CopyButton value={() => 'text'} testId="copy" title="Copy it" label={label} />);
    await click();
    expect(copyToClipboard).toHaveBeenCalledWith('text');
    expect(screen.getByTestId('copy').textContent).toBe('Copied');
    act(() => void vi.advanceTimersByTime(1500));
    expect(screen.getByTestId('copy').textContent).toBe(label ?? '');
  });

  it('does not say Copied when the clipboard refused', async () => {
    copyToClipboard.mockResolvedValue(false);
    render(<CopyButton value="text" testId="copy" title="Copy it" />);
    await click();
    expect(screen.getByTestId('copy').textContent).toBe('');
  });
});
