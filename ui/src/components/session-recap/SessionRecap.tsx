import type { SessionRecapSuggestion } from '@sdk';
import { Button } from '@src/components/ui/button';
import { cn } from '@src/lib/utils';

/**
 * A session's recap (a `session.recap` value the backend wrote): where it stands, and what its person
 * could ask for next. Two parts, placed by the surface that shows them; neither knows that surface.
 */

/** The one line to decide on. */
export function RecapSummary({ summary, className }: { summary: string; className?: string }) {
  return (
    <div className={cn('text-sm font-medium text-foreground', className)} data-testid="recap-summary">
      {summary}
    </div>
  );
}

/** One button per suggestion: its label is the button, its description the prompt `onPick` gets. */
export function RecapSuggestions({
  suggestions,
  onPick,
  buttonClassName,
}: {
  suggestions: SessionRecapSuggestion[];
  onPick: (suggestion: SessionRecapSuggestion) => void;
  buttonClassName?: string;
}) {
  return (
    <>
      {suggestions.map((suggestion) => (
        <Button
          key={suggestion.label}
          variant="outline"
          size="sm"
          className={buttonClassName}
          title={suggestion.description}
          data-testid="recap-suggestion"
          onClick={() => onPick(suggestion)}
        >
          {suggestion.label}
        </Button>
      ))}
    </>
  );
}
