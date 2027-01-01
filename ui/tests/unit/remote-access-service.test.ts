/**
 * The remote-access service: every call is ONE hub action on the machine's compute node
 * (`compute_node/<id>/remote-access`, body `{op, …}`), how a refusal is read, and the whole unlock
 * from a browser — the machine's challenge, the passkey prompt, the device key's signature.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { dataManager } from '@sdk/APIEntity';
import { base64UrlToBytes, bytesToBase64Url } from '@sdk/services/access-key';
import { deviceKey, type DeviceKeyStore } from '@sdk/services/device-key';
import {
  computeNodeId,
  isRemoteControlAssistant,
  remoteAccess,
  remoteAccessReason,
  remoteControlMetaOf,
  unlockFailure,
} from '@sdk/services/remote-access';

const hub = { callAction: vi.spyOn(dataManager, 'callAction') as unknown as ReturnType<typeof vi.fn> };

function memoryStore(): DeviceKeyStore {
  let kept: CryptoKeyPair | null = null;
  return { get: () => Promise.resolve(kept), putIfAbsent: (pair) => Promise.resolve((kept ??= pair)) };
}

/** What the last call sent: where, and its body. */
function sent(call = hub.callAction.mock.calls.length - 1) {
  const info = hub.callAction.mock.calls[call][0] as unknown as Record<string, never> & {
    bodyParameters: Record<string, never>;
  };
  return { name: info.name, type: info._resourceType, id: info._targetEntity?.id, method: info.method, hub: info.hubReflect, body: info.bodyParameters };
}

const refusal = (reason: string) => ({ response: { status: 409, data: { reason } } });

beforeEach(() => {
  hub.callAction.mockReset();
  hub.callAction.mockResolvedValue({});
});
afterEach(() => vi.unstubAllGlobals());

describe('remote access service', () => {
  it('every op is a POST of the hub action on the node, by id or by typeid', async () => {
    await remoteAccess.status('compute_node-11111111-2222-4333-8444-555555555555', 'dev-1');
    expect(sent()).toEqual({
      name: 'remote-access',
      type: 'compute_node',
      id: '11111111-2222-4333-8444-555555555555',
      method: 'POST',
      hub: true,
      body: { op: 'status', device_id: 'dev-1' },
    });
    await remoteAccess.status('11111111-2222-4333-8444-555555555555');
    expect(sent().body).toEqual({ op: 'status' });
    await remoteAccess.challenge('11111111-2222-4333-8444-555555555555', 3, 'dev-1');
    expect(sent().body).toEqual({ op: 'challenge', hours: 3, device_id: 'dev-1' });
    await remoteAccess.lock('11111111-2222-4333-8444-555555555555');
    expect(sent().body).toEqual({ op: 'lock' });
    await remoteAccess.conversation('11111111-2222-4333-8444-555555555555');
    expect(sent().body).toEqual({ op: 'conversation' });
    await remoteAccess.deviceOffer('11111111-2222-4333-8444-555555555555', { request_id: 'r1', device_id: 'dev-1', public_key: { kty: 'EC' }, label: 'iPhone · Safari' });
    expect(sent().body).toEqual({
      op: 'device_offer',
      request_id: 'r1',
      device_id: 'dev-1',
      public_key: { kty: 'EC' },
      label: 'iPhone · Safari',
    });
    expect(computeNodeId('compute_node-abc')).toBe('abc');
    expect(computeNodeId('abc')).toBe('abc');
  });

  it("offers this browser's own key for the scanned request", async () => {
    const key = await deviceKey(memoryStore());
    hub.callAction.mockResolvedValue({ pending: true, code: key.code });
    expect(await remoteAccess.offerThisDevice('compute_node-11111111-2222-4333-8444-555555555555', 'r1', key)).toEqual({ pending: true, code: key.code });
    const body = sent().body;
    expect(body.op).toBe('device_offer');
    expect(body.request_id).toBe('r1');
    expect(body.device_id).toBe(key.deviceId);
    expect(body.public_key).toEqual(key.publicKey);
    expect(typeof body.label).toBe('string');
    expect(body.kind).toBe(body.label);

    await remoteAccess.offerThisDevice('compute_node-11111111-2222-4333-8444-555555555555', 'r1', key, " Dana's phone ");
    expect(sent().body.label).toBe("Dana's phone");
    expect(sent().body.kind).toBe(body.kind);
  });

  it('reads a refusal wherever the envelope carries it, and only from a 409', () => {
    expect(remoteAccessReason(refusal('disconnected'))).toBe('disconnected');
    expect(remoteAccessReason({ response: { status: 409, data: { detail: { reason: 'locked' } } } })).toBe('locked');
    expect(remoteAccessReason({ response: { status: 409, data: { data: { reason: 'device_not_approved' } } } })).toBe(
      'device_not_approved',
    );
    expect(remoteAccessReason({ response: { status: 409, data: { message: 'no such request' } } })).toBe('no such request');
    expect(remoteAccessReason({ response: { status: 500, data: { reason: 'disconnected' } } })).toBeNull();
    expect(remoteAccessReason(new Error('offline'))).toBeNull();
  });

  it('sorts a failed unlock: the prompt first, then the refusal', () => {
    expect(unlockFailure({ name: 'NotAllowedError' })).toBe('cancelled');
    expect(unlockFailure({ name: 'AbortError' })).toBe('cancelled');
    expect(unlockFailure({ name: 'SecurityError' })).toBe('unsupported');
    expect(unlockFailure(refusal('disconnected'))).toBe('disconnected');
    expect(unlockFailure(refusal('device_not_approved'))).toBe('not_approved');
    expect(unlockFailure(refusal('the fingerprint check failed'))).toBe('refused');
    expect(unlockFailure(new Error('offline'))).toBe('refused');
  });

  it('unlock: challenge for the hours and this device, the passkey prompt, the device signature, then the verdict', async () => {
    const key = await deviceKey(memoryStore());
    const challenge = bytesToBase64Url(new Uint8Array([1, 2, 3, 4, 5, 6, 7, 8]));
    const get = vi.fn((options: CredentialRequestOptions) =>
      Promise.resolve({
      id: 'cred-1',
      rawId: new Uint8Array([9, 9]).buffer,
      type: 'public-key',
      response: {
        authenticatorData: new Uint8Array([1]).buffer,
        clientDataJSON: new Uint8Array([2]).buffer,
        signature: new Uint8Array([3]).buffer,
        userHandle: null,
      },
        getClientExtensionResults: () => ({}),
        asked: options,
      }),
    );
    vi.stubGlobal('navigator', { ...navigator, credentials: { get } });
    const open = { open: true, open_until: '2026-12-07T12:00:00Z', device: 'approved' };
    hub.callAction
      .mockResolvedValueOnce({ challenge, hours: 3, expires_at: 'x', rp_id: 'hub.test', origin: 'https://hub.test', credential_ids: ['Y3JlZC0x'] })
      .mockResolvedValueOnce(open);

    expect(await remoteAccess.unlockWithPasskey('compute_node-11111111-2222-4333-8444-555555555555', 3, key)).toEqual(open);

    expect(sent(0).body).toEqual({ op: 'challenge', hours: 3, device_id: key.deviceId });
    // The prompt was asked for the machine's challenge, for the passkeys the machine accepts, with the fingerprint.
    const asked = get.mock.calls[0][0].publicKey!;
    expect(bytesToBase64Url(asked.challenge as ArrayBuffer)).toBe(challenge);
    expect(asked.userVerification).toBe('required');
    expect(asked.allowCredentials!.map((c) => bytesToBase64Url(c.id as ArrayBuffer))).toEqual(['Y3JlZC0x']);

    const body = sent(1).body;
    expect(body.op).toBe('unlock');
    expect(body.device_id).toBe(key.deviceId);
    expect(body.assertion.id).toBe('cred-1');
    // The device key signed the challenge TEXT: the machine checks it with the public key it approved.
    const publicKey = await crypto.subtle.importKey('jwk', key.publicKey, { name: 'ECDSA', namedCurve: 'P-256' }, true, [
      'verify',
    ]);
    expect(
      await crypto.subtle.verify(
        { name: 'ECDSA', hash: 'SHA-256' },
        publicKey,
        base64UrlToBytes(body.device_signature),
        new TextEncoder().encode(challenge),
      ),
    ).toBe(true);
  });

  it('a cancelled fingerprint sends nothing to the machine after the challenge', async () => {
    const key = await deviceKey(memoryStore());
    vi.stubGlobal('navigator', {
      ...navigator,
      credentials: { get: vi.fn().mockRejectedValue(new DOMException('no', 'NotAllowedError')) },
    });
    hub.callAction.mockResolvedValueOnce({ challenge: 'AQID', hours: 1, credential_ids: [] });
    const failed = await remoteAccess.unlockWithPasskey('11111111-2222-4333-8444-555555555555', 1, key).catch((e) => e);
    expect(unlockFailure(failed)).toBe('cancelled');
    expect(hub.callAction).toHaveBeenCalledTimes(1);
  });

  it('a device the machine does not allow gets no challenge, and no prompt', async () => {
    const key = await deviceKey(memoryStore());
    const get = vi.fn();
    vi.stubGlobal('navigator', { ...navigator, credentials: { get } });
    hub.callAction.mockRejectedValueOnce(refusal('device_not_approved'));
    const failed = await remoteAccess.unlockWithPasskey('11111111-2222-4333-8444-555555555555', 1, key).catch((e) => e);
    expect(unlockFailure(failed)).toBe('not_approved');
    expect(get).not.toHaveBeenCalled();
  });

  it("reads a message's remote-control side", () => {
    expect(remoteControlMetaOf({ rc: { kind: 'question', options: ['Unit', 'All', 3], message_id: 'm1' } })).toEqual({
      kind: 'question',
      options: ['Unit', 'All'],
      message_id: 'm1',
      reason: undefined,
    });
    expect(remoteControlMetaOf({ rc: { kind: 'error', reason: 'locked' } })?.reason).toBe('locked');
    expect(remoteControlMetaOf({ it: {} })).toBeNull();
    expect(remoteControlMetaOf(null)).toBeNull();
    expect(isRemoteControlAssistant({ metadata: { rc: { kind: 'text' } }, sender_name: 'x' })).toBe(true);
    expect(isRemoteControlAssistant({ metadata: null, sender_name: 'Flowpad Assistant' })).toBe(true);
    expect(isRemoteControlAssistant({ metadata: null, sender_name: 'Shlomo' })).toBe(false);
  });
});
