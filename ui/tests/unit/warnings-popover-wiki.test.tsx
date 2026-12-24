/**
 * "No harness found" startup warning, end to end through the real
 * `useWarnings` hook: with every harness CLI `not_installed` on the status record
 * the popover shows the warning, and clicking it opens the "Harness login
 * required" modal (no targetView navigation). The only stubs are the
 * status record and desktop-mode bootstrap env.
 *
 * NOTE ON THE CONTRACT: this warning used to open the "Install a harness" wiki
 * modal directly (ec5b92d3). The device-login flow (2bcc9349) deliberately
 * superseded that — both harness warnings now open the HarnessLoginModal,
 * which itself links not-installed rows to the same wiki page, so the wiki is
 * still reachable one level in. The assertions below track the CURRENT
 * contract; the wiki-modal store is still asserted, now as a negative, so a
 * regression back to the old routing is still caught.
 */
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ContextEntitiesEnum, dataContext, Project } from '@sdk';
import { useHarnessLoginStore } from '@src/components/harness-login/harness-login-store';
import { WarningsPopover } from '@src/components/warnings-popover/warnings-popover';
import { useWikiModalStore } from '@src/components/wiki-tip/wiki-modal';

const h = vi.hoisted(() => ({ install: 'not_installed' }));
// The status record, as the backend serves it once the boot sweep has looked: every CLI
// `h.install`. Funding is not read here (null), so only the install warning can fire.
vi.mock('@sdk/react/hooks/useLazyAsset', () => {
  // One record per `h.install`, as the real hook returns its cached value: a fresh object every render
  // would be a new dependency every render, and the warnings would recompute forever.
  const records = new Map<string, unknown>();
  const status = () => {
    if (!records.has(h.install)) {
      records.set(h.install, {
        harnesses: ['claude', 'codex', 'copilot', 'opencode'].map((w) => ({
          kind: `harness.${w}.cli`,
          install: h.install,
        })),
      });
    }
    return records.get(h.install);
  };
  return { useLazyAsset: (asset: string) => ({ data: asset === 'status' ? status() : null, isLoading: false }) };
});

const openTab = vi.fn();
vi.mock('@src/navigation', () => ({
  useDockNavigation: () => ({ navigation: { openTab } }),
}));

describe('WarningsPopover — no harness found', () => {
  beforeEach(() => {
    dataContext.bootstrapInfo = { env: { env_name: 'desktop' } };
    h.install = 'not_installed';
  });

  afterEach(() => {
    // Unmount before resetting shared state: a still-mounted popover would
    // re-write its computed warnings into dataContext after setWarnings([]).
    cleanup();
    vi.restoreAllMocks();
    dataContext.bootstrapInfo = null;
    dataContext.setWarnings([]);
    useWikiModalStore.setState({ open: false, wikiword: '' });
    useHarnessLoginStore.setState({ open: false });
    openTab.mockClear();
  });

  it('shows the warning and opens the Harness login modal on click', async () => {
    const user = userEvent.setup();
    render(<WarningsPopover />);

    await user.click(await screen.findByTestId('warnings-popover-trigger'));
    await user.click(await screen.findByText('No harness found'));

    await waitFor(() => {
      expect(useHarnessLoginStore.getState().open).toBe(true);
    });
    // The click is handled by the modal, never by tab navigation or the wiki
    // modal (the pre-2bcc9349 routing).
    expect(openTab).not.toHaveBeenCalled();
    expect(useWikiModalStore.getState().open).toBe(false);
  });

  it('stays quiet when a harness is available', async () => {
    h.install = 'installed';
    render(<WarningsPopover />);

    // Let the useWarnings effect write the computed list, then assert the
    // no-harness warning is not part of it.
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(dataContext.warnings.some((warning) => warning.id === 'no-harness')).toBe(false);
    expect(screen.queryByText('No harness found')).toBeNull();
  });
});

describe('WarningsPopover — dependency updates', () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    dataContext.bootstrapInfo = null;
    dataContext.setWarnings([]);
  });

  // The hub holds no checkouts and has no such action: asking it answered 400 on every project page.
  it.each([
    ['desktop', 1],
    ['hub', 0],
  ])('on the %s, a project asks %i time(s)', async (kind, times) => {
    const readiness = vi.spyOn(Project, 'setupRequirements').mockResolvedValue(null);
    const check = vi.spyOn(Project, 'checkDependencyUpdates').mockResolvedValue([]);
    dataContext.bootstrapInfo = { env: { env_name: kind }, runtime: { kind } } as never;
    const project = new Project({ id: crypto.randomUUID(), name: 'demo' });
    vi.spyOn(dataContext, 'getContextEntity').mockImplementation((key) =>
      key === ContextEntitiesEnum.CurrentProjectTypeId ? project : null,
    );
    render(<WarningsPopover />);
    await waitFor(() => expect(readiness).toHaveBeenCalled());
    expect(check).toHaveBeenCalledTimes(times);
  });
});
