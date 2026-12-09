/**
 * This browser's device key — what makes "this phone" one of the devices a machine allows.
 *
 * One ECDSA P-256 key pair per browser, made here and kept in IndexedDB. The private key is not
 * extractable: it can sign, and nothing can read it out. The machine holds the public key; at
 * unlock the browser signs the machine's challenge with it, beside the passkey's fingerprint.
 */
import { bytesToBase64Url } from './access-key';

const DB_NAME = 'flowpad-device-key';
const STORE = 'keys';
const RECORD = 'remote-control';
const ALGORITHM = { name: 'ECDSA', namedCurve: 'P-256' } as const;

/** Where the pair is kept. IndexedDB in a browser; a test hands its own. */
export interface DeviceKeyStore {
  get(): Promise<CryptoKeyPair | null>;
  /** Keeps `pair` unless one is already kept; answers the one that is kept. */
  putIfAbsent(pair: CryptoKeyPair): Promise<CryptoKeyPair>;
}

export interface DeviceKey {
  /** base64url of the SHA-256 of the raw public key, first 16 characters. */
  deviceId: string;
  /** The short code both screens show: first 4 hex of that SHA-256, upper case. */
  code: string;
  /** The public key as a JWK (ES256, P-256) — what the machine is offered. */
  publicKey: JsonWebKey;
  /** ES256 over the UTF-8 bytes of `challenge`: raw r||s, base64url. */
  sign(challenge: string): Promise<string>;
}

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(STORE);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

function inStore<T>(mode: IDBTransactionMode, work: (store: IDBObjectStore, done: (value: T) => void) => void) {
  return openDb().then(
    (db) =>
      new Promise<T>((resolve, reject) => {
        const tx = db.transaction(STORE, mode);
        let result: T;
        work(tx.objectStore(STORE), (value) => {
          result = value;
        });
        tx.oncomplete = () => {
          db.close();
          resolve(result);
        };
        tx.onerror = tx.onabort = () => {
          db.close();
          reject(tx.error);
        };
      }),
  );
}

/** The browser's own store: one record, shared by every tab of this origin. */
export const indexedDbDeviceKeyStore: DeviceKeyStore = {
  get: () =>
    inStore<CryptoKeyPair | null>('readonly', (store, done) => {
      const read = store.get(RECORD);
      read.onsuccess = () => done((read.result as CryptoKeyPair | undefined) ?? null);
    }),
  // Read and write in ONE transaction: two tabs that both found nothing end up with the same pair.
  putIfAbsent: (pair) =>
    inStore<CryptoKeyPair>('readwrite', (store, done) => {
      const read = store.get(RECORD);
      read.onsuccess = () => {
        const kept = read.result as CryptoKeyPair | undefined;
        if (kept) {
          done(kept);
          return;
        }
        store.put(pair, RECORD);
        done(pair);
      };
    }),
};

function hex(bytes: Uint8Array): string {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

/** The device's id and short code, both read off the SHA-256 of the raw public key. */
export async function deviceFingerprint(publicKey: CryptoKey): Promise<{ deviceId: string; code: string }> {
  const raw = await crypto.subtle.exportKey('raw', publicKey);
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', raw));
  return { deviceId: bytesToBase64Url(digest).slice(0, 16), code: hex(digest).slice(0, 4).toUpperCase() };
}

let held: Promise<DeviceKey> | null = null;

async function load(store: DeviceKeyStore): Promise<DeviceKey> {
  if (typeof crypto === 'undefined' || !crypto.subtle) {
    throw new DOMException('This browser cannot keep a device key', 'NotSupportedError');
  }
  let pair = await store.get();
  if (!pair) {
    // `false`: the private key cannot be exported. The public key of a pair always can.
    const made = (await crypto.subtle.generateKey(ALGORITHM, false, ['sign', 'verify'])) as CryptoKeyPair;
    pair = await store.putIfAbsent(made);
  }
  const { privateKey, publicKey } = pair;
  const [{ deviceId, code }, jwk] = await Promise.all([
    deviceFingerprint(publicKey),
    crypto.subtle.exportKey('jwk', publicKey),
  ]);
  return {
    deviceId,
    code,
    publicKey: jwk,
    sign: async (challenge) =>
      // WebCrypto's ECDSA signature is already the raw r||s the machine expects (not DER).
      bytesToBase64Url(
        new Uint8Array(
          await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, privateKey, new TextEncoder().encode(challenge)),
        ),
      ),
  };
}

/**
 * This browser's device key, made on first use. A custom `store` is read every time (tests); the
 * browser's own is read once per page.
 */
export function deviceKey(store?: DeviceKeyStore): Promise<DeviceKey> {
  if (store) return load(store);
  held ??= load(indexedDbDeviceKeyStore).catch((error) => {
    held = null;
    throw error;
  });
  return held;
}

/** "iPhone · Safari": what this device is called in a machine's list, read off the browser. */
export function deviceLabel(userAgent: string = typeof navigator === 'undefined' ? '' : navigator.userAgent): string {
  const device = /iPhone/.test(userAgent)
    ? 'iPhone'
    : /iPad/.test(userAgent)
      ? 'iPad'
      : /Android/.test(userAgent)
        ? 'Android'
        : /Macintosh|Mac OS X/.test(userAgent)
          ? 'Mac'
          : /Windows/.test(userAgent)
            ? 'Windows'
            : /Linux/.test(userAgent)
              ? 'Linux'
              : 'Device';
  const browser = /Edg\//.test(userAgent)
    ? 'Edge'
    : /Firefox\/|FxiOS/.test(userAgent)
      ? 'Firefox'
      : /Chrome\/|CriOS/.test(userAgent)
        ? 'Chrome'
        : /Safari\//.test(userAgent)
          ? 'Safari'
          : 'Browser';
  return `${device} · ${browser}`;
}
