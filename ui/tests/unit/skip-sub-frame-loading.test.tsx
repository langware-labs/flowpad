/** The router the app renders with (`main.tsx`): a navigation that settles within a frame never shows as loading. */
import { act, render, screen } from '@testing-library/react';
import { createBrowserRouter, Outlet, RouterProvider, useLocation, useNavigation } from 'react-router';
import { afterEach, expect, it } from 'vitest';
import { skipSubFrameLoading } from '@src/navigation/skip-sub-frame-loading';

let release: (() => void) | null = null;
const slow = () =>
  new Promise<null>((resolve) => {
    release = () => resolve(null);
  });
let router: ReturnType<typeof createBrowserRouter>;

/** Renders the app's way; returns every (page, navigation state) pair React drew. */
function app(): string[] {
  const drawn: string[] = [];
  function Page() {
    const state = useNavigation().state;
    const path = useLocation().pathname;
    drawn.push(`${path} ${state}`);
    return (
      <>
        <p>{`${path} ${state}`}</p>
        <Outlet />
      </>
    );
  }
  window.history.replaceState(null, '', '/');
  router = createBrowserRouter([
    {
      element: <Page />,
      children: [
        { path: '/', element: null },
        { path: '/warm', element: null, loader: () => Promise.resolve(null) },
        { path: '/slow', element: null, loader: slow },
        {
          path: '/broken',
          element: null,
          errorElement: <p>broken</p>,
          loader: () => Promise.reject(new Error('no such page')),
        },
      ],
    },
  ]);
  render(<RouterProvider router={skipSubFrameLoading(router)} unstable_useTransitions={false} />);
  drawn.length = 0;
  return drawn;
}

const frame = () => act(() => new Promise<void>((resolve) => requestAnimationFrame(() => resolve())));

afterEach(() => {
  router.dispose();
  window.history.replaceState(null, '', '/');
});

it('a warm navigation goes straight to its page: the page being left is never redrawn as loading', async () => {
  const drawn = app();
  await act(() => router.navigate('/warm'));
  await frame();
  expect(drawn).toEqual(['/warm idle']);
});

it('a slow one does show as loading, then arrives', async () => {
  const drawn = app();
  let done!: Promise<void>;
  act(() => {
    done = router.navigate('/slow');
  });
  await frame();
  await frame();
  expect(drawn).toEqual(['/ loading']);
  await act(async () => {
    release?.();
    await done;
  });
  expect(drawn.at(-1)).toBe('/slow idle');
});

it('a navigation replaced by another ends on the second, with no late loading state after it', async () => {
  const drawn = app();
  act(() => void router.navigate('/slow'));
  await act(() => router.navigate('/warm'));
  await frame();
  await frame();
  expect(drawn).toEqual(['/warm idle']);
});

it('a failed loader still reaches the error screen', async () => {
  app();
  await act(() => router.navigate('/broken'));
  expect(screen.getByText('broken')).toBeTruthy();
});
