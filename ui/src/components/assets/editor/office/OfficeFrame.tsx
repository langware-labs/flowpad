import type { ReactNode, RefObject } from 'react';
import { Trans } from '@lingui/react/macro';

/** Which Office editor this is: the start of its test ids. */
export type OfficeKind = 'docx' | 'pptx';

/** An Office editor's area: the document, and over it why it is not there yet or cannot be shown. */
export function OfficeFrame({
  kind,
  containerRef,
  error,
  loading,
  children,
}: {
  kind: OfficeKind;
  containerRef: RefObject<HTMLDivElement>;
  error: string | null;
  loading: boolean;
  children: ReactNode;
}) {
  return (
    <div ref={containerRef} className="relative flex h-full w-full" data-testid={`${kind}-editor`}>
      {children}
      {error ? (
        <div className="absolute inset-0 flex items-center justify-center bg-background p-6">
          <div
            role="alert"
            className="rounded-md border border-destructive bg-destructive/10 px-4 py-3 text-sm"
            data-testid={`${kind}-error`}
          >
            <Trans>Could not open this document: {error}</Trans>
          </div>
        </div>
      ) : loading ? (
        <div className="absolute inset-0 flex items-center justify-center bg-background text-sm text-muted-foreground">
          <Trans>Loading…</Trans>
        </div>
      ) : null}
    </div>
  );
}
