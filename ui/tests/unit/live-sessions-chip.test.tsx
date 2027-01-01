/** The footer Live chip lists only sessions the viewer is in — not a teammate's session that
 *  a shared help-desk ticket also stores on this machine. */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { RemoteWorkerSession } from '@sdk';

const ME = 'a6ead70d-b3e0-40dc-b1ea-51958a18183b';
const HOST = '49420c72-09d3-4a7d-beca-3707ff569890';
const OTHER = '090ffc4d-af90-4d74-9514-aa8650abca7a';
const now = new Date().toISOString();
const session = (id: string, guest: string, guestName: string) =>
  new RemoteWorkerSession({
    id, host_user_id: HOST, guest_user_id: guest, host_name: 'Host', guest_name: guestName,
    status: 'pending', started_at: now, last_activity_at: now,
  } as never);
const rows = [
  session('9b85c7ee-e696-4d64-8206-ae4192c8f1a1', ME, 'Me'),
  session('f2998651-26c8-4107-8e73-ffe26f60e876', OTHER, 'Teammate'),
];

vi.mock('@src/hooks/entity-hooks', () => ({ useEntitiesQuery: () => ({ data: rows }) }));
vi.mock('@sdk/react/hooks', () => ({ useAuth: () => ({ cloudUser: { id: ME } }) }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: () => undefined } }),
  useNavigationActions: () => ({ openDock: () => undefined }),
}));

import { LiveSessionsChip } from '@src/components/footer/LiveSessionsChip';

afterEach(cleanup);

it("lists the viewer's own session and not a session they only observe", () => {
  render(<LiveSessionsChip />);
  fireEvent.click(screen.getByTestId('footer-live-sessions'));
  const texts = screen.getAllByTestId('footer-live-session-row').map((r) => r.textContent ?? '');
  expect(texts).toHaveLength(1);
  expect(texts[0]).toContain('Me → Host');
});
