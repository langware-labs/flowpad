import { useEffect } from 'react';
import { asyncSdkInit } from '@sdk';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';

/** Primary identity, refs and content have rendered and painted before prefetch. */
export function useAsyncSdkInit(): void {
  const ready = useAfterPrimaryContent();
  useEffect(() => { if (ready) void asyncSdkInit(); }, [ready]);
}
