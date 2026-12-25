/**
 * The automation chip on a message (docs/snippets/stream-inbox-automations.md).
 *
 * The chip is ⚡ + who, a link to the session an automation started. A rule on messages like this one
 * starts from the Vibe button beside the tags, or from the message menu.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router';

vi.mock('@src/hooks/use-favorites', () => ({ useFavorites: () => ({ isFavorited: () => null, toggleFavorite: vi.fn() }) }));
vi.mock('@src/components/conversation/useLocalUser', () => ({ useLocalUser: () => ({ localUser: { id: 'me', name: 'Me' } }) }));

import { MessageBubble } from '@src/components/conversation/MessageBubble';

afterEach(cleanup);

const message = { role: 'user', content: 'I see two charges of $49 on my card.', timestamp: '2026-10-10T10:41:00Z' } as never;

describe('an automation on a message', () => {
  it('shows ⚡ + the agent as a chip that opens the session', () => {
    const onOpen = vi.fn();
    render(
      <MemoryRouter>
        <MessageBubble
          message={message}
          flowMessageId="m-1"
          senderName="Dana Levi"
          automation={{ name: 'Billing helper', state: 'working', onOpen }}
        />
      </MemoryRouter>,
    );
    const chip = screen.getByTestId('message-automation-chip');
    expect(chip.textContent).toContain('Billing helper');
    expect(chip.getAttribute('data-status')).toBe('working');
    fireEvent.click(chip);
    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it('a session that never finished reads as a dashed chip', () => {
    render(
      <MemoryRouter>
        <MessageBubble message={message} flowMessageId="m-1" senderName="Dana" automation={{ name: 'Trip planner', state: 'failed', onOpen: vi.fn() }} />
      </MemoryRouter>,
    );
    expect(screen.getByTestId('message-automation-chip').className).toContain('border-dashed');
  });

  it('the header row carries no ⚡ of its own: a rule starts from the Vibe button', () => {
    render(
      <MemoryRouter>
        <MessageBubble message={message} flowMessageId="m-1" senderName="Dana Levi" automate={{ title: 'Automate messages like this', about: [], task: '' }} />
      </MemoryRouter>,
    );
    expect(screen.getByTestId('message-automate-button').getAttribute('aria-label')).toBe('Automate messages like this');
    expect(screen.queryByTestId('message-automation-chip')).toBeNull();
  });
});
