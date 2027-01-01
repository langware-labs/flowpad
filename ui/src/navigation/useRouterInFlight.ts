import { useContext } from 'react';
import { UNSAFE_DataRouterContext, UNSAFE_DataRouterStateContext } from 'react-router';

/**
 * Asks the router itself — not React's copy of its state — whether a navigation
 * is underway or has landed but is not on screen yet.
 *
 * `useNavigation()` and `useLocation()` are React state the router updates in a
 * transition, so they lag: a warm loader resolves and writes context before
 * React has rendered even the navigation's `loading` state. A view that reacts
 * to a context change in that window still sees `idle` and its own old URL.
 */
export function useRouterInFlight(): () => boolean {
  const router = useContext(UNSAFE_DataRouterContext)?.router;
  const renderedKey = useContext(UNSAFE_DataRouterStateContext)?.location.key;
  return () => !!router && (router.state.navigation.state !== 'idle' || router.state.location.key !== renderedKey);
}
