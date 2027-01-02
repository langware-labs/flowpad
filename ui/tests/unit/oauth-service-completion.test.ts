import { afterEach, describe, expect, it, vi } from 'vitest';

import { dataManager } from '@sdk/index';
import {
  type OAuthConsentNoticePayload,
  OauthFlow,
  OAuthEventType,
  OAuthService,
  OAuthStatus,
} from '@sdk/services/oauth/oauth-service';
import type { OAuthWindow } from '@sdk/services/oauth/oauth-window';
import { connectionManager } from '@sdk/websocket';

const TARGET = { type: 'project', id: '3f2504e0-4f89-41d3-9a0c-0305e82c3301' } as never;

class TestWindow implements OAuthWindow {
  private openState = true;
  private listeners = new Set<() => void>();

  open(): void {
    this.openState = true;
  }

  close(): void {
    this.openState = false;
  }

  get isOpen(): boolean {
    return this.openState;
  }

  onClosed(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  /** The user closes the consent window themselves. */
  userClosed(): void {
    this.openState = false;
    this.listeners.forEach((listener) => listener());
  }
}

describe('OAuthService terminal completion', () => {
  const service = OAuthService.getInstance();

  afterEach(() => {
    vi.restoreAllMocks();
    (service as unknown as { oAuthFlows: Map<string, OauthFlow> }).oAuthFlows.clear();
  });

  it.each([401, 403])('explains connection access refusal (%s)', async (status) => {
    vi.spyOn(dataManager, 'callAction').mockRejectedValue({
      response: { status, data: { message: 'Action is not allowed for this role' } },
    });
    await expect(service.connect('github')).rejects.toThrow('Connection access denied.');
  });

  it('preserves the backend explanation for other connection failures', async () => {
    vi.spyOn(dataManager, 'callAction').mockRejectedValue({
      response: { status: 503, data: { message: 'The provider is temporarily unavailable' } },
    });
    await expect(service.connect('github')).rejects.toThrow('The provider is temporarily unavailable');
  });

  it('completes an adopted grant without opening a popup', async () => {
    vi.spyOn(dataManager, 'callAction').mockResolvedValue({
      status: OAuthStatus.SUCCESS,
      oauth_request_id: 'adopted-grant',
    });
    vi.spyOn(service, 'test').mockResolvedValue({ ok: true });
    const popup = vi.spyOn(service, 'createOAuthPopupWindow');
    const emitted = vi.spyOn(dataManager, 'emit');
    await expect(service.connect('slack')).resolves.toBeNull();
    expect(popup).not.toHaveBeenCalled();
    expect(emitted).toHaveBeenCalledWith(
      OAuthEventType.OAUTH_FLOW_COMPLETE,
      expect.objectContaining({ provider: 'slack', status: OAuthStatus.SUCCESS }),
    );
  });

  it.each([true, false])(
    'says the sign-in’s notice first and opens the provider’s page only on a yes (%s)',
    async (yes) => {
      const answer = (id: string) => ({
        auth_url: `https://provider.example/authorize?pass=${id}`,
        oauth_request_id: id,
        kind: 'code',
        group: 'gmail',
        title: 'Gmail',
        provider_title: 'Google',
        notice: 'Shows your mail.',
      });
      const call = vi.spyOn(dataManager, 'callAction').mockResolvedValue(answer('later'));
      call.mockResolvedValueOnce(answer('asked'));
      const popup = vi.spyOn(service, 'createOAuthPopupWindow').mockResolvedValue(new TestWindow());
      const said = vi.fn((ask: OAuthConsentNoticePayload) => {
        expect(popup).not.toHaveBeenCalled();
        ask.answer(yes);
      });
      const ended = vi.fn();
      dataManager.on(OAuthEventType.CONSENT_NOTICE, said);
      dataManager.on(OAuthEventType.OAUTH_FLOW_COMPLETE, ended);
      try {
        const flow = await service.connect('google', undefined, undefined, { group: 'gmail', requester: 'screen-1' });
        expect(said).toHaveBeenCalledWith(
          expect.objectContaining({ title: 'Gmail', providerTitle: 'Google', notice: 'Shows your mail.' }),
        );
        expect(!!flow).toBe(yes);
        expect(popup).toHaveBeenCalledTimes(yes ? 1 : 0);
        // The first address may be stale once the notice is read (its pass lives a minute): a new one opens.
        if (yes) return expect(popup).toHaveBeenCalledWith(answer('later').auth_url, 'google');
        expect(call.mock.calls.at(-1)![0]).toMatchObject({ subpath: 'google/cancel' });
        expect(ended).toHaveBeenCalledWith(
          expect.objectContaining({ status: OAuthStatus.CANCELLED, group: 'gmail', requester: 'screen-1' }),
        );
      } finally {
        dataManager.off(OAuthEventType.CONSENT_NOTICE, said);
        dataManager.off(OAuthEventType.OAUTH_FLOW_COMPLETE, ended);
      }
    },
  );

  it('says which of the provider’s sign-ins finished, as the backend resolved it, and who asked', async () => {
    vi.spyOn(dataManager, 'callAction').mockResolvedValue({
      status: OAuthStatus.SUCCESS,
      oauth_request_id: 'adopted-grant',
      group: 'drive',
    });
    const test = vi.spyOn(service, 'test').mockResolvedValue({ ok: true });
    const emitted = vi.spyOn(dataManager, 'emit');
    await service.connect('google', undefined, undefined, {
      source: 'a-drive-source',
      account: 'work',
      requester: 'screen-1',
    });
    expect(test).toHaveBeenCalledWith('google', undefined, 'drive', 'work');
    expect(emitted).toHaveBeenCalledWith(
      OAuthEventType.OAUTH_FLOW_COMPLETE,
      expect.objectContaining({ provider: 'google', group: 'drive', account: 'work', requester: 'screen-1' }),
    );
  });

  it('sends the scopes a caller names, so a held grant that lacks one is not taken as it is', async () => {
    const call = vi.spyOn(dataManager, 'callAction').mockResolvedValue({ status: OAuthStatus.SUCCESS });
    vi.spyOn(service, 'test').mockResolvedValue({ ok: true });
    await service.connect('slack', undefined, undefined, { scopes: ['im:read', 'users:read'] });
    expect(call.mock.calls[0][0]).toMatchObject({ queryParameters: { scopes: 'im:read users:read' } });
  });

  it('presents a provider code handoff and submits it in the request body', async () => {
    const call = vi.spyOn(dataManager, 'callAction').mockResolvedValue({
      kind: 'manual',
      url: 'https://provider.example/authorize',
      state: 'code-state',
    });
    const emitted = vi.spyOn(dataManager, 'emit');
    const popup = vi.spyOn(service, 'createOAuthPopupWindow');
    vi.spyOn(service, 'test').mockResolvedValue({ ok: true });
    await expect(service.connect('anthropic')).resolves.toBeNull();
    expect(popup).not.toHaveBeenCalled();
    expect(emitted).toHaveBeenCalledWith(
      OAuthEventType.CODE_FLOW_START,
      expect.objectContaining({ provider: 'anthropic', state: 'code-state' }),
    );
    call.mockResolvedValue({});
    await service.submitAuthorizationCode({ provider: 'anthropic', state: 'code-state', url: '' }, ' code#code-state ');
    const action = call.mock.calls.at(-1)![0];
    expect(action.bodyParameters).toEqual({ state: 'code-state', code: 'code#code-state' });
    expect(action.queryParameters).toEqual({});
    expect(emitted).toHaveBeenCalledWith(
      OAuthEventType.OAUTH_FLOW_COMPLETE,
      expect.objectContaining({ provider: 'anthropic', status: OAuthStatus.SUCCESS }),
    );
  });

  it('drives loopback exchange and completes once when HTTP and WebSocket race', async () => {
    vi.spyOn(service, 'createOAuthPopupWindow').mockResolvedValue(new TestWindow());
    const probe = vi.spyOn(service, 'test').mockResolvedValue({ ok: true });
    const emitted = vi.spyOn(dataManager, 'emit');
    const call = vi
      .spyOn(dataManager, 'callAction')
      .mockResolvedValueOnce({
        kind: 'loopback',
        url: 'https://example.test/auth',
        state: 'loopback-request',
      })
      .mockImplementationOnce(async () => {
        await service.onOAuthMessage({ oauth_request_id: 'loopback-request', status: OAuthStatus.SUCCESS } as never);
        return { status: 'success' };
      });
    await service.connect('flowpad');
    await vi.waitFor(() => expect(probe).toHaveBeenCalledOnce());
    expect(call.mock.calls[1][0].subpath).toBe('flowpad/wait-callback');
    expect(emitted.mock.calls.filter(([event]) => event === OAuthEventType.OAUTH_FLOW_COMPLETE)).toHaveLength(1);
  });

  it('verifies a new grant at owner scope before attaching its target', async () => {
    const test = vi.spyOn(service, 'test').mockResolvedValue({ ok: true });
    const attach = vi.spyOn(service, 'attach').mockResolvedValue(undefined);
    const verifyAndAttach = (
      service as unknown as {
        verifyAndAttach: (
          provider: string,
          target?: typeof TARGET,
          sharedName?: string,
        ) => Promise<{ status: OAuthStatus; attachSuccess: boolean | null }>;
      }
    ).verifyAndAttach.bind(service);

    await expect(verifyAndAttach('slack', TARGET, 'SLACK_TOKEN')).resolves.toEqual({
      status: OAuthStatus.SUCCESS,
      attachSuccess: true,
    });
    expect(test).toHaveBeenCalledWith('slack', undefined, undefined, undefined);
    expect(attach).toHaveBeenCalledWith('slack', TARGET, 'SLACK_TOKEN');
    expect(test.mock.invocationCallOrder[0]).toBeLessThan(attach.mock.invocationCallOrder[0]);
  });

  it('always terminates a loopback flow when verification transport rejects', async () => {
    vi.spyOn(service, 'test').mockRejectedValue(new Error('provider unavailable'));
    const emitted = vi.spyOn(dataManager, 'emit');
    const flow = new OauthFlow(
      { provider: 'slack', auth_url: 'https://example.test/auth', oauth_request_id: 'request-1' },
      new TestWindow(),
      TARGET,
    );
    (service as unknown as { oAuthFlows: Map<string, OauthFlow> }).oAuthFlows.set('request-1', flow);

    await service.onOAuthMessage({
      oauth_request_id: 'request-1',
      status: OAuthStatus.SUCCESS,
    } as never);

    expect(emitted).toHaveBeenCalledWith(
      OAuthEventType.OAUTH_FLOW_COMPLETE,
      expect.objectContaining({
        provider: 'slack',
        status: OAuthStatus.ERROR,
        oauth_request_id: 'request-1',
        attachSuccess: null,
      }),
    );
  });

  it('always terminates a device flow when verification transport rejects', async () => {
    vi.spyOn(service, 'test').mockRejectedValue(new Error('provider unavailable'));
    vi.spyOn(dataManager, 'callAction')
      .mockResolvedValueOnce({
        kind: 'device',
        user_code: 'ABCD-EFGH',
        verification_uri: 'https://example.test/device',
        state: 'request-2',
      })
      .mockResolvedValueOnce({
        oauth_request_id: 'request-2',
        provider: 'github',
        status: 'pending',
      });
    const emitted = vi.spyOn(dataManager, 'emit');
    let complete:
      | ((message: { auth_method: string; oauth_request_id: string; status: string }) => Promise<void>)
      | undefined;
    vi.spyOn(connectionManager, 'on').mockImplementation((event, listener) => {
      if (event === 'on_llm_config_msg') {
        complete = listener as typeof complete;
      }
      return connectionManager;
    });

    await service.connect('github', TARGET);
    expect(complete).toBeTypeOf('function');
    await complete?.({ auth_method: 'github', oauth_request_id: 'request-2', status: 'success' });

    expect(emitted).toHaveBeenCalledWith(
      OAuthEventType.OAUTH_FLOW_COMPLETE,
      expect.objectContaining({
        provider: 'github',
        status: OAuthStatus.ERROR,
        oauth_request_id: 'request-2',
        attachSuccess: null,
      }),
    );
  });

  it.each(['code', undefined])('completes a Hub grant with kind %s from its addressed oauth_msg', async (kind) => {
    vi.spyOn(service, 'createOAuthPopupWindow').mockResolvedValue(new TestWindow());
    const probe = vi.spyOn(service, 'test').mockResolvedValue({ ok: true });
    const emitted = vi.spyOn(dataManager, 'emit');
    const call = vi.spyOn(dataManager, 'callAction').mockResolvedValue({
      ...(kind ? { kind } : {}),
      auth_url: 'https://hub.test/authorize',
      oauth_request_id: 'hub-request',
    });

    await service.connect('slack', undefined, undefined, { addAccount: true });
    await service.onOAuthMessage({
      oauth_request_id: 'hub-request',
      status: OAuthStatus.SUCCESS,
      account_key: 'second',
    });
    expect(probe).toHaveBeenCalledWith('slack', undefined, undefined, 'second');

    expect(call.mock.calls[0][0].carriesInitiator).toBe(true);
    expect(call).toHaveBeenCalledTimes(1);
    expect(emitted).toHaveBeenCalledWith(
      OAuthEventType.OAUTH_FLOW_COMPLETE,
      expect.objectContaining({ provider: 'slack', status: OAuthStatus.SUCCESS }),
    );
  });

  it('cancels the exact Hub request when the user closes its window, without polling', async () => {
    const emitted = vi.spyOn(dataManager, 'emit');
    const waitCallback = vi.spyOn(
      service as unknown as {
        waitCallback: OAuthService['test'];
      },
      'waitCallback',
    );
    const cancelFlow = vi
      .spyOn(
        service as unknown as {
          cancelFlow: OAuthService['test'];
        },
        'cancelFlow',
      )
      .mockResolvedValue({
        oauth_request_id: 'request-3',
        provider: 'slack',
        status: 'cancelled',
      } as never);
    const consent = new TestWindow();
    const flow = new OauthFlow(
      { provider: 'slack', auth_url: 'https://example.test/auth', oauth_request_id: 'request-3' },
      consent,
      TARGET,
    );
    (service as unknown as { oAuthFlows: Map<string, OauthFlow> }).oAuthFlows.set('request-3', flow);

    await (
      service as unknown as {
        drivePopupCallback: (flow: OauthFlow, kind: string) => Promise<void>;
      }
    ).drivePopupCallback(flow, 'code');
    consent.userClosed();

    await vi.waitFor(() =>
      expect(emitted).toHaveBeenCalledWith(
        OAuthEventType.OAUTH_FLOW_COMPLETE,
        expect.objectContaining({
          provider: 'slack',
          status: OAuthStatus.CANCELLED,
          oauth_request_id: 'request-3',
        }),
      ),
    );
    expect(waitCallback).not.toHaveBeenCalled();
    expect(cancelFlow).toHaveBeenCalledWith('slack', 'request-3', TARGET);
  });
});
