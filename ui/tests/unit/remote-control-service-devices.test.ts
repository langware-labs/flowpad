/** The machine's own device routes: local calls, never the hub. */
import { afterEach, describe, expect, it, vi } from 'vitest';

import apiClient from '@sdk/client';
import { remoteControlService } from '@sdk/services/remote-control-service';

const api = { get: vi.spyOn(apiClient, 'get'), post: vi.spyOn(apiClient, 'post') };

afterEach(() => {
  api.get.mockReset();
  api.post.mockReset();
});

describe('remote control service: devices', () => {
  it('asks for a device request, and approves, denies and removes by device id', async () => {
    api.post.mockResolvedValue({});
    await remoteControlService.deviceRequest();
    expect(api.post).toHaveBeenLastCalledWith('/remote-control/device-request', {});
    await remoteControlService.deviceApprove('dev-1');
    expect(api.post).toHaveBeenLastCalledWith('/remote-control/device-approve', { device_id: 'dev-1' });
    await remoteControlService.deviceDeny('dev-1');
    expect(api.post).toHaveBeenLastCalledWith('/remote-control/device-deny', { device_id: 'dev-1' });
    await remoteControlService.deviceRemove('dev-1');
    expect(api.post).toHaveBeenLastCalledWith('/remote-control/device-remove', { device_id: 'dev-1' });
  });

  it('status carries the devices and whether the machine is locked', async () => {
    api.get.mockResolvedValue({ devices: [{ device_id: 'dev-1', state: 'approved' }], locked_node: true });
    const status = await remoteControlService.status();
    expect(api.get).toHaveBeenCalledWith('/remote-control/status');
    expect(status.devices?.[0].device_id).toBe('dev-1');
    expect(status.locked_node).toBe(true);
  });
});
