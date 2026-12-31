/** What a person is told right before a provider's own page, whichever screen the sign-in started on. */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { dataManager, OAuthEventType } from '@sdk';
import { SignInNoticeModal } from '@src/components/oauth/SignInNoticeModal';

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

  it('closed, the sign-in is told no', async () => {
    const answer = said();
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(answer).toHaveBeenCalledExactlyOnceWith(false);
  });
});
