/**
 * The automation mark on a Stream Inbox row: the session's button (where it stands + Open); its click opens
 * the session, while the row itself still opens the conversation.
 */
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup } from '@testing-library/react';
import { AgenticProcess, Conversation } from '@sdk';
import { TooltipProvider } from '@src/components/ui/tooltip';
import '@src/i18n-init';
import { i18n } from '@lingui/core';
import { I18nProvider } from '@lingui/react';

const openDock = vi.hoisted(() => vi.fn());
const openAgenticProcess = vi.hoisted(() => vi.fn());
vi.mock('@src/navigation/agentic-process-open', () => ({ openAgenticProcess }));
vi.mock('@sdk/react/hooks', () => ({
  useAuth: () => ({ cloudUser: { id: 'me-id', email: 'me@example.com' }, currentUser: null }),
  useCloudStatus: () => ({ isLoggedIn: true }),
}));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useCurrentDock: () => null,
  useDockNavigation: () => ({ navigation: { openDock, openDockOnThisPage: openDock }, currentDock: null }),
  useNavigationActions: () => ({ openDock }),
}));

import { ConversationListRow } from '@src/components/stream-inbox-view/StreamInboxView';

afterEach(() => {
  cleanup();
  openDock.mockClear();
  openAgenticProcess.mockClear();
});

function renderRow(mark?: AgenticProcess) {
  const conv = new Conversation({ id: '22222222-2222-4222-8222-222222222222', title: 'Charged twice for October', message_ids: '[]', updated_date: '2026-06-16T12:00:00Z' } as never);
  return render(
    <I18nProvider i18n={i18n}>
      <TooltipProvider>
        <ConversationListRow
          conv={conv}
          isFocused={false}
          onArchive={vi.fn()}
          onUnarchive={vi.fn()}
          onToggleRead={vi.fn()}
          onRequestDelete={vi.fn()}
          cloudUserId="me-id"
          onVisibilityChange={vi.fn()}
          attributionFor={() => null}
          known={() => ({ name: '', isMe: false, trusted: false })}
          refSetter={() => {}}
          automationMark={mark}
        />
      </TooltipProvider>
    </I18nProvider>,
  );
}

describe('Stream Inbox row automation mark', () => {
  it('shows nothing without a session', () => {
    renderRow();
    expect(screen.queryByTestId('stream-inbox-row-automation')).toBeNull();
  });

  it('is the session button: Working while it runs, Open alone once done, and it opens the session, not the row', () => {
    const { unmount } = renderRow(new AgenticProcess({ id: 'p-1', name: 'Billing helper', status: 'working' } as never));
    const mark = screen.getByTestId('stream-inbox-row-automation');
    expect(mark.textContent).toBe('WorkingOpen');
    expect(mark.getAttribute('data-status')).toBe('working');
    expect(mark.title).toContain('Billing helper');
    fireEvent.click(mark);
    expect(openAgenticProcess.mock.calls[0][0]).toBe('p-1');
    expect(openDock).not.toHaveBeenCalled();
    unmount();
    renderRow(new AgenticProcess({ id: 'p-1', name: 'Billing helper', status: 'ready.done' } as never));
    expect(screen.getByTestId('stream-inbox-row-automation').textContent).toBe('Open');
  });
});
