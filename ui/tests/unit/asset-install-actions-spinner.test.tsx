/**
 * A received copy offers Install in project and Install global; while one installs, only the clicked button spins
 * (the other just disables). One shared busy flag once spun both.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import { MessageAttachment } from '@sdk';

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() }, currentDock: null }),
  useCurrentDock: () => null,
  useIsHomeSurface: () => false,
}));

const { AssetInstallActions } = await import('@src/components/conversation/asset-review/AssetInstallActions');

afterEach(cleanup);

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.install_button_spinner.rules: FAILING? read this tag's rules before
//       touching AssetInstallActions' busyAction or ScopeButton's spinner
// flowpad:endcapsule tag
it('only the clicked install button spins', () => {
  const ma = new MessageAttachment({
    id: '44444444-4444-4444-8444-444444444444',
    asset_type: 'skill',
    asset_id: '55555555-5555-4555-8555-555555555555',
    name: 'skill-plain',
    transfer_mode: 'copy',
    user_scope_allowed: true,
  } as Partial<MessageAttachment>);
  vi.spyOn(MessageAttachment.prototype, 'install').mockImplementation(() => new Promise(() => {}));

  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <AssetInstallActions attachment={ma} />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  fireEvent.click(screen.getByTestId('asset-install-global'));
  const global = screen.getByTestId('asset-install-global');
  const project = screen.getByTestId('asset-install-project');
  expect(global.querySelector('.animate-spin')).not.toBeNull();
  expect(project.querySelector('.animate-spin')).toBeNull();
  expect(project).toBeDisabled();
});
