import { useEffect } from 'react';
import { asyncSdkInit } from '@sdk';
import { useAfterNavigation, useAfterPrimaryContent } from '@sdk/react/primary-content';

/** Primary identity, refs and content have rendered and painted before prefetch. */
export function useAsyncSdkInit(): void {
  const ready = useAfterPrimaryContent();
  useEffect(() => { if (ready) void asyncSdkInit(); }, [ready]);
  // Runs once: this only tries again a start that did not complete.
  useAfterNavigation(() => void asyncSdkInit());
}
