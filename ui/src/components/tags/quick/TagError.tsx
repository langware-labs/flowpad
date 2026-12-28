import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import './quick-tag.css';

/** Why a change of a tag did not go through, as thrown or as a sentence; nothing without an error. */
export function TagError({
  error,
  fallback = '',
  className,
}: {
  error: unknown;
  fallback?: string;
  className?: string;
}) {
  if (!error) return null;
  return (
    <p role="alert" className={cn('tag-error', className)}>
      {typeof error === 'string' ? error : errorMessage(error, fallback)}
    </p>
  );
}
