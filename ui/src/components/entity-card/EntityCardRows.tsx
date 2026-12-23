import { CopyPathButton } from '@src/components/top-nav-bar/CopyPathButton';
import type { EntityCardRow } from './entity-card-rows';

/** A card's facts, one "label  value" line each; a value too long for its line is whole on hover. */
export function EntityCardRows({ rows }: { rows: EntityCardRow[] }) {
  return (
    <div className="space-y-0.5">
      {rows.map((row, i) => (
        <div key={i} className="flex items-baseline gap-2 text-[11px]">
          <span className="w-20 shrink-0 truncate text-muted-foreground">{row.label}</span>
          {row.copy ? (
            <CopyPathButton path={row.value} testId="entity-card-copy" className="min-w-0 flex-1 py-0" />
          ) : (
            <span className="min-w-0 truncate text-foreground" title={row.value}>
              {row.value}
            </span>
          )}
        </div>
      ))}
    </div>
  );
}
