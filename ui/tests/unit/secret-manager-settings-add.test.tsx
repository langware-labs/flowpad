/** The deploy dialog's secret-manager settings: every vault as its row, and one added in place. */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@src/components/credentials/SecretVaultPicker', () => ({
  SecretVaultPicker: ({ onDone }: { onDone: () => void }) => <button onClick={onDone}>picked</button>,
}));
vi.mock('@src/components/credentials/VaultRow', () => ({
  VaultRow: ({ vault, siblings }: { vault: { name: string }; siblings: number }) => (
    <div data-testid="row">{`${vault.name} of ${siblings}`}</div>
  ),
}));

import { SecretManagerSettingsCard } from '@src/components/assets/editor/agent-profile/SecretManagerSettingsCard';

afterEach(cleanup);

describe('Secret manager settings', () => {
  it('shows each vault as its row, adds one with the picker and asks for the vaults again', () => {
    const onAdded = vi.fn();
    const vaults = [{ name: 'acme-prod' }, { name: 'acme-dev' }] as never[];
    render(<SecretManagerSettingsCard projectId="p" vaults={vaults} onAdded={onAdded} onDone={vi.fn()} />);
    expect(screen.getAllByTestId('row').map((r) => r.textContent)).toEqual(['acme-prod of 2', 'acme-dev of 2']);
    fireEvent.click(screen.getByTestId('secret-manager-settings-add'));
    fireEvent.click(screen.getByText('picked'));
    expect(onAdded).toHaveBeenCalledOnce();
    expect(screen.getByTestId('secret-manager-settings')).toBeInTheDocument();
  });
});
