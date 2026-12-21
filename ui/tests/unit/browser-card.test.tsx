import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import type { IBrowser } from '@sdk';
import { BrowserCard } from '@src/components/browser/BrowserCard';

const row = { id: 'canary:chrome_debug-default', name: 'Chrome debug', owner: 'flowpad', profile: 'chrome_debug-default' } as IBrowser;

describe('the browser card', () => {
  it("shows a browser's status, profile, tabs and uses, and runs the action its state offers", () => {
    const show = vi.fn();
    render(
      <BrowserCard
        name="Chrome debug"
        row={row}
        health="connected"
        statusText="Connected"
        tabs={[{ host: 'web.whatsapp.com', title: 'WhatsApp' }]}
        uses={[{ name: 'WhatsApp Web', words: 'signed in', ok: true }]}
        actions={[{ label: 'Show tab', run: show, primary: true, testid: 'browser-card-show' }]}
      />,
    );
    expect(screen.getByTestId('browser-card').dataset.health).toBe('connected');
    expect(screen.getByTestId('browser-card-status').textContent).toContain('Connected');
    expect(screen.getByTestId('browser-card-tabs').textContent).toBe('WhatsApp');
    expect(screen.getByText("Flowpad's own profile")).toBeTruthy();
    expect(screen.getByText('WhatsApp Web · signed in')).toBeTruthy();
    fireEvent.click(screen.getByTestId('browser-card-show'));
    expect(show).toHaveBeenCalledOnce();
  });

  it("says when a browser's tabs cannot be listed, and marks a use that fails", () => {
    render(
      <BrowserCard
        name="Work"
        row={{ ...row, owner: 'user', profile: 'Profile 1' } as IBrowser}
        health="error"
        statusText="Not signed in"
        tabs={null}
        uses={[{ name: 'LinkedIn', words: 'Not signed in', ok: false }]}
        actions={[]}
      />,
    );
    expect(screen.getByTestId('browser-card-tabs').textContent).toBe('—');
    expect(screen.getByText('Profile 1')).toBeTruthy();
    expect(screen.getByText('LinkedIn · Not signed in').className).toContain('text-red-500');
  });
});
