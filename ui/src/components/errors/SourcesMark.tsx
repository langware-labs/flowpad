import { type ReactNode, useState } from 'react';
import { Plural } from '@lingui/react/macro';
import type { DataSource } from '@sdk';
import { SourceGlyph } from '@src/components/data-sources/SourceGlyph';
import { useSourceSpecs } from '@src/components/data-sources/use-source-specs';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { cn } from '@src/lib/utils';
import { detailsShown, useDetailsShown } from '@src/notifications/error-details-store';
import { errorAt, placeOf } from './app-error';
import { ErrorChip, ErrorMark } from './ErrorChip';
import { ErrorLines } from './ErrorsList';
import { useSourceErrors } from './use-error-at';

/** A page's own mark of its sources that do not work: one says what it is, several are counted and listed. */
export function SourcesMark({ sources, footer }: { sources: DataSource[]; footer: ReactNode }) {
  const errors = useSourceErrors(sources);
  const { specFor } = useSourceSpecs();
  const [open, setOpen] = useState(false);
  const covered = useDetailsShown();
  if (!errors.length) return null;
  if (errors.length === 1) {
    const [error] = errors;
    const source = sources.find((s) => placeOf.source(s.id) in error.places)!;
    return (
      <ErrorChip
        shown={errorAt(errors, placeOf.source(source.id))!}
        icon={<SourceGlyph source={source} spec={specFor(source.provider)} className="size-3.5 shrink-0" />}
        align="end"
      />
    );
  }
  // The mark is as loud as the loudest of them.
  const loudest = errors.find((e) => !e.dismissed && e.tone === 'red') ?? errors.find((e) => !e.dismissed) ?? errors[0];
  return (
    <Popover open={open} onOpenChange={(next) => (next || !detailsShown()) && setOpen(next)}>
      <PopoverTrigger asChild>
        <ErrorMark error={loudest}>
          <Plural value={errors.length} one="# error" other="# errors" />
        </ErrorMark>
      </PopoverTrigger>
      <PopoverContent
        align="end"
        className={cn('flex max-h-[70vh] w-[480px] max-w-[calc(100vw-16px)] flex-col p-0', covered && 'invisible')}
        onOpenAutoFocus={(e) => e.preventDefault()}
        data-testid="error-mark-list"
      >
        <div className="min-h-0 flex-1 overflow-y-auto">
          <ErrorLines errors={errors} onLeave={() => setOpen(false)} />
        </div>
        {footer}
      </PopoverContent>
    </Popover>
  );
}
