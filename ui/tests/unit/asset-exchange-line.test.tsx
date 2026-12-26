/**
 * An asset's line says one thing and offers one thing, in the words of the approved design. It asks nothing about
 * what the asset is for.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { AssetExchange, dataContext, type AssetExchangeLine as Line, type FlowMessage } from '@sdk';

const state = vi.hoisted(() => ({ messages: [] as unknown[], openDock: vi.fn() }));
vi.mock('@src/components/contact-picker/use-contacts', () => ({ useContacts: () => ({ contacts: [] }) }));
vi.mock('@src/components/conversation/useLocalUser', () => ({ useLocalUser: () => ({ localUser: null }) }));
vi.mock('@src/components/conversation/conversation-messages-query', () => ({ useConversationMessages: () => state.messages }));
vi.mock('@src/hooks/entity-hooks', () => ({ useEntity: () => ({ data: null, notFound: false }) }));
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: { openDock: state.openDock } }) }));
vi.mock('@sdk/react/hooks', async (original) => ({ ...(await original<object>()), useAuth: () => ({ cloudUser: null }) }));

import { AssetExchangeLine, AssetExchangePinned } from '@src/components/asset-exchange/AssetExchangeLine';
import { useAssetExchange } from '@src/components/asset-exchange/use-asset-exchange';

const CID = '33333333-3333-4333-8333-333333333333';
const APP = 'micro_app-11111111-1111-4111-8111-111111111111';
const [noa, omer, me] = [
  { id: 'noa', name: 'Noa Bar', me: false },
  { id: 'omer', name: 'Omer Katz', me: false },
  { id: 'me', name: 'Dana Levi', me: true },
];
const line = (more: Partial<Line>): Line => ({
  asset: { typeid: APP, name: 'review-board', title: 'Review board' },
  needed: true,
  message_id: 'm1',
  state: 'not_found',
  local: '',
  source: '',
  source_name: '',
  removable: false,
  requesters: [],
  sent_to: [],
  shared_with: [],
  reason: '',
  ...more,
});
const here = { state: 'available', local: APP } as const;

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider>
);
const about = (kind: string, id: string, value: object, created_date: string) =>
  ({
    id,
    text: 'I need “Review board”.',
    created_date,
    attachment: [{ attachment_type: 'type_id', data: `${kind}-11111111-1111-4111-8111-111111111111`, prompt_preview: JSON.stringify(value) }],
  }) as unknown as FlowMessage;
const asset = { typeid: APP, name: 'review-board', title: 'Review board' };

beforeEach(() => {
  state.messages = [about('asset_need', 'm1', { asset }, '2026-12-01T10:00:00Z')];
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const STATES: [string, Partial<Line>, string, string[], boolean][] = [
  ['checking', { state: 'checking' }, 'Checking availability', [], true],
  ['published', { state: 'install', source: 'hub', source_name: 'Dana Levi' }, 'Published by Dana LeviInstall', ['Install'], true],
  ['sent here', { state: 'install', source: 'conversation', source_name: 'Dana Levi' }, 'Shared by Dana LeviInstall', ['Install'], true],
  ['nowhere', {}, 'Not foundRequest', ['Request'], true],
  ['asked', { state: 'requested', requesters: [me], sent_to: ['Dana Levi', 'Omer Katz'] }, 'Sent to Dana Levi and Omer KatzRequested', [], true],
  ['another asked', { requesters: [noa] }, 'NBNoa Bar requested this appRequest', ['Request'], true],
  ['both asked', { state: 'requested', requesters: [me, noa] }, 'NBDLNoa Bar and you requested this appRequested', [], true],
  ['I have it, they ask', { ...here, requesters: [noa, omer] }, 'NBOKNoa Bar and Omer Katz requested this appShare', ['Share'], true],
  ['I gave it', { ...here, shared_with: ['Noa Bar', 'Omer Katz'] }, 'Shared with Noa Bar and Omer KatzAvailableOpen', ['Open'], false],
  ['installing', { state: 'installing', source: 'conversation', source_name: 'Dana Levi' }, 'Shared by Dana LeviInstalling', [], true],
  ['failed', { state: 'failed', reason: 'the download stopped' }, 'Installation failed: the download stoppedRetry', ['Retry'], true],
  ['installed from here', { ...here, removable: true, source: 'hub', source_name: 'Dana Levi' }, 'Published by Dana LeviAvailableOpenRemove', ['Open', 'Remove'], false],
  ['had it already', here, 'AvailableOpen', ['Open'], false],
  ['only spoken of', { ...here, needed: false }, 'AvailableOpen', ['Open'], false],
];
it.each(STATES)('%s', async (_name, more, words, offers, pinned) => {
  const one = line(more);
  vi.spyOn(AssetExchange.prototype, 'list').mockResolvedValue([one]);
  const { container } = render(<AssetExchangeLine conversationId={CID} line={one} />, { wrapper });
  expect(container.textContent).toBe(`${one.needed ? 'Required app' : 'App'}: Review board${words}`);
  expect(within(container).queryAllByRole('button').filter((b) => !(b as HTMLButtonElement).disabled).map((b) => b.textContent)).toEqual(offers);
  cleanup();
  render(<AssetExchangePinned conversationId={CID} />, { wrapper });
  if (pinned) await screen.findByTestId('asset-exchange-line');
  else {
    await waitFor(() => expect(AssetExchange.prototype.list).toHaveBeenCalled());
    expect(screen.queryByTestId('asset-exchange-line')).toBeNull();
  }
});

it('asks for icons in the plural', () => {
  const icons = line({ asset: { ...asset, typeid: APP.replace('micro_app', 'icon_pack') }, requesters: [noa] });
  const { container } = render(<AssetExchangeLine conversationId={CID} line={icons} />, { wrapper });
  expect(container.textContent).toBe('Required icons: Review boardNBNoa Bar requested these iconsRequest');
});

it('a refusal is said on the line, and files git keeps out are shown before they are sent', async () => {
  const gives = line({ ...here, requesters: [noa] });
  vi.spyOn(AssetExchange.prototype, 'list').mockResolvedValue([gives]);
  const refused = (data: object, message: string) => ({ response: { status: 409, data: { message, data } } });
  const share = vi
    .spyOn(AssetExchange.prototype, 'share')
    .mockRejectedValueOnce(refused({}, 'you are no longer in this conversation'))
    .mockRejectedValueOnce(refused({ code: 'share_has_gitignored', gitignored: [{ type_id: APP, paths: ['.env'] }] }, 'private'))
    .mockResolvedValueOnce({ flow_message_id: 'm2' });
  render(<AssetExchangeLine conversationId={CID} line={gives} />, { wrapper });
  fireEvent.click(screen.getByText('Share'));
  await screen.findByText('you are no longer in this conversation');
  await waitFor(() => expect((screen.getByText('Share') as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByText('Share'));
  await screen.findByText(/\.env/);
  fireEvent.click(screen.getByText('Share anyway'));
  await waitFor(() => expect(share).toHaveBeenLastCalledWith(APP, { includeGitignored: true }));
  await waitFor(() => expect(screen.queryByText(/\.env/)).toBeNull());
});

it('a message is drawn by the line alone, unless its text is what the person wrote or no line was made of it', async () => {
  vi.spyOn(AssetExchange.prototype, 'list').mockResolvedValue([line({})]);
  const unknown = { ...asset, typeid: 'skill-22222222-2222-4222-8222-222222222222' };
  const messages = [
    about('asset_request', 'plain', { asset }, '2026-12-01T10:01:00Z'),
    about('asset_request', 'words', { asset, said: true }, '2026-12-01T10:02:00Z'),
    about('asset_request', 'broken', { asset: unknown }, '2026-12-01T10:03:00Z'),
    about('asset_request', 'garbage', { asset: { typeid: '<b>' } }, '2026-12-01T10:04:00Z'),
  ];
  state.messages = messages;
  const { result } = renderHook(() => useAssetExchange(CID), { wrapper });
  await waitFor(() => expect(result.current.lines).toHaveLength(1));
  expect(messages.map((m) => result.current.drawnByLine(m))).toEqual([true, false, false, false]);
});

it('a page with no machine behind it shows the asset, and where it can be installed', async () => {
  vi.spyOn(dataContext, 'caps', 'get').mockReturnValue({ ...dataContext.caps, localFiles: false });
  const list = vi.spyOn(AssetExchange.prototype, 'list');
  render(<AssetExchangePinned conversationId={CID} />, { wrapper });
  expect((await screen.findByTestId('asset-exchange-line')).textContent).toBe('Required app: Review boardInstall it from the Flowpad desktop app');
  expect(list).not.toHaveBeenCalled();
});

it('a conversation where nobody spoke of an asset asks nothing', () => {
  state.messages = [{ id: 'x', text: 'hello' }];
  const list = vi.spyOn(AssetExchange.prototype, 'list');
  render(<AssetExchangePinned conversationId={CID} />, { wrapper });
  expect(list).not.toHaveBeenCalled();
});
