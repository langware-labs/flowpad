import '@testing-library/jest-dom/vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import apiClient from '@sdk/client';

import { VersionPopover } from '@src/components/version-popover/version-popover';

vi.mock('@src/navigation/useDockNavigation', async (original) => ({
  ...(await original<object>()),
  useNavigationActions: () => ({}),
}));

const INSTALLED = '0.2.308';

afterEach(() => {
  vi.restoreAllMocks();
  delete (window as { electronAPI?: unknown }).electronAPI;
});

it('desktop: a release that "Check again" finds comes with its upgrade button', async () => {
  let newer: string | false = false;
  vi.spyOn(apiClient, 'get').mockImplementation(() =>
    Promise.resolve({ pypi: { current: INSTALLED, latest: newer || INSTALLED, update_available: Boolean(newer) } }),
  );
  const getEngineUpgradeTarget = vi.fn(() => Promise.resolve(newer));
  Object.assign(window, { electronAPI: { upgradeFlowpad: vi.fn(), getEngineUpgradeTarget } });

  render(<VersionPopover currentVersion={INSTALLED} />);
  fireEvent.click(screen.getByTestId('version-popover-trigger'));
  await waitFor(() => expect(screen.getByLabelText('Check again')).toBeEnabled());
  await waitFor(() => expect(getEngineUpgradeTarget).toHaveBeenCalled());
  expect(screen.queryByTestId('version-upgrade-button')).toBeNull();

  newer = '0.2.309'; // released while the popover is open
  fireEvent.click(screen.getByLabelText('Check again'));

  expect(await screen.findByText('Update available')).toBeInTheDocument();
  expect(await screen.findByTestId('version-upgrade-button')).toHaveTextContent('Upgrade to v0.2.309');
});
