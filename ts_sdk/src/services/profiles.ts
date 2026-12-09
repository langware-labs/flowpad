import apiClient from '../client';

/** Another account on this machine — its own instance (`flow_sdk/profiles`). */
export interface FlowpadProfile {
  instance: string;
  /** The shown name: the person's own, else the account's email. */
  name: string | null;
  email: string | null;
  running: boolean;
  /** The profile this page is served by. */
  current: boolean;
  default: boolean;
}

export type ProfileSignIn =
  | { status: 'waiting'; instance: string }
  | { status: 'ready'; instance: string }
  /** That account already has the profile `existing`; nothing was added. */
  | { status: 'duplicate'; existing: string; email: string | null };

const BASE = '/api/v1/profiles';

export const profiles = {
  /** `enabled` is false wherever profiles do not exist (the hub, a hub box, a dev instance). */
  async list(): Promise<{ enabled: boolean; profiles: FlowpadProfile[] }> {
    try {
      return await apiClient.get(BASE);
    } catch {
      return { enabled: false, profiles: [] }; // a backend from before profiles
    }
  },
  /** A new empty profile; its sign-in opens in the browser, asking for a different account. */
  add: (): Promise<{ instance: string }> => apiClient.post(BASE),
  signIn: (instance: string): Promise<ProfileSignIn> => apiClient.get(`${BASE}/${instance}/sign-in`),
  /** Starts the profile if it is down and answers the URL that opens it in this window. */
  enter: (instance: string): Promise<{ url: string }> => apiClient.get(`${BASE}/${instance}/enter`),
  rename: (instance: string, name: string): Promise<void> => apiClient.patch(`${BASE}/${instance}`, { name }),
  /** Also cancels an add that is still waiting for its sign-in. */
  remove: (instance: string): Promise<void> => apiClient.delete(`${BASE}/${instance}`),
};
