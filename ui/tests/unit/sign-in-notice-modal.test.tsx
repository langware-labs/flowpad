/** What a person is told right before a provider's own page, whichever screen the sign-in started on. */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import { dataContext, dataManager, OAuthEventType, runtimeCaps, RuntimeKind } from '@sdk';
import apiClient from '@sdk/client';
import { openAskModal } from '@src/components/ask/ask-modal-store';
import { AskModalRoot } from '@src/components/ask/AskModal';
import { SignInNoticeModal } from '@src/components/oauth/SignInNoticeModal';

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() }, currentDock: null }),
}));

const NOTICE = 'Flowpad shows your mail as conversations.';
const said = () => {
  const answer = vi.fn();
  render(<SignInNoticeModal />);
  act(
    () =>
      void dataManager.emit(OAuthEventType.CONSENT_NOTICE, {
        provider: 'google',
        providerTitle: 'Google',
        title: 'Gmail',
        notice: NOTICE,
        answer,
      }),
  );
  return answer;
};

describe('SignInNoticeModal', () => {
  afterEach(cleanup);

  it('says what is read, where it goes and the policy, and goes on under the provider’s own name', async () => {
    const answer = said();
    const modal = screen.getByTestId('sign-in-notice');
    expect(modal).toHaveTextContent('Connect Gmail');
    expect(modal).toHaveTextContent(NOTICE);
    expect(modal).toHaveTextContent('never uses it to train AI models');
    expect(screen.getByRole('link', { name: 'Privacy policy' })).toHaveAttribute('href', 'https://flowpad.ai/privacy');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in with Google' }));
    expect(answer).toHaveBeenCalledExactlyOnceWith(true);
    expect(screen.queryByTestId('sign-in-notice')).toBeNull();
  });

  it('says it stays on your computer only where that is true', () => {
    said();
    expect(screen.getByTestId('sign-in-notice')).toHaveTextContent('stays on your computer');
    cleanup();
    const caps = vi.spyOn(dataContext, 'caps', 'get').mockReturnValue(runtimeCaps(RuntimeKind.SANDBOX));
    onTestFinished(() => caps.mockRestore());
    said();
    expect(screen.getByTestId('sign-in-notice')).not.toHaveTextContent('stays on your computer');
  });

  it('closed, the sign-in is told no', async () => {
    const answer = said();
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(answer).toHaveBeenCalledExactlyOnceWith(false);
  });

  it('opens above the question the sign-in was started from', async () => {
    vi.spyOn(apiClient, 'get').mockResolvedValue({ id: 'q-1', op: 'gmail', prompt: 'How?', fields: 'confirm' });
    render(<AskModalRoot />);
    act(() => openAskModal('q-1'));
    const layer = (el: HTMLElement) => Number(/z-\[(\d+)\]/.exec(el.className)?.[1] ?? 50);
    const question = layer(await screen.findByTestId('ask-modal'));
    said();
    expect(layer(screen.getByTestId('sign-in-notice'))).toBeGreaterThan(question);
  });
});
