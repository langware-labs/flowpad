/**
 * Remote control as the phone sees it, worded as the approved mock `remote-control-phone`: the
 * machine card's line (Locked + Unlock / Disconnected / "This phone is not approved"), the unlock
 * sheet (1, 3, 10 or 24 hours), the conversation's strip (open, and each way it got locked), the
 * page a scanned code opens, and how the page follows what the machine answers.
 */
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const sdk = vi.hoisted(() => ({
  status: vi.fn(),
  lock: vi.fn(),
  unlockWithPasskey: vi.fn(),
  conversation: vi.fn(),
  offerThisDevice: vi.fn(),
  deviceKey: vi.fn(),
}));
vi.mock('@sdk', () => ({
  remoteAccess: sdk,
  deviceKey: sdk.deviceKey,
  deviceLabel: () => 'iPhone · Safari',
  REMOTE_ACCESS_HOURS: [1, 3, 10, 24],
  remoteAccessReason: (error: { response?: { status?: number; data?: { reason?: string } } }) =>
    error?.response?.status === 409 ? (error.response.data?.reason ?? 'refused') : null,
  unlockFailure: (error: { name?: string; response?: { data?: { reason?: string } } }) =>
    error?.name === 'NotAllowedError'
      ? 'cancelled'
      : error?.response?.data?.reason === 'disconnected'
        ? 'disconnected'
        : error?.response?.data?.reason === 'device_not_approved'
          ? 'not_approved'
          : 'refused',
  remoteControlService: {},
  decodeAssertion: (text: string) => text,
}));
vi.mock('@sdk/react/hooks', () => ({ useAuth: () => ({ currentUser: null }) }));
vi.mock('@src/store/activity-store', () => ({ useActivitySpec: () => null }));
const nav = vi.hoisted(() => ({ openDockOnThisPage: vi.fn() }));
vi.mock('@src/navigation/useDockNavigation', () => ({ useDockNavigation: () => ({ navigation: nav }) }));
vi.mock('@src/navigation/DockPointer', () => ({
  NODE_PARAM: 'node',
  DockPointer: {
    forConversation: (id: string) => ({
      conversation: id,
      withOption(key: string, value: string) {
        return { ...this, [key]: value };
      },
    }),
  },
}));
// The passkey dialog is `access-keys-section.test.tsx`; here only that the page opens it and what follows.
interface PasskeyProps {
  open: boolean;
  email: string;
  request: { id: string; node: string };
  onAdded: (key: { id: string }) => void;
  onDuplicate: () => void;
}
const passkey = vi.hoisted(() => ({ props: null as PasskeyProps | null }));
vi.mock('@src/pages/hub-home/AddAccessKeyDialog', () => ({
  AddAccessKeyDialog: (props: PasskeyProps) => {
    passkey.props = props;
    return props.open ? <div data-testid="add-access-key-dialog" /> : null;
  },
}));

import { RemoteControlBanner } from '@src/components/remote-control/RemoteControlBanner';
import { UnlockRemoteControlSheet } from '@src/components/remote-control/UnlockRemoteControlSheet';
import { useRemoteAccess, type RemoteAccess, type RemoteAccessView } from '@src/components/remote-control/useRemoteAccess';
import { DeviceSetupPage } from '@src/pages/hub-home/DeviceSetupPage';
import { RemoteAccessLine } from '@src/pages/hub-home/RemoteAccessLine';
import { PhoneMachineCard } from '@src/pages/hub-home/PhoneMachineCard';
import { Laptop } from 'lucide-react';

const NODE = 'compute_node-n1';
const disconnected = { response: { status: 409, data: { reason: 'disconnected' } } };

function machine(over: Record<string, unknown> = {}) {
  return {
    locked_node: true,
    open: false,
    open_until: null,
    hours: null,
    hours_options: [1, 3, 10, 24],
    has_key: true,
    running: false,
    last_answer: null,
    pending_question: null,
    device: 'approved',
    devices_count: 1,
    ...over,
  };
}

function access(view: RemoteAccessView, over: Partial<RemoteAccess> = {}): RemoteAccess {
  return {
    view,
    code: '4F2A',
    failure: null,
    busy: false,
    refresh: vi.fn(() => Promise.resolve()),
    unlock: vi.fn(() => Promise.resolve(true)),
    lock: vi.fn(() => Promise.resolve()),
    hoursOptions: [1, 3, 10, 24],
    ...over,
  };
}

const LOCKED: RemoteAccessView = { state: 'locked', why: null, running: false };
const inAnHour = () => new Date(Date.now() + 60 * 60_000 - 5_000).toISOString();

beforeEach(() => {
  sdk.deviceKey.mockResolvedValue({ deviceId: 'dev-1', code: '4F2A', publicKey: {}, sign: () => Promise.resolve('sig') });
  sdk.conversation.mockResolvedValue({ conversation_id: 'c1', typeid: 'conversation-c1' });
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.useRealTimers();
});

describe('the machine card line', () => {
  it('locked, on an approved phone: "Remote control · Locked" and Unlock', () => {
    render(<RemoteAccessLine nodeTypeId={NODE} machineName="@MacBook-Pro-2" access={access(LOCKED)} />);
    const line = screen.getByTestId('remote-access-line');
    expect(line.getAttribute('data-state')).toBe('locked');
    expect(line.textContent).toBe('Remote control · LockedUnlock');
    expect(screen.queryByTestId('remote-access-note')).toBeNull();
  });

  it('Unlock asks for how long, unlocks for the chosen hours, then opens the conversation', async () => {
    const a = access(LOCKED);
    render(<RemoteAccessLine nodeTypeId={NODE} machineName="@MacBook-Pro-2" access={a} />);
    fireEvent.click(screen.getByTestId('remote-access-unlock'));
    const sheet = await screen.findByTestId('unlock-remote-control-sheet');
    // "Close" is the sheet primitive's own corner button, hidden here: the mock's sheet has Cancel only.
    expect(sheet.textContent).toBe('CloseUnlock MacBook-Pro-2For how long?1 h3 h10 h24 hUnlockCancel');
    expect(sheet.className).toContain('[&>button.absolute]:hidden');
    expect(screen.getByTestId('unlock-remote-control-hours-1').getAttribute('aria-checked')).toBe('true');

    fireEvent.click(screen.getByTestId('unlock-remote-control-hours-10'));
    fireEvent.click(screen.getByTestId('unlock-remote-control-confirm'));
    await waitFor(() => expect(a.unlock).toHaveBeenCalledWith(10));
    await waitFor(() => expect(sdk.conversation).toHaveBeenCalledWith(NODE));
    await waitFor(() => expect(nav.openDockOnThisPage).toHaveBeenCalledWith(expect.objectContaining({ conversation: 'c1', node: NODE })));
  });

  it('an unlock that did not open the machine opens no conversation', async () => {
    const a = access(LOCKED, { unlock: vi.fn(() => Promise.resolve(false)) });
    render(<RemoteAccessLine nodeTypeId={NODE} machineName="Mac" access={a} />);
    fireEvent.click(screen.getByTestId('remote-access-unlock'));
    fireEvent.click(await screen.findByTestId('unlock-remote-control-confirm'));
    await waitFor(() => expect(a.unlock).toHaveBeenCalledWith(1));
    // The conversation is made before the machine opens (the assistant's first line lands in it); it is not shown.
    expect(sdk.conversation).toHaveBeenCalledTimes(1);
    expect(nav.openDockOnThisPage).not.toHaveBeenCalled();
  });

  it('a machine another phone opened is not open to a phone that is not approved', () => {
    const view = { state: 'not_approved' } as const;
    render(<RemoteControlBanner access={access(view)} machine="Mac" />);
    const strip = screen.getByTestId('remote-control-banner');
    expect(strip.textContent).toBe('This phone is not approved. Add it at the machine.');
  });

  it('a cancelled fingerprint: "Still locked. The fingerprint was cancelled." and Try again', async () => {
    render(<RemoteAccessLine nodeTypeId={NODE} machineName="Mac" access={access(LOCKED, { failure: 'cancelled' })} />);
    // The mock's "still locked" card keeps Unlock on the line, with Try again under the reason.
    expect(screen.getByTestId('remote-access-line').textContent).toBe('Remote control · LockedUnlock');
    expect(screen.getByTestId('remote-access-note').textContent).toBe('Still locked. The fingerprint was cancelled.');
    expect(screen.getByTestId('remote-access-try-again').textContent).toBe('Try again');
    fireEvent.click(screen.getByTestId('remote-access-try-again'));
    expect(await screen.findByTestId('unlock-remote-control-sheet')).toBeTruthy();
  });

  it('disconnected: says so, why, and Refresh asks the machine again — no Unlock', () => {
    const a = access({ state: 'disconnected' });
    render(<RemoteAccessLine nodeTypeId={NODE} machineName="Mac" access={a} />);
    expect(screen.getByTestId('remote-access-line').textContent).toBe('Remote control · DisconnectedRefresh');
    expect(screen.getByTestId('remote-access-note').textContent).toBe('The machine is off, or Flowpad is closed on it.');
    expect(screen.queryByTestId('remote-access-unlock')).toBeNull();
    fireEvent.click(screen.getByTestId('remote-access-refresh'));
    expect(a.refresh).toHaveBeenCalledTimes(1);
  });

  it('a phone that was never added: "This phone is not approved. Add it at the machine." — no Unlock', () => {
    render(<RemoteAccessLine nodeTypeId={NODE} machineName="Mac" access={access({ state: 'not_approved' })} />);
    expect(screen.getByTestId('remote-access-line').textContent).toBe('Remote control · Locked');
    expect(screen.getByTestId('remote-access-note').textContent).toBe('This phone is not approved. Add it at the machine.');
    expect(screen.getByTestId('remote-access-machines').textContent).toBe('Machines');
    expect(screen.queryByTestId('remote-access-unlock')).toBeNull();
  });

  it('a phone waiting for Approve shows its code; an open machine shows the time left and opens its conversation', async () => {
    const first = render(<RemoteAccessLine nodeTypeId={NODE} machineName="Mac" access={access({ state: 'pending' })} />);
    expect(screen.getByTestId('remote-access-note').textContent).toBe('Approve this phone at the machine. Code 4F2A.');
    first.unmount();

    render(<RemoteAccessLine nodeTypeId={NODE} machineName="Mac" access={access({ state: 'open', until: inAnHour() })} />);
    expect(screen.getByTestId('remote-access-line').textContent).toBe('Remote control · Open · 59 min leftOpen');
    fireEvent.click(screen.getByTestId('remote-access-open'));
    await waitFor(() => expect(nav.openDockOnThisPage).toHaveBeenCalledTimes(1));
  });

  it('a machine no device was added to keeps the older line; nothing is drawn before the machine answers', () => {
    const off = render(
      <RemoteAccessLine nodeTypeId={NODE} machineName="Mac" access={access({ state: 'off' })} whenOff={<i data-testid="older" />} />,
    );
    expect(screen.getByTestId('older')).toBeTruthy();
    expect(screen.queryByTestId('remote-access-line')).toBeNull();
    off.unmount();
    const { container } = render(<RemoteAccessLine nodeTypeId={NODE} machineName="Mac" access={access({ state: 'loading' })} />);
    expect(container.textContent).toBe('');
  });
});

describe('the unlock sheet', () => {
  it('offers the hours the machine names, and Cancel unlocks nothing', async () => {
    const onUnlock = vi.fn();
    const onOpenChange = vi.fn();
    render(<UnlockRemoteControlSheet open onOpenChange={onOpenChange} machine="Mac" hoursOptions={[2, 8]} onUnlock={onUnlock} />);
    expect((await screen.findByTestId('unlock-remote-control-sheet')).textContent).toBe('CloseUnlock MacFor how long?2 h8 hUnlockCancel');
    fireEvent.click(screen.getByTestId('unlock-remote-control-cancel'));
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(onUnlock).not.toHaveBeenCalled();
  });
});

describe('the conversation strip', () => {
  const strip = (view: RemoteAccessView, over: Partial<RemoteAccess> = {}) => {
    const a = access(view, over);
    render(<RemoteControlBanner access={a} machine="MacBook-Pro-2" />);
    return a;
  };

  it('open: the time left and Lock, which needs no fingerprint', () => {
    const a = strip({ state: 'open', until: inAnHour() });
    const banner = screen.getByTestId('remote-control-banner');
    expect(banner.getAttribute('data-state')).toBe('open');
    expect(banner.textContent).toBe('Open · 59 min leftLock');
    fireEvent.click(screen.getByTestId('remote-control-banner-lock'));
    expect(a.lock).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['you', false, 'Locked · you locked itUnlock'],
    ['machine', true, 'Locked at the machineUnlock'],
    ['expired', true, 'Locked · the time ended. The assistant is still working on your machine.Unlock'],
    ['expired', false, 'Locked · the time ended.Unlock'],
    [null, false, 'LockedUnlock'],
  ] as const)('locked (%s, working: %s)', (why, running, text) => {
    strip({ state: 'locked', why, running });
    expect(screen.getByTestId('remote-control-banner').textContent).toBe(text);
  });

  it('Unlock opens the sheet and unlocks for the chosen hours', async () => {
    const a = strip(LOCKED);
    fireEvent.click(screen.getByTestId('remote-control-banner-unlock'));
    fireEvent.click(await screen.findByTestId('unlock-remote-control-hours-24'));
    fireEvent.click(screen.getByTestId('unlock-remote-control-confirm'));
    await waitFor(() => expect(a.unlock).toHaveBeenCalledWith(24));
  });

  it('a cancelled fingerprint says it is still locked; a machine that is off says so', () => {
    strip(LOCKED, { failure: 'cancelled' });
    expect(screen.getByTestId('remote-control-banner').textContent).toBe('Still locked. The fingerprint was cancelled.Unlock');
    cleanup();
    strip({ state: 'disconnected' });
    expect(screen.getByTestId('remote-control-banner').textContent).toBe(
      'Disconnected · the machine is off, or Flowpad is closed on it.Refresh',
    );
  });
});

describe('following the machine (useRemoteAccess)', () => {
  it('asks the machine about THIS device, and reads each state it can answer', async () => {
    sdk.status.mockResolvedValue(machine());
    const { result, rerender } = renderHook(({ node }) => useRemoteAccess(node), { initialProps: { node: NODE as string | null } });
    await waitFor(() => expect(result.current.view.state).toBe('locked'));
    expect(sdk.status).toHaveBeenCalledWith(NODE, 'dev-1');
    expect(result.current.code).toBe('4F2A');

    sdk.status.mockResolvedValue(machine({ device: 'unknown' }));
    await act(() => result.current.refresh());
    expect(result.current.view.state).toBe('not_approved');
    sdk.status.mockResolvedValue(machine({ device: 'pending' }));
    await act(() => result.current.refresh());
    expect(result.current.view.state).toBe('pending');
    // The first phone: it waits for Approve while the machine still counts no device.
    sdk.status.mockResolvedValue(machine({ devices_count: 0, device: 'pending' }));
    await act(() => result.current.refresh());
    expect(result.current.view.state).toBe('pending');
    // A machine another device opened is not open to a device that is not on its list.
    sdk.status.mockResolvedValue(machine({ device: 'unknown', open: true, open_until: '2099-01-01T00:00:00Z' }));
    await act(() => result.current.refresh());
    expect(result.current.view.state).toBe('not_approved');
    sdk.status.mockResolvedValue(machine({ devices_count: 0, device: 'unknown' }));
    await act(() => result.current.refresh());
    expect(result.current.view.state).toBe('off');
    sdk.status.mockRejectedValue(disconnected);
    await act(() => result.current.refresh());
    expect(result.current.view.state).toBe('disconnected');
    // Any other failed read keeps what is shown.
    sdk.status.mockRejectedValue(new Error('offline'));
    await act(() => result.current.refresh());
    expect(result.current.view.state).toBe('disconnected');

    rerender({ node: null });
    expect(result.current.view.state).toBe('loading');
  });

  it('reads again every five seconds', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    sdk.status.mockResolvedValue(machine());
    const { result } = renderHook(() => useRemoteAccess(NODE));
    await waitFor(() => expect(result.current.view.state).toBe('locked'));
    const reads = sdk.status.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(5100));
    expect(sdk.status.mock.calls.length).toBe(reads + 1);
  });

  it('unlock opens it; Lock pressed here reads "you locked it"', async () => {
    sdk.status.mockResolvedValue(machine());
    const { result } = renderHook(() => useRemoteAccess(NODE));
    await waitFor(() => expect(result.current.view.state).toBe('locked'));

    sdk.unlockWithPasskey.mockResolvedValue(machine({ open: true, open_until: inAnHour() }));
    let opened = false;
    await act(async () => {
      opened = await result.current.unlock(3);
    });
    expect(opened).toBe(true);
    expect(sdk.unlockWithPasskey).toHaveBeenCalledWith(NODE, 3);
    expect(result.current.view.state).toBe('open');

    sdk.lock.mockResolvedValue(machine());
    await act(() => result.current.lock());
    expect(result.current.view).toEqual({ state: 'locked', why: 'you', running: false });
  });

  it('locked before its time by someone else reads "at the machine"; at its deadline, "the time ended"', async () => {
    sdk.status.mockResolvedValue(machine({ open: true, open_until: inAnHour() }));
    const first = renderHook(() => useRemoteAccess(NODE));
    await waitFor(() => expect(first.result.current.view.state).toBe('open'));
    sdk.status.mockResolvedValue(machine({ running: true }));
    await act(() => first.result.current.refresh());
    expect(first.result.current.view).toEqual({ state: 'locked', why: 'machine', running: true });
    first.unmount();

    sdk.status.mockResolvedValue(machine({ open: true, open_until: new Date(Date.now() - 1000).toISOString() }));
    const second = renderHook(() => useRemoteAccess(NODE));
    await waitFor(() => expect(second.result.current.view.state).toBe('open'));
    sdk.status.mockResolvedValue(machine({ running: true, last_off: 'expired' }));
    await act(() => second.result.current.refresh());
    expect(second.result.current.view).toEqual({ state: 'locked', why: 'expired', running: true });
  });

  it('a cancelled fingerprint leaves it locked and says why; the next try clears it', async () => {
    sdk.status.mockResolvedValue(machine());
    const { result } = renderHook(() => useRemoteAccess(NODE));
    await waitFor(() => expect(result.current.view.state).toBe('locked'));
    sdk.unlockWithPasskey.mockRejectedValue({ name: 'NotAllowedError' });
    await act(async () => void (await result.current.unlock(1)));
    expect(result.current.failure).toBe('cancelled');
    expect(result.current.view.state).toBe('locked');

    sdk.unlockWithPasskey.mockResolvedValue(machine({ open: true, open_until: inAnHour() }));
    await act(async () => void (await result.current.unlock(1)));
    expect(result.current.failure).toBeNull();
  });
});

describe("the phone's machine card", () => {
  const card = (a: RemoteAccess) =>
    render(
      <PhoneMachineCard name="Mac" Icon={Laptop} status="Running" dot="bg-green-500" nodeTypeId={NODE} onMore={vi.fn()} access={a} />,
    );
  const text = () => screen.getByTestId('remote-machine-card').textContent;

  it('says what to do while the phone waits, offers Unlock when locked, and Continue and Lock when open', () => {
    card(access({ state: 'pending' }, { code: '4F2A' }));
    expect(text()).toBe('MacRunning · Waiting for approvalApprove this phone on Mac4F2AMac shows this code.');
    cleanup();

    card(access(LOCKED));
    expect(text()).toBe('MacRunning · LockedUnlock');
    fireEvent.click(screen.getByTestId('remote-access-unlock'));
    expect(screen.getByTestId('unlock-remote-control-sheet')).toBeTruthy();
    cleanup();

    const open = access({ state: 'open', until: null });
    card(open);
    expect(text()).toBe('MacRunning · OpenContinueLock');
    fireEvent.click(screen.getByTestId('remote-access-lock'));
    expect(open.lock).toHaveBeenCalled();
  });
});

describe('the page a scanned code opens', () => {
  const REQUEST = { id: 'r1', node: NODE };
  const page = (onDone = vi.fn()) => {
    render(
      <DeviceSetupPage request={REQUEST} machineName="@MacBook-Pro-2" email="me@x.test" ownerName="Dana" firstKey onDone={onDone} />,
    );
    return onDone;
  };

  it("asks to add this phone to the machine, under a name that starts as the person's, with its short code", async () => {
    page();
    await waitFor(() => expect(screen.getByTestId('remote-control-device-code').getAttribute('aria-label')).toBe('4F2A'));
    expect(screen.getByTestId('device-setup-page').textContent).toBe(
      'Add this phone to MacBook-Pro-2NameiPhone · Safari4F2AMacBook-Pro-2 shows this code.ContinueCancel',
    );
    expect((screen.getByTestId('device-setup-name') as HTMLInputElement).value).toBe("Dana's phone");
  });

  it('Continue makes the passkey for this request, then offers the phone to the machine', async () => {
    const onDone = page();
    await screen.findByTestId('remote-control-device-code');
    fireEvent.click(screen.getByTestId('device-setup-continue'));
    expect(await screen.findByTestId('add-access-key-dialog')).toBeTruthy();
    expect(passkey.props!.request).toEqual(REQUEST);
    expect(passkey.props!.email).toBe('me@x.test');
    expect(sdk.offerThisDevice).not.toHaveBeenCalled();

    sdk.offerThisDevice.mockResolvedValue({ pending: true, code: '4F2A' });
    act(() => passkey.props!.onAdded({ id: 'k1' }));
    await waitFor(() => expect(sdk.offerThisDevice).toHaveBeenCalled());
    expect(sdk.offerThisDevice).toHaveBeenCalledWith(NODE, 'r1', expect.objectContaining({ deviceId: 'dev-1' }), "Dana's phone");
    await waitFor(() => expect(onDone).toHaveBeenCalledWith(true));
  });

  it('a phone that already holds a passkey is offered without making another', async () => {
    const onDone = page();
    await screen.findByTestId('remote-control-device-code');
    sdk.offerThisDevice.mockResolvedValue({ pending: true, code: '4F2A' });
    act(() => passkey.props!.onDuplicate());
    await waitFor(() => expect(onDone).toHaveBeenCalledWith(true));
  });

  it('an offer the machine refuses says the code is no longer valid; Cancel leaves without offering', async () => {
    const onDone = page();
    await screen.findByTestId('remote-control-device-code');
    sdk.offerThisDevice.mockRejectedValue({ response: { status: 409, data: { reason: 'no live device request' } } });
    act(() => passkey.props!.onAdded({ id: 'k1' }));
    await waitFor(() => expect(sdk.offerThisDevice).toHaveBeenCalled());
    expect((await screen.findByTestId('device-setup-error')).getAttribute('data-reason')).toBe('expired');
    expect(onDone).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('device-setup-cancel'));
    expect(onDone).toHaveBeenCalledWith(false);
  });
});
