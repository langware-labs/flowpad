/**
 * Remote access — a person's own machine, reached through the hub: is it locked, unlock it for a
 * while, lock it, offer this browser as one of its devices, open its Remote control conversation.
 *
 * One hub action (`compute_node/<id>/remote-access`, body `{op, …}`), forwarded verbatim by the
 * local server. The hub relays to the machine and returns the machine's answer; the machine is the
 * authority for "locked" and checks the fingerprint and the device's signature itself.
 */
import { dataManager } from '../APIEntity';
import { signWithPasskey, type PasskeyAssertion } from './access-key';
import { deviceKey, deviceLabel, type DeviceKey } from './device-key';
import { hubAction } from './hub-action';

/** Whether the asking device is on the machine's list. */
export type RemoteAccessDevice = 'approved' | 'pending' | 'unknown';

export interface RemoteAccessStatus {
  /** The machine takes only its Remote control conversation while locked. */
  locked_node: boolean;
  /** True between an unlock and `open_until`. */
  open: boolean;
  open_until: string | null;
  hours: number | null;
  hours_options: number[];
  /** How the machine last closed, in its own words; null while open or when it never was. */
  last_off: 'expired' | 'locked' | null;
  has_key: boolean;
  /** The assistant on the machine is working — it does so whether or not the machine is open. */
  running: boolean;
  last_answer: string | null;
  /** A question the assistant asked and nobody answered yet. */
  pending_question: { text: string; options: string[] } | null;
  device: RemoteAccessDevice;
  devices_count: number;
}

export interface RemoteAccessChallenge {
  /** base64url; what the passkey signs, and — as text — what the device key signs. */
  challenge: string;
  hours: number;
  expires_at: string;
  rp_id: string;
  origin: string;
  /** The passkeys the machine accepts (base64url credential ids). */
  credential_ids: string[];
}

export interface RemoteAccessConversation {
  conversation_id: string;
  typeid: string;
}

/** The hours a machine offers when it names none. */
export const REMOTE_ACCESS_HOURS = [1, 3, 10, 24];

/** The id part of a `compute_node-<id>` typeid; an id is returned as is. */
export function computeNodeId(nodeOrTypeId: string): string {
  return nodeOrTypeId.replace(/^compute_node-/, '');
}

function call<R>(node: string, op: string, body: Record<string, unknown> = {}): Promise<R> {
  const info = hubAction('remote-access', 'compute_node', computeNodeId(node), 'POST');
  info.bodyParameters = { op, ...body };
  return dataManager.callAction<undefined, R>(info);
}

/**
 * Why a remote-access call was refused, in the hub's word: `disconnected` (the machine is off, or
 * Flowpad is closed on it), `device_not_approved`, `locked`, or the machine's own text. Null for a
 * failure that is not a refusal (no network, a 500).
 */
export function remoteAccessReason(error: unknown): string | null {
  const response = (error as { response?: { status?: number; data?: unknown } } | null)?.response;
  if (response?.status !== 409) return null;
  const data = response.data as Record<string, unknown> | undefined;
  const nested = [data, data?.detail, data?.data, data?.error] as (Record<string, unknown> | undefined)[];
  for (const part of nested) {
    if (part && typeof part === 'object' && typeof part.reason === 'string') return part.reason;
  }
  return typeof data?.message === 'string' ? data.message : 'refused';
}

/** How an unlock ended when it did not open the machine. */
export type UnlockFailure = 'cancelled' | 'unsupported' | 'disconnected' | 'not_approved' | 'refused';

/** Sort a failed unlock: the browser's own errors first, then the hub's refusal. */
export function unlockFailure(error: unknown): UnlockFailure {
  const name = (error as { name?: string } | null)?.name;
  if (name === 'NotAllowedError' || name === 'AbortError') return 'cancelled';
  if (name === 'NotSupportedError' || name === 'SecurityError') return 'unsupported';
  const reason = remoteAccessReason(error);
  if (reason === 'disconnected') return 'disconnected';
  if (reason && reason.includes('device_not_approved')) return 'not_approved';
  return 'refused';
}

export class RemoteAccessService {
  /** The machine's own answer. `deviceId` asks whether that device is on its list. */
  status(node: string, deviceId?: string): Promise<RemoteAccessStatus> {
    return call(node, 'status', deviceId ? { device_id: deviceId } : {});
  }

  /** Ask the machine for a challenge to unlock it for `hours`. Refused for a device not on its list. */
  challenge(node: string, hours: number, deviceId: string): Promise<RemoteAccessChallenge> {
    return call(node, 'challenge', { hours, device_id: deviceId });
  }

  /** Hand the machine the passkey's answer and the device's signature over the same challenge. */
  unlock(
    node: string,
    answer: { assertion: PasskeyAssertion; device_id: string; device_signature: string },
  ): Promise<RemoteAccessStatus> {
    return call(node, 'unlock', answer);
  }

  /** Lock now. No fingerprint. `deviceId` makes the answer say where that device stands, as `status` does. */
  lock(node: string, deviceId?: string): Promise<RemoteAccessStatus> {
    return call(node, 'lock', deviceId ? { device_id: deviceId } : {});
  }

  /**
   * Offer this browser to the machine, for the request its scanned code carries. It becomes
   * PENDING there; the person approves it at the machine, against the same short code.
   */
  deviceOffer(
    node: string,
    offer: { request_id: string; device_id: string; public_key: JsonWebKey; label: string; kind?: string },
  ): Promise<{ pending: boolean; code: string }> {
    return call(node, 'device_offer', offer);
  }

  /** The machine's Remote control conversation, made on first ask. */
  conversation(node: string): Promise<RemoteAccessConversation> {
    return call(node, 'conversation');
  }

  /** `deviceOffer` with this browser's own key, under `name` (what the person called it) or what the browser says it is. */
  async offerThisDevice(
    node: string,
    requestId: string,
    key?: DeviceKey,
    name?: string,
  ): Promise<{ pending: boolean; code: string }> {
    const device = key ?? (await deviceKey());
    const kind = deviceLabel();
    return this.deviceOffer(node, {
      request_id: requestId,
      device_id: device.deviceId,
      public_key: device.publicKey,
      label: name?.trim() || kind,
      kind,
    });
  }

  /**
   * Unlock the machine for `hours` from this browser: the machine's challenge, the fingerprint
   * (the browser's passkey prompt), the device key's signature, then the machine's verdict.
   * Throws what failed — sort it with {@link unlockFailure}.
   */
  async unlockWithPasskey(node: string, hours: number, key?: DeviceKey): Promise<RemoteAccessStatus> {
    const device = key ?? (await deviceKey());
    const asked = await this.challenge(node, hours, device.deviceId);
    const assertion = await signWithPasskey({
      challenge: asked.challenge,
      keys: asked.credential_ids.map((id) => ({ credential_id: id, transports: [] })),
    });
    return this.unlock(node, {
      assertion,
      device_id: device.deviceId,
      device_signature: await device.sign(asked.challenge),
    });
  }
}

export const remoteAccess = new RemoteAccessService();

/** What the assistant's side of a Remote control message carries (`metadata.rc`). */
export interface RemoteControlMessageMeta {
  kind: 'text' | 'question' | 'done' | 'error';
  options?: string[];
  message_id?: string;
  /** For `error`: `locked`, `disconnected`, or the machine's text. */
  reason?: string;
}

/** The `metadata.rc` of a message, else null. Only the assistant's lines (and refusals) carry one. */
export function remoteControlMetaOf(
  metadata: Record<string, unknown> | null | undefined,
): RemoteControlMessageMeta | null {
  const rc = metadata?.rc as Partial<RemoteControlMessageMeta> | undefined;
  if (!rc || typeof rc !== 'object' || typeof rc.kind !== 'string') return null;
  return {
    kind: rc.kind,
    options: Array.isArray(rc.options) ? rc.options.filter((o): o is string => typeof o === 'string') : undefined,
    message_id: typeof rc.message_id === 'string' ? rc.message_id : undefined,
    reason: typeof rc.reason === 'string' ? rc.reason : undefined,
  };
}

/** The channel and the name the assistant's lines carry in a Remote control conversation. */
export const REMOTE_CONTROL_CHANNEL = 'remote_control';
export const REMOTE_CONTROL_ASSISTANT_NAME = 'Flowpad Assistant';

/** True for the assistant's side of a Remote control conversation: its lines carry `metadata.rc`, or its name. */
export function isRemoteControlAssistant(
  message: { metadata?: Record<string, unknown> | null; sender_name?: string | null } | null | undefined,
): boolean {
  return !!remoteControlMetaOf(message?.metadata) || message?.sender_name?.trim() === REMOTE_CONTROL_ASSISTANT_NAME;
}
