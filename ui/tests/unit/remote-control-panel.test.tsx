/**
 * The Remote control panel (it drops from the top bar's menu): the states the machine can report,
 * worded as the approved mock `remote-control-phone`, and that Add a device / Approve / Deny /
 * Remove / Lock now go through the machine's own service. The machine is unlocked from a device,
 * never here.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const svc = vi.hoisted(() => ({
  status: vi.fn(),
  confirm: vi.fn(),
  lock: vi.fn(),
  deviceRequest: vi.fn(),
  deviceApprove: vi.fn(),
  deviceDeny: vi.fn(),
  deviceRemove: vi.fn(),
}));
vi.mock('@sdk', () => ({
  remoteControlService: svc,
  cloudManager: { cloudAppUrl: 'https://hub.test/' },
  decodeAssertion: (text: string) => JSON.parse(text),
}));
vi.mock('@sdk/react/hooks', () => ({ useAuth: () => ({ currentUser: { email: 'dev-7@local.test' } }) }));
// The address itself is built by the app's one dock grammar, which the mocked `@sdk` cannot load.
vi.mock('@src/lib/hub-page-url', () => ({
  hubMachinesUrl: (hub: string, node: string) => `${hub}dock/hub/machines?node=${node}`,
}));
// The countdowns read the app's one clock (`useClock`); its module also holds the activity readers, not used here.
vi.mock('@src/store/activity-store', () => ({ useActivitySpec: () => null }));

import { RemoteControlPanel, useRemoteControl } from '@src/components/remote-control/RemoteControlPanel';

/** The panel with its state, as `TopBarMoreMenu` mounts it inside the popover. */
let control: ReturnType<typeof useRemoteControl>;
function Panel() {
  control = useRemoteControl();
  return <RemoteControlPanel control={control} />;
}

const PHONE = {
  device_id: 'dev-abc',
  label: 'iPhone · Safari',
  code: '4F2A',
  state: 'approved',
  added_at: new Date().toISOString(),
};
const PENDING = { ...PHONE, state: 'pending', added_at: null };
const URL = 'https://hub.test/dock/hub/machines?device-request=r1&node=compute_node-n1';

function status(over: Record<string, unknown> = {}) {
  return {
    available: true,
    reason: null,
    on: false,
    node_typeid: 'compute_node-n1',
    machine_name: 'MacBook Pro',
    keys: [],
    request: null,
    open_until: null,
    hours: null,
    last_off: null,
    hours_options: [1, 3, 10, 24],
    devices: [],
    locked_node: false,
    ...over,
  };
}

async function show(first: Record<string, unknown>) {
  svc.status.mockResolvedValue(first);
  render(<Panel />);
  const section = await screen.findByTestId('remote-control-section');
  await waitFor(() => expect(section.getAttribute('data-state')).not.toBe('loading'));
  return section;
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.useRealTimers();
});

describe('RemoteControlPanel', () => {
  it.each([
    ['signed_out', 'Sign in to Flowpad to use remote control.'],
    ['private', 'Remote control is not available in private mode.'],
    ['identity', 'Remote control is not available on a machine signed in as an agent.'],
  ])('unavailable (%s): one sentence and nothing else', async (reason, sentence) => {
    const section = await show(status({ available: false, reason }));
    expect(section.getAttribute('data-state')).toBe('unavailable');
    expect(screen.getByTestId('remote-control-unavailable').textContent).toBe(sentence);
    expect(screen.queryByTestId('remote-control-switch')).toBeNull();
    expect(screen.queryByTestId('remote-control-add-device')).toBeNull();
  });

  it('no device yet: off, the switch disabled, "No devices" and Add a device — no access keys', async () => {
    const section = await show(status());
    expect(section.getAttribute('data-state')).toBe('no-device');
    expect(screen.getByTestId('remote-control-state').textContent).toBe('off');
    expect(screen.getByTestId('remote-control-switch').disabled).toBe(true);
    expect(screen.getByTestId('remote-control-hint').textContent).toBe('Add a device to turn this on.');
    expect(screen.getByTestId('remote-control-device-count').textContent).toBe('0');
    expect(screen.getByTestId('remote-control-no-devices').textContent).toBe('No devices');
    expect(screen.getByTestId('remote-control-add-device').textContent).toBe('Add a device');
    expect(section.textContent).not.toContain('Access keys');
    expect(section.textContent).not.toContain('Add access key');
  });

  it('Add a device shows the code to scan: the address the machine named, and Cancel takes it down', async () => {
    const section = await show(status());
    svc.deviceRequest.mockResolvedValue({
      request_id: 'r1',
      url: URL,
      expires_at: new Date(Date.now() + 600_000).toISOString(),
    });
    fireEvent.click(screen.getByTestId('remote-control-add-device'));
    const scan = await screen.findByTestId('remote-control-scan');
    expect(section.getAttribute('data-state')).toBe('scan');
    expect(scan.textContent).toBe(
      'Add a deviceCode to scanScan with your phoneThe phone must be signed in to FlowpadCancel',
    );
    // A real code of that address: an SVG with dark modules, on white in both themes.
    const code = screen.getByTestId('remote-control-scan-code');
    expect(code.getAttribute('data-url')).toBe(URL);
    expect(code.querySelectorAll('path').length).toBeGreaterThan(0);
    expect(code.parentElement?.className).toContain('bg-white');
    expect(screen.queryByTestId('remote-control-add-device')).toBeNull();

    fireEvent.click(screen.getByTestId('remote-control-scan-cancel'));
    expect(section.getAttribute('data-state')).toBe('no-device');
    expect(screen.getByTestId('remote-control-add-device')).toBeTruthy();
  });

  it('while the code is up the machine is read again, and a phone that offered itself asks for Approve', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const section = await show(status());
    svc.deviceRequest.mockResolvedValue({
      request_id: 'r1',
      url: URL,
      expires_at: new Date(Date.now() + 600_000).toISOString(),
    });
    fireEvent.click(screen.getByTestId('remote-control-add-device'));
    await screen.findByTestId('remote-control-scan');

    const reads = svc.status.mock.calls.length;
    svc.status.mockResolvedValue(status({ devices: [PENDING] }));
    await act(() => vi.advanceTimersByTimeAsync(2100));
    expect(svc.status.mock.calls.length).toBeGreaterThan(reads);
    await waitFor(() => expect(section.getAttribute('data-state')).toBe('approve'));

    const approve = screen.getByTestId('remote-control-approve');
    expect(approve.textContent).toBe('Approve this phone?iPhone · Safari4F2AThe phone shows the same code.DenyApprove');
    expect(screen.getByTestId('remote-control-device-code').getAttribute('aria-label')).toBe('4F2A');
    expect(screen.queryByTestId('remote-control-scan')).toBeNull();
  });

  it('Approve lists the phone: on · locked, the switch on, "added just now", Remove and Add a device', async () => {
    const section = await show(status({ devices: [PENDING] }));
    expect(section.getAttribute('data-state')).toBe('approve');
    svc.deviceApprove.mockResolvedValue(status({ devices: [PHONE], locked_node: true }));
    fireEvent.click(screen.getByTestId('remote-control-approve-button'));
    await waitFor(() => expect(section.getAttribute('data-state')).toBe('locked'));
    expect(svc.deviceApprove).toHaveBeenCalledWith('dev-abc');

    expect(screen.getByTestId('remote-control-state').textContent).toBe('on · locked');
    expect(screen.getByTestId('remote-control-switch').getAttribute('data-state')).toBe('checked');
    expect(screen.getByTestId('remote-control-locked').textContent).toBe('Locked. Unlock it from an allowed device.');
    expect(screen.getByTestId('remote-control-device-count').textContent).toBe('1');
    expect(screen.getByTestId('remote-control-device-row').textContent).toBe('iPhone · Safariadded just now');
    expect(screen.getByTestId('remote-control-add-device').textContent).toBe('Add a device');
    expect(screen.queryByTestId('remote-control-hint')).toBeNull();
    // Nothing here turns it on: that is the phone's Unlock.
    expect(section.textContent).not.toContain('Turn on');
  });

  it('Deny: "The phone was not added." and the panel is back to no device', async () => {
    const section = await show(status({ devices: [PENDING] }));
    svc.deviceDeny.mockResolvedValue(status());
    fireEvent.click(screen.getByTestId('remote-control-deny'));
    await waitFor(() => expect(section.getAttribute('data-state')).toBe('no-device'));
    expect(svc.deviceDeny).toHaveBeenCalledWith('dev-abc');
    expect(screen.getByTestId('remote-control-notice').textContent).toBe('The phone was not added.');
    expect(screen.getByTestId('remote-control-hint').textContent).toBe('Add a device to turn this on.');
    expect(screen.getByTestId('remote-control-state').textContent).toBe('off');
  });

  it('the code of a device opens this machine on the hub, in a dialog', async () => {
    await show(status({ devices: [PHONE], locked_node: true }));
    expect(screen.queryByTestId('remote-control-open-dialog')).toBeNull();
    fireEvent.click(screen.getByLabelText('Open on iPhone · Safari'));
    const dialog = await screen.findByTestId('remote-control-open-dialog');
    expect(dialog.textContent).toContain('Open on iPhone · Safari');
    expect(screen.getByTestId('remote-control-open-code').getAttribute('data-url')).toBe(
      'https://hub.test/dock/hub/machines?node=compute_node-n1',
    );
    // Showing it asks the machine for nothing: no request to add a device is made.
    expect(svc.deviceRequest).not.toHaveBeenCalled();
  });

  it('Remove asks in the row first, and Cancel removes nothing', async () => {
    await show(status({ devices: [PHONE], locked_node: true }));
    fireEvent.click(screen.getByLabelText('Remove iPhone · Safari'));
    const ask = screen.getByTestId('remote-control-device-confirm');
    expect(ask.textContent).toBe('Remove iPhone · Safari?RemoveCancel');
    fireEvent.click(screen.getByTestId('remote-control-device-remove-cancel'));
    expect(screen.getByTestId('remote-control-device-row')).toBeTruthy();
    expect(svc.deviceRemove).not.toHaveBeenCalled();
  });

  it('Remove, confirmed: the phone is named as removed, and the list is empty again', async () => {
    const section = await show(status({ devices: [PHONE], locked_node: true }));
    svc.deviceRemove.mockResolvedValue(status());
    fireEvent.click(screen.getByTestId('remote-control-device-remove'));
    fireEvent.click(screen.getByTestId('remote-control-device-remove-confirm'));
    await waitFor(() => expect(section.getAttribute('data-state')).toBe('no-device'));
    expect(svc.deviceRemove).toHaveBeenCalledWith('dev-abc');
    expect(screen.getByTestId('remote-control-notice').textContent).toBe(
      'iPhone · Safari was removed. It can no longer control this machine.',
    );
    expect(screen.queryByTestId('remote-control-hint')).toBeNull();
    expect(screen.getByTestId('remote-control-no-devices').textContent).toBe('No devices');
    expect(screen.getByTestId('remote-control-switch').disabled).toBe(true);
  });

  it('open: who, the time left and Lock now, and the switch locks too', async () => {
    const section = await show(
      status({
        devices: [PHONE],
        locked_node: true,
        on: true,
        hours: 1,
        open_until: new Date(Date.now() + 60 * 60_000 - 5_000).toISOString(),
      }),
    );
    expect(section.getAttribute('data-state')).toBe('on');
    expect(screen.getByTestId('remote-control-state').textContent).toBe('on');
    expect(screen.getByTestId('remote-control-open-row').textContent).toBe('dev-7@local.test59 min leftLock now');
    expect(screen.queryByTestId('remote-control-locked')).toBeNull();

    svc.lock.mockResolvedValue(status({ devices: [PHONE], locked_node: true, hours: 1, last_off: 'locked' }));
    fireEvent.click(screen.getByTestId('remote-control-lock'));
    await waitFor(() => expect(section.getAttribute('data-state')).toBe('locked'));
    expect(screen.getByTestId('remote-control-state').textContent).toBe('on · locked');

    fireEvent.click(screen.getByTestId('remote-control-switch'));
    await waitFor(() => expect(svc.lock).toHaveBeenCalledTimes(2));
  });

  it('above an hour the time left is hours and minutes', async () => {
    await show(
      status({
        devices: [PHONE],
        on: true,
        hours: 3,
        open_until: new Date(Date.now() + 126 * 60_000 - 5_000).toISOString(),
      }),
    );
    expect(screen.getByTestId('remote-control-time-left').textContent).toBe('2 h 5 min left');
  });

  it('a machine that reports no devices (an older one) reads as no device', async () => {
    const section = await show(status({ devices: undefined, locked_node: undefined }));
    expect(section.getAttribute('data-state')).toBe('no-device');
  });

  it("confirm hands the decoded answer to the machine; a refusal is said in the machine's words", async () => {
    const section = await show(status({ devices: [PHONE], locked_node: true }));
    svc.confirm.mockResolvedValue(
      status({ devices: [PHONE], on: true, hours: 1, open_until: new Date(Date.now() + 3_600_000).toISOString() }),
    );
    await act(() => control.confirm(JSON.stringify({ id: 'cred-1' })));
    expect(svc.confirm).toHaveBeenCalledWith({ id: 'cred-1' });
    expect(section.getAttribute('data-state')).toBe('on');

    svc.confirm.mockRejectedValue({ response: { status: 400, data: { message: 'the fingerprint check failed' } } });
    await act(() => control.confirm(JSON.stringify({ id: 'cred-1' })));
    expect(screen.getByTestId('remote-control-error').textContent).toBe('the fingerprint check failed');
  });
});
