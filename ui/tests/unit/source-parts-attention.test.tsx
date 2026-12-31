/** What a source's own row says beside its error's chip: what is left of its setup, and the button that finishes it. */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { fakeSource } from './fake-source';

vi.mock('@src/notifications', () => ({ notify: { error: vi.fn(), success: vi.fn(), info: vi.fn() } }));
vi.mock('@src/components/setup-wizard/SetupStagesButton', () => ({ SetupStagesButton: () => null }));
vi.mock('@src/components/data-sources/SourceMenu', () => ({ SourceMenu: () => null }));
vi.mock('@src/components/data-sources/ChannelRouteControl', () => ({ ChannelRouteControl: () => null }));

import { SourceSetupDetails } from '@src/components/data-sources/source-parts';

const fake = (fields: Parameters<typeof fakeSource>[2]) => fakeSource('s', 'gmail', fields);

describe('a source in setup', () => {
  afterEach(cleanup);

  it('shows its own note; one that listens, is paused, stopped or tries again shows none', () => {
    const owed = fake({ status: 'setup', setup_detail: 'Invite the bot.' });
    const { container, rerender } = render(<SourceSetupDetails source={owed} />);
    expect(container.textContent).toBe('Invite the bot.');
    for (const fields of [{}, { status: 'disabled' }, { health: 'config_error' }, { health: 'transient_error' }]) {
      rerender(<SourceSetupDetails source={fake(fields)} />);
      expect(container.textContent).toBe('');
    }
  });
});

describe('a source whose sign-in was refused', () => {
  afterEach(cleanup);

  it('offers Reconnect; a source never signed in offers Set up', async () => {
    const { SourceSetupButton } = await import('@src/components/data-sources/SourceSetupButton');
    const need = (state: string) => [{ kind: 'connection', name: 'google', state }];
    const refused = fake({ status: 'setup', setup_needs: need('refused') });
    const fresh = fakeSource('t', 'gmail', { status: 'setup', setup_needs: need('unverified') });
    render(<><SourceSetupButton source={refused} /><SourceSetupButton source={fresh} /></>);
    expect(screen.getByTestId(`source-setup-${refused.id}`).textContent).toBe('Reconnect');
    expect(screen.getByTestId(`source-setup-${fresh.id}`).textContent).toBe('Set up');
  });
});
