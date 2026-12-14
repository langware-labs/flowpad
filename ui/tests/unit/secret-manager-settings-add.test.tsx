/** The deploy dialog's secret-manager settings add a vault in place, then the project's vaults are read again. */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@src/components/credentials/SecretVaultPicker', () => ({
  SecretVaultPicker: ({ onDone }: { onDone: () => void }) => <button onClick={onDone}>picked</button>,
}));

import { SecretManagerSettingsCard } from '@src/components/assets/editor/agent-profile/SecretManagerSettingsCard';

afterEach(cleanup);

describe('Secret manager settings', () => {
  it('adds a vault with the picker and asks for the vaults again', () => {
    const onAdded = vi.fn();
    render(<SecretManagerSettingsCard projectId="p" vaults={[]} onAdded={onAdded} onDone={vi.fn()} />);
    fireEvent.click(screen.getByTestId('secret-manager-settings-add'));
    fireEvent.click(screen.getByText('picked'));
    expect(onAdded).toHaveBeenCalledOnce();
    expect(screen.getByTestId('secret-manager-settings')).toBeInTheDocument();
  });
});
