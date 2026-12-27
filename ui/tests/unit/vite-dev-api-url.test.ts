import { SDKConfig } from '@sdk/config/SDKConfig';
import { describe, expect, it } from 'vitest';
import { devApiUrl } from '../../vite.shared';

// The dev page is served on `localhost`, and a session cookie belongs to one host name: a page told to call
// `127.0.0.1` sends its API calls and WebSocket without the cookie, and the hub page loops on login.

function sdkConfigFor(viteApiUrl: string): SDKConfig {
  const url = new URL(devApiUrl(viteApiUrl));
  return new SDKConfig({
    api_protocol: url.protocol.replace(':', ''),
    api_host: url.hostname,
    api_port: Number(url.port),
    deploy_env: 'local',
    auth_provider: 'local',
    flowpad_app_host: 'flowpad.app',
    check_refresh_token: false,
    ui_version: '',
  });
}

describe('the backend address the dev page is given', () => {
  it('spells 127.0.0.1 as localhost, so calls and the WebSocket carry the cookie of the page', () => {
    const config = sdkConfigFor('http://127.0.0.1:8093');
    expect(config.httpBaseUrl).toBe('/api/v1');
    expect(config.wsUrl).toBe('ws://localhost:8093/api/v1/connect/ws');
  });

  it.each([
    'http://localhost:8093',
    'https://hub.example.com',
    'http://127.0.0.1.example.com:8093',
    'http://127.0.0.10:8093',
    'http://example.com:8093/?next=127.0.0.1',
  ])('leaves %s as it is', (url) => {
    expect(devApiUrl(url)).toBe(url);
  });
});
