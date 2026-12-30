import { Trans } from '@lingui/react/macro';
import { MarkdownView } from '@src/components/markdown-view';

/** How to get the value a question asks for, folded under it: the answer is the point of the screen. */
export function AskGuide({ guide }: { guide?: string }) {
  if (!guide) return null;
  return (
    <details className="text-sm" data-testid="ask-guide">
      <summary className="cursor-pointer text-muted-foreground">
        <Trans>How do I get it?</Trans>
      </summary>
      <div className="mt-2 rounded border bg-muted/30 p-3">
        <MarkdownView value={guide} compact />
      </div>
    </details>
  );
}
