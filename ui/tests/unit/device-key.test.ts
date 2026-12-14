/**
 * This browser's device key: one P-256 pair that is made once and kept, a private key that cannot
 * be read out, the id and short code the contract names, and a signature the machine can check.
 */
import { describe, expect, it } from 'vitest';
import { base64UrlToBytes, bytesToBase64Url } from '@sdk/services/access-key';
import { deviceKey, deviceLabel, type DeviceKeyStore } from '@sdk/services/device-key';

function memoryStore(): DeviceKeyStore & { kept: CryptoKeyPair | null; puts: number } {
  const store = {
    kept: null as CryptoKeyPair | null,
    puts: 0,
    get: () => Promise.resolve(store.kept),
    putIfAbsent: (pair: CryptoKeyPair) => {
      store.puts += 1;
      store.kept ??= pair;
      return Promise.resolve(store.kept);
    },
  };
  return store;
}

describe('device key', () => {
  it('is made once and kept: the same device on the next read', async () => {
    const store = memoryStore();
    const first = await deviceKey(store);
    const again = await deviceKey(store);
    expect(store.puts).toBe(1);
    expect(again.deviceId).toBe(first.deviceId);
    expect(again.code).toBe(first.code);
  });

  it('keeps the pair another tab stored first', async () => {
    const mine = memoryStore();
    const theirs = await deviceKey(memoryStore());
    // The read finds nothing, and by the time this tab writes, another one has.
    const other = memoryStore();
    await deviceKey(other);
    mine.putIfAbsent = () => Promise.resolve(other.kept!);
    const got = await deviceKey(mine);
    expect(got.deviceId).toBe((await deviceKey(other)).deviceId);
    expect(got.deviceId).not.toBe(theirs.deviceId);
  });

  it('the private key cannot be exported; the public key is a P-256 JWK', async () => {
    const store = memoryStore();
    const key = await deviceKey(store);
    expect(store.kept!.privateKey.extractable).toBe(false);
    await expect(crypto.subtle.exportKey('jwk', store.kept!.privateKey)).rejects.toBeTruthy();
    expect(key.publicKey.kty).toBe('EC');
    expect(key.publicKey.crv).toBe('P-256');
    expect(key.publicKey.d).toBeUndefined();
  });

  it('device id and code are read off the SHA-256 of the raw public key', async () => {
    const store = memoryStore();
    const key = await deviceKey(store);
    const raw = await crypto.subtle.exportKey('raw', store.kept!.publicKey);
    const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', raw));
    expect(key.deviceId).toBe(bytesToBase64Url(digest).slice(0, 16));
    expect(key.deviceId).toHaveLength(16);
    const hex = Array.from(digest, (b) => b.toString(16).padStart(2, '0')).join('');
    expect(key.code).toBe(hex.slice(0, 4).toUpperCase());
    expect(key.code).toMatch(/^[0-9A-F]{4}$/);
  });

  it('signs the challenge text: ES256, raw r||s, base64url — and the public key verifies it', async () => {
    const key = await deviceKey(memoryStore());
    const challenge = 'c2lnbi1tZS1wbGVhc2U';
    const signature = base64UrlToBytes(await key.sign(challenge));
    expect(signature.byteLength).toBe(64);
    const publicKey = await crypto.subtle.importKey('jwk', key.publicKey, { name: 'ECDSA', namedCurve: 'P-256' }, true, [
      'verify',
    ]);
    const check = (text: string) =>
      crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, publicKey, signature, new TextEncoder().encode(text));
    expect(await check(challenge)).toBe(true);
    expect(await check(`${challenge}x`)).toBe(false);
  });

  it('names the device from the browser', () => {
    expect(
      deviceLabel(
        'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1',
      ),
    ).toBe('iPhone · Safari');
    expect(
      deviceLabel(
        'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36',
      ),
    ).toBe('Android · Chrome');
    expect(
      deviceLabel('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0 Safari/537.36 Edg/131.0'),
    ).toBe('Mac · Edge');
    expect(deviceLabel('')).toBe('Device · Browser');
  });
});
