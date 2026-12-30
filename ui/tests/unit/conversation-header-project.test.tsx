/** The conversation header's project: its chip when it has one, "Set project" when not; both change it. */
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  loaded: {} as Record<string, unknown>,
  remember: vi.fn(),
  select: vi.fn(),
  success: vi.fn(),
  error: vi.fn(),
}));
const CONVERSATION_ID = '77e82071-ae2e-4478-b9f0-7bf2e6d96e93';
const SHOP = { id: 'p-shop', displayName: 'shop-api', fs_storage_mount_path: '/w/shop-api' };
const WEB = { id: 'p-web', displayName: 'web-store', fs_storage_mount_path: '/w/web-store' };

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: {}, currentDock: { viewType: 'conversation', pointer: CONVERSATION_ID } }),
}));
vi.mock('@src/components/conversation/useConversation', () => ({
  // Signed out, the page is its header under the login overlay: all this needs.
  useConversation: () => ({ conversation: { id: CONVERSATION_ID }, ...h.loaded }),
}));
vi.mock('@src/components/conversation/apply-project-choice', () => ({ rememberProject: h.remember }));
vi.mock('@src/hooks/use-all-projects', () => ({
  useAllProjects: () => ({ projects: [SHOP, WEB].map((p) => ({ id: p.id, name: p.displayName, cwd: p.fs_storage_mount_path })) }),
}));
vi.mock('@src/components/project-selector/use-ensure-project', async (original) => ({
  ...(await original<object>()),
  useEnsureProject: () => (path: string) => Promise.resolve([SHOP, WEB].find((p) => p.fs_storage_mount_path === path)),
  selectProjectContext: h.select,
}));
vi.mock('@src/notifications', () => ({ notify: { success: h.success, error: h.error } }));

const { SidebarProvider } = await import('@src/components/ui/sidebar');
const { ConversationRoute } = await import('@src/components/conversation/ConversationRoute');
const show = (loaded: Record<string, unknown>) => {
  h.loaded = loaded;
  render(
    <SidebarProvider>
      <ConversationRoute />
    </SidebarProvider>,
  );
};
const pick = async (name: string) => {
  await userEvent.click(screen.getByTestId('conversation-project'));
  await userEvent.click(await screen.findByText(name));
};

beforeEach(() => {
  vi.clearAllMocks();
  h.remember.mockResolvedValue(true);
});
afterEach(cleanup);

describe("the conversation header's project", () => {
  it('names the project, and pressing it moves the conversation to another', async () => {
    show({ project: SHOP });
    expect(screen.getByTestId('conversation-project').textContent).toBe('shop-api');
    await pick('web-store');
    await waitFor(() => expect(h.success).toHaveBeenCalled());
    expect(h.remember).toHaveBeenCalledWith(expect.objectContaining({ conversation: { id: CONVERSATION_ID } }), WEB);
    expect(h.select).toHaveBeenCalledWith(WEB);
  });

  it('offers to set one when there is none, and nothing while it is still loading', () => {
    show({ project: null });
    expect(screen.getByTestId('conversation-project').textContent).toBe('Set project');
    cleanup();
    show({ project: undefined });
    expect(screen.queryByTestId('conversation-project')).toBeNull();
  });

  it('only names the project when the task lives in its folder: the folder decides', () => {
    show({ project: SHOP, task: { asset_ref: '/w/shop-api/agentic-assets/task/t' } });
    const chip = screen.getByTestId<HTMLButtonElement>('conversation-project');
    expect([chip.textContent, chip.disabled]).toEqual(['shop-api', true]);
  });

  it('says it failed when the conversation did not move', async () => {
    h.remember.mockResolvedValue(false);
    show({ project: SHOP });
    await pick('web-store');
    await waitFor(() => expect(h.error).toHaveBeenCalled());
    expect(h.success).not.toHaveBeenCalled();
    expect(h.select).not.toHaveBeenCalled();
  });
});
