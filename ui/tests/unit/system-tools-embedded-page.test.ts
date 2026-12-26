import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createSdkMainRealm, disposeAllOwnedSdkRealms, type OwnedSdkMainRealm } from '../_sdk_realm';

let realm: OwnedSdkMainRealm;
let asked: string[];

beforeEach(async () => {
  realm = await createSdkMainRealm('http://unit-tier-has-no-backend.invalid:80');
  asked = [];
  vi.spyOn(realm.sdk.apiClient, 'get').mockImplementation((url: string) => {
    asked.push(url.split('/').pop()!);
    return Promise.resolve({ per_type: [] });
  });
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  disposeAllOwnedSdkRealms();
  vi.restoreAllMocks();
});

async function anIndexRunEnds() {
  const report = { element_type: 'progress_report', attributes: { job_name: 'index', rows: [], text: 'complete' } };
  const node = new realm.sdk.TypeId('compute_node', '@local');
  realm.sdk.ConnectionManager.getInstance().emit('on_flow_data', node, report);
  await vi.advanceTimersByTimeAsync(6_000);
}

// Every open page hears the event, so what one page asks is asked once per page, all at the same moment.
describe('a page that hears an index run end', () => {
  it('asks nothing when it shows no indexing state', async () => {
    void realm.sdk.systemTools; // loading the SDK is what subscribes a page
    await anIndexRunEnds();
    expect(asked).toEqual([]);
  });

  it('asks for the index status once when it shows it', async () => {
    realm.sdk.systemTools.on('state_changed', () => {});
    await anIndexRunEnds();
    expect(asked).toEqual(['index-status']);
  });
});
