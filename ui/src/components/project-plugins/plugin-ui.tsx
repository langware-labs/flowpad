import { TriangleAlert } from 'lucide-react';
import type { ReactNode } from 'react';

/** Why something was not done, where it was asked for. */
export function Refused({ children }: { children: ReactNode }) {
  return (
    <div
      className="flex items-start gap-2 rounded-md border border-red-500 bg-red-500/15 px-3 py-2 text-sm text-foreground"
      role="alert"
      data-testid="plugin-refused"
    >
      <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-500" aria-hidden />
      <span className="min-w-0 flex-1">{children}</span>
    </div>
  );
}

/** Something to know before going on, with its one button. */
export function Heads({ children, action, testId }: { children: ReactNode; action?: ReactNode; testId: string }) {
  return (
    <div
      className="flex items-center gap-3 rounded-md border border-amber-500/50 bg-amber-500/10 px-3 py-2 text-sm text-foreground"
      role="status"
      data-testid={testId}
    >
      <TriangleAlert className="h-4 w-4 shrink-0 text-amber-500" aria-hidden />
      <span className="min-w-0 flex-1">{children}</span>
      {action}
    </div>
  );
}

/** A titled part of a page, with what can be done to all of it. */
export function Section({
  title,
  action,
  children,
  className,
}: {
  title: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={className}>
      <div className="mb-2 flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold text-foreground">{title}</h3>
        {action}
      </div>
      {children}
    </section>
  );
}
