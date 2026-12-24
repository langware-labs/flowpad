/**
 * `useIssues` queries the hub-only `issue` entity (`GET /api/v1/graph/issue`), which the desktop
 * backend intentionally rejects with HTTP 409 whenever `_online()` (`is_logged_in() and not
 * is_local_mode()`) is false. On `/dock/home`, `VibeNewChat` -> `useHomeTiles` -> `useIssues`
 * runs on every fresh load, so `useIssues` must only enable its query when the client is
 * cloud-authenticated and not in Local privacy mode.
 */
import { cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  ContextEntitiesEnum,
  RuntimeKind,
  User,
  dataContext,
  dataManager,
  privacyManager,
} from '@sdk';
import apiClient from '@sdk/client';
import { useIssues } from '@src/components/asset-counters/issue-counters';

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.hub_issues_gate.rules: FAILING? useIssues queries hub-only /graph/issue
//       — gate on cloud auth & non-Local privacy mode; read rules before editing
// flowpad:endcapsule tag
describe('useIssues hub-only gate', () => {
  const prevBootstrap = dataContext.bootstrapInfo;
  const prevCloudLoggedIn = dataContext.cloudLoginAvailable;
  const prevPrivacyMode = privacyManager.mode;

  beforeEach(async () => {
    await dataManager.clearCache();
    dataContext.bootstrapInfo = { runtime: { kind: RuntimeKind.DESKTOP } } as never;
    dataContext.setCloudLoggedIn(false);
    await dataContext.setContextEntityTypeId(ContextEntitiesEnum.LocalUserTypeId, null);
    await dataContext.setContextEntityTypeId(ContextEntitiesEnum.CloudUserTypeId, null);
    privacyManager.adoptBootstrap('connected');
    vi.restoreAllMocks();
  });

  afterEach(async () => {
    cleanup();
    await dataManager.clearCache();
    dataContext.bootstrapInfo = prevBootstrap;
    dataContext.setCloudLoggedIn(prevCloudLoggedIn);
    await dataContext.setContextEntityTypeId(ContextEntitiesEnum.LocalUserTypeId, null);
    await dataContext.setContextEntityTypeId(ContextEntitiesEnum.CloudUserTypeId, null);
    privacyManager.adoptBootstrap(prevPrivacyMode);
    vi.restoreAllMocks();
  });

  it('does not query /graph/issue when desktop is signed out', () => {
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValue([] as never);
    const { result } = renderHook(() => useIssues());
    expect(getSpy).not.toHaveBeenCalled();
    expect(result.current).toEqual({ issues: [], isLoading: false });
  });

  it('does not query /graph/issue in Local privacy mode even when cloud-logged-in', () => {
    dataContext.setCloudLoggedIn(true);
    privacyManager.adoptBootstrap('local');
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValue([] as never);
    const { result } = renderHook(() => useIssues());
    expect(getSpy).not.toHaveBeenCalled();
    expect(result.current).toEqual({ issues: [], isLoading: false });
  });

  it('queries /graph/issue when desktop is cloud-logged-in and Connected', () => {
    dataContext.setCloudLoggedIn(true);
    privacyManager.adoptBootstrap('connected');
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValue([] as never);
    renderHook(() => useIssues());
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining('/graph/issue'), expect.anything());
  });

  it('queries /graph/issue on the Hub runtime when a user is signed in', async () => {
    dataContext.bootstrapInfo = { runtime: { kind: RuntimeKind.HUB } } as never;
    const hubUser = dataManager.updateEntityFromJson<User>({
      type: User.type,
      id: '11111111-1111-4111-8111-111111111111',
      email: 'hub@test.local',
    });
    await dataContext.setContextEntityTypeId(ContextEntitiesEnum.LocalUserTypeId, hubUser.typeId);
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValue([] as never);
    renderHook(() => useIssues());
    expect(getSpy).toHaveBeenCalledWith(expect.stringContaining('/graph/issue'), expect.anything());
  });
});
