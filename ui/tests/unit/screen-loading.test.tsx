// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react';
import { lazy, Suspense } from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { ScreenLoading } from '@src/components/ui/screen-loading';

afterEach(cleanup);

describe('ScreenLoading', () => {
  it('shows a spinner until the lazy screen arrives, then makes way for it', async () => {
    let deliver!: (module: { default: () => JSX.Element }) => void;
    const Screen = lazy(() => new Promise<{ default: () => JSX.Element }>((resolve) => (deliver = resolve)));
    render(
      <Suspense fallback={<ScreenLoading />}>
        <Screen />
      </Suspense>,
    );
    expect(screen.getByTestId('screen-loading').querySelector('svg')).toBeTruthy();

    await act(async () => deliver({ default: () => <p>the screen</p> }));
    expect(screen.getByText('the screen')).toBeTruthy();
    expect(screen.queryByTestId('screen-loading')).toBeNull();
  });
});
