import { describe, expect, it } from 'vitest';
import { RAIL_ITEMS } from '@src/components/collapsed-sidebar/rail-visibility';

describe('RAIL_ITEMS', () => {
  it('puts Tags between Automations and Connections on the desk rail and phone menu', () => {
    // Every other screen is opened by asking for it in the top bar (the smart
    // navigator). Stream Inbox stays ungated: a logout purges the hub's
    // conversations, and its screen is where "Login required" brings the user back in.
    expect(RAIL_ITEMS).toEqual(['chats', 'stream_inbox', 'calendar', 'automations', 'tags', 'credentials']);
  });
});
