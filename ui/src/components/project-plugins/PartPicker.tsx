import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import type { PluginCandidate, PluginPartKey, PluginPartKind } from '@sdk';

import { Checkbox } from '@src/components/ui/checkbox';
import { cn } from '@src/lib/utils';

import { kindName, partIcon, partName } from './plugin-words';

export const partId = (p: { kind: string; name: string }) => `${p.kind}:${p.name}`;

export const chosenParts = (all: PluginCandidate[], chosen: ReadonlySet<string>): PluginPartKey[] =>
  all.filter((c) => c.fits && chosen.has(partId(c))).map((c) => ({ kind: c.kind as PluginPartKind, name: c.name }));

/** What the project has, each to take or leave. What no plugin can hold is there too, with the reason. */
export function PartPicker({
  all,
  chosen,
  onChange,
}: {
  all: PluginCandidate[];
  chosen: ReadonlySet<string>;
  onChange: (next: ReadonlySet<string>) => void;
}) {
  const toggle = (id: string) => {
    const next = new Set(chosen);
    if (!next.delete(id)) next.add(id);
    onChange(next);
  };
  if (!all.length) {
    return (
      <p className="rounded-md border px-3 py-4 text-center text-sm text-muted-foreground">
        <Trans>The project has no skill, server, subagent, command or hook yet. You can add them later.</Trans>
      </p>
    );
  }
  return (
    <ul
      className="flex max-h-[45vh] flex-col divide-y overflow-y-auto rounded-md border"
      data-testid="plugin-parts-picker"
    >
      {all.map((part) => {
        const id = partId(part);
        const Icon = partIcon(part.kind);
        return (
          <li key={id}>
            <label className={cn('flex items-center gap-3 px-3 py-2', part.fits && 'cursor-pointer hover:bg-muted/60')}>
              <Checkbox
                checked={part.fits && chosen.has(id)}
                disabled={!part.fits}
                onCheckedChange={() => toggle(id)}
                data-testid={`plugin-part-${id}`}
              />
              <Icon className="h-4 w-4 shrink-0 text-muted-foreground" />
              <span
                className={cn(
                  'min-w-0 flex-1 truncate text-sm',
                  !(part.fits && chosen.has(id)) && 'text-muted-foreground',
                )}
              >
                {partName(part)}
              </span>
              <span className="shrink-0 text-xs text-muted-foreground">
                {part.fits ? kindName(part.kind) : t`Plugins cannot carry a Flowpad agent`}
              </span>
            </label>
          </li>
        );
      })}
    </ul>
  );
}
