import type { ReactNode } from 'react';
import { useRef } from 'react';
import type { LucideIcon } from 'lucide-react';

import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@src/components/ui/dialog';

/** The one look of "the assistant has paused": an icon, what happened, and the ways on, best first. */
export function PauseDialog({
  icon: Icon,
  title,
  text,
  children,
  testId,
  onClose,
}: {
  icon: LucideIcon;
  title: string;
  text: string;
  children: ReactNode;
  testId: string;
  onClose: () => void;
}) {
  const body = useRef<HTMLDivElement>(null);
  return (
    <Dialog open onOpenChange={(next) => !next && onClose()}>
      <DialogContent
        className="sm:max-w-md"
        data-testid={testId}
        // The way forward takes the focus, not whichever control happens to come first.
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          body.current?.querySelector('button')?.focus();
        }}
      >
        <div ref={body} className="flex flex-col items-center gap-4 pt-2 text-center">
          <span className="rounded-full bg-primary/10 p-3 text-primary">
            <Icon className="h-6 w-6" aria-hidden="true" />
          </span>
          <DialogTitle className="text-xl">{title}</DialogTitle>
          <DialogDescription className="max-w-sm">{text}</DialogDescription>
          {children}
        </div>
      </DialogContent>
    </Dialog>
  );
}
