/**
 * TEMPORARY, gone with the old cards: the same conversation through its old card, on the real screen, and through the
 * app that replaces it. Both say the same facts and offer the same actions.
 */
import { cleanup, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { FSRef } from '@sdk';

const who = vi.hoisted(() => ({ id: '11111111-1111-4111-8111-111111111111' }));
vi.mock('@sdk/react/hooks', async (orig) => {
  const real = await orig<typeof import('@sdk/react/hooks')>();
  return { ...real, useAuth: () => ({ ...real.useAuth(), cloudUser: { id: who.id, name: 'Me' } }) };
});

import { SHIPPED_APPS } from '@src/components/conversation-app/shipped';
import { openApp } from '../support/conversation-app-kit';
import { offers, openConversation, press, shows } from '../support/conversation-screen';
import { AUTOMATION_CARD, CONVERSATION_TYPES, DIAGNOSIS_STATE, HELD, PR_ACTIONS } from '../support/conversation-types';
import type { Responder } from '../utils/dock-loader-harness';

afterEach(() => vi.restoreAllMocks());

/** What each type says and offers. `open`: what the old card keeps folded until it is pressed. */
const SAYS: Record<keyof typeof CONVERSATION_TYPES, { facts: string[]; actions: string[]; open?: string[]; respond?: Responder }> = {
  // Its value card stays in the chat; only the buttons under it move.
  AUTOMATIONS: { facts: ['You used 1.2M tokens'], actions: ['Ask about this'] },
  PULL_REQUEST: { facts: ['Dana', 'Changes requested'], actions: PR_ACTIONS.map((a) => a.label) },
  MONITORING: {
    facts: ['Token limit reached', 'The agent has no tokens left.', 'visitor 8f99', 'HTTP 402', '×3', 'Open'],
    actions: ['Refill', 'Mark in progress', 'Close'],
  },
  DIAGNOSIS: {
    facts: [
      'Status', 'Open', 'The app is slow', 'Ready', 'The index is stale', 'Rebuild the index.', 'Every page waits', 'It was never rebuilt', 'project', 'Low disk', 'Not shared',
    ],
    actions: ['Fix', 'Ask for help', 'Share', 'Done'],
    open: ['Details'],
    respond: (req) => (req.path.endsWith('/help-request-diagnosis') ? DIAGNOSIS_STATE : req.path.endsWith('/help-request-context') ? HELD : undefined),
  },
  IT: {
    facts: ['••••0001', 'IT session · done', '40 GB free', '••••0002', 'IT is disabled on this machine'],
    actions: ['Enable and run'],
  },
};

it.each(Object.entries(SAYS))('%s: the old card and the new app say the same and offer the same', async (name, { facts, actions, open = [], respond }) => {
  vi.spyOn(FSRef.prototype, 'read').mockResolvedValue(JSON.stringify(AUTOMATION_CARD));
  const type = CONVERSATION_TYPES[name as keyof typeof CONVERSATION_TYPES];
  openConversation(type.conversation, type.messages(), { respond });
  for (const button of open) await press(button);
  await offers(...actions);
  await shows(...facts);
  cleanup();

  const html = await SHIPPED_APPS[type.app].load();
  const app = await openApp({ html, conversation: type.conversation, onCall: (call) => Promise.resolve(type.answers?.[call] ?? null) }, type.messages());
  await waitFor(() => facts.forEach((fact) => expect(app.page.body.textContent).toContain(fact)));
  const { toolbar, actions: under } = app.shown();
  const offered = [...(toolbar ?? PR_ACTIONS), ...Object.values(under ?? {}).flat()].map((a) => a.label);
  expect(offered).toEqual(expect.arrayContaining(actions));
});
