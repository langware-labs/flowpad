/**
 * The connections an agent needs, as round marks like the channel marks on the agent's page: only the ones it
 * uses, drawn in colour and without a plus when set, greyed with a plus when still to connect.
 */
import { Plus } from 'lucide-react';
import { useLingui } from '@lingui/react/macro';

import { sourceGlyphs } from '@src/components/data-sources/source-icon';
import { useSourceSpecs } from '@src/components/data-sources/use-source-specs';
import { cn } from '@src/lib/utils';

import type { SecretRow } from './project-secrets';

const MARK = 'relative grid size-8 shrink-0 place-items-center rounded-full border-[1.5px] border-border bg-background';

export function AgentNeedMarks({ rows, onOpen }: { rows: SecretRow[]; onOpen: () => void }) {
  const { t } = useLingui();
  const { specFor } = useSourceSpecs();
  const marks = rows.flatMap((row) => {
    const spec = specFor(row.name);
    return spec ? [{ row, Glyph: sourceGlyphs(spec, null).Base, title: spec.title || row.name }] : [];
  });
  if (marks.length === 0) return null;
  return (
    <div className="flex items-center gap-2" data-testid="agent-ide-needs">
      {marks.map(({ row, Glyph, title }) => {
        const set = row.status === 'set';
        return (
          <button
            key={row.name}
            type="button"
            title={set ? t`${title} — connected` : t`${title} — not connected yet`}
            onClick={set ? undefined : onOpen}
            className={cn(MARK, !set && 'opacity-50 grayscale hover:opacity-80', set && 'cursor-default')}
            data-testid={`agent-ide-need-${row.name}`}
            data-connected={set}
          >
            <Glyph className={cn('size-[17px]', set && 'text-primary')} />
            {!set && (
              <span className="absolute -bottom-0.5 -end-0.5 grid size-3.5 place-items-center rounded-full bg-muted-foreground text-background">
                <Plus className="size-2.5" />
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}
