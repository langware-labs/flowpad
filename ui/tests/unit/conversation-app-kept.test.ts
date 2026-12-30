/** What an app keeps for its next visit to a conversation: in Flowpad on this computer, and in the browser on the hub. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WebApp } from '@sdk';
import { setSupportedPagesForHubMode } from '@sdk/utils/hub-runtime';
import { keep, readKept } from '@src/components/conversation-app/kept';

const place = { app: 'findings', conversation: '33333333-3333-4333-8333-333333333333' };
const other = { ...place, conversation: '44444444-4444-4444-8444-444444444444' };
afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
  setSupportedPagesForHubMode(['desk', 'hub']);
});

describe('what an app keeps', () => {
  it('goes one at a time, then only the newest, and is read before it arrived', async () => {
    const waiting: (() => void)[] = [];
    const save = vi.spyOn(WebApp, 'savePageData').mockImplementation(() => new Promise((done) => waiting.push(done)));
    vi.spyOn(WebApp, 'pageData').mockResolvedValue({ input: null, saved: 'of the other one' });
    const all = Promise.all([1, 2, 3, 4].map((n) => keep(place, n)));
    expect([await readKept(place), await readKept(other)]).toEqual([4, 'of the other one']);
    expect(save.mock.calls).toEqual([[1, place]]);
    waiting[0]();
    await vi.waitFor(() => expect(save.mock.calls).toEqual([[1, place], [4, place]]));
    waiting[1]();
    await all;
    expect(await readKept(place), 'nothing is on its way: Flowpad says what is kept').toBe('of the other one');
    expect(localStorage.length).toBe(0);
  });

  it('says that it was refused, and sends the next one', async () => {
    const save = vi.spyOn(WebApp, 'savePageData').mockRejectedValueOnce(new Error('too much')).mockResolvedValue();
    await expect(keep(place, 'x')).rejects.toThrow('too much');
    await keep(place, 'y');
    expect(save).toHaveBeenLastCalledWith('y', place);
  });

  it('stays in this browser on the hub, which holds nothing for an app', async () => {
    setSupportedPagesForHubMode(['hub']);
    const asked = [vi.spyOn(WebApp, 'savePageData'), vi.spyOn(WebApp, 'pageData')];
    await keep(place, { seen: 2 });
    expect([await readKept(place), await readKept(other)]).toEqual([{ seen: 2 }, null]);
    asked.forEach((call) => expect(call).not.toHaveBeenCalled());
  });
});
