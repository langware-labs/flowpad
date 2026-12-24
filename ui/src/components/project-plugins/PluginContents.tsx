import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import { useQuery } from '@tanstack/react-query';
import { BriefcaseBusiness, Check, Info, Plus } from 'lucide-react';
import { useEffect, useState } from 'react';
import { AgentPlugin, type PluginCell, type PluginPart, type PluginView } from '@sdk';

import { ItemChip } from '@src/components/items/ItemCard';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { describeApiError } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';

import { chosenParts, PartPicker, partId } from './PartPicker';
import { Refused } from './plugin-ui';
import { kindName, partIcon, partName, reasonWords, refusalWords, TargetIcon, targetName } from './plugin-words';
import { useRefreshPlugin } from './use-plugin';

/** Every row and the header line up on this: the part, then one column for each agent. */
const columns = (n: number) => ({ gridTemplateColumns: `minmax(12rem,1fr) 116px repeat(${Math.max(n - 1, 0)},92px)` });

/** What is inside, and where each part works. A cell that is not a check says why when pressed. */
export function PluginContents({ projectId, plugin }: { projectId: string; plugin: PluginView }) {
  const [adding, setAdding] = useState(false);
  const agents = plugin.made_for;
  const grid = columns(agents.length);
  const count = plugin.parts.filter((p) => p.change !== 'gone').length;
  return (
    <>
      <div className="overflow-x-auto rounded-md border" data-testid="plugin-contents">
        <div className="grid min-h-[38px] items-center px-3" style={grid}>
          <span className="flex items-center gap-2 text-xs text-muted-foreground">
            {count === 1 ? <Trans>1 part</Trans> : <Trans>{count} parts</Trans>}
            <button
              type="button"
              className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
              title={t`Add from this project`}
              onClick={() => setAdding(true)}
              data-testid="plugin-add-parts"
            >
              <Plus className="h-3 w-3" />
              <Trans>Add</Trans>
            </button>
          </span>
          {agents.map((agent) => (
            <span
              key={agent}
              className="flex items-center justify-center gap-1.5 whitespace-nowrap text-xs font-medium"
              title={
                agent === 'others'
                  ? t`Cursor, Kiro, Antigravity, Devin and the other agents that load the shared plugin standard`
                  : undefined
              }
            >
              <TargetIcon target={agent} />
              {targetName(agent)}
              {agent === 'others' && <Info className="h-3 w-3 text-muted-foreground" />}
            </span>
          ))}
        </div>
        {plugin.parts.map((part) => (
          <PartRow key={partId(part)} part={part} grid={grid} />
        ))}
      </div>
      {plugin.stays.length > 0 && (
        <p className="flex items-center gap-2 text-xs text-muted-foreground" data-testid="plugin-stays">
          <BriefcaseBusiness className="h-3.5 w-3.5 shrink-0" />
          <Trans>Stays in the project, never released: {plugin.stays.join(', ')}</Trans>
        </p>
      )}
      {adding && <AddParts projectId={projectId} plugin={plugin} onClose={() => setAdding(false)} />}
    </>
  );
}

function PartRow({ part, grid }: { part: PluginPart; grid: React.CSSProperties }) {
  const Icon = partIcon(part.kind);
  const gone = part.change === 'gone';
  const mark = { '': '', new: t`New`, changed: t`Changed`, gone: t`Gone` }[part.change];
  return (
    <div
      className="grid min-h-[34px] items-center border-t px-3 text-sm"
      style={grid}
      data-testid={`plugin-part-row-${part.name}`}
    >
      <span className="flex min-w-0 items-center gap-2" title={part.description || undefined}>
        <Icon className="h-4 w-4 shrink-0 text-muted-foreground" />
        <span className={cn('truncate font-medium', gone && 'text-muted-foreground line-through')}>
          <bdi>{partName(part)}</bdi>
        </span>
        <span className="shrink-0 text-xs text-muted-foreground">{kindName(part.kind)}</span>
        {mark && <ItemChip>{mark}</ItemChip>}
      </span>
      {part.cells.map((cell) => (
        <Cell key={cell.target} part={part} cell={cell} />
      ))}
    </div>
  );
}

function Cell({ part, cell }: { part: PluginPart; cell: PluginCell }) {
  const [open, setOpen] = useState(false);
  if (cell.carry === 'as_is') {
    return (
      <span
        className="flex justify-center text-emerald-500"
        title={t`Works as it is`}
        data-testid={`plugin-cell-${cell.target}`}
      >
        <Check className="h-4 w-4" />
      </span>
    );
  }
  const [means, why] = reasonWords(part, cell.target, cell.reason);
  const name = partName(part);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          className="mx-auto block rounded-sm text-xs text-muted-foreground underline decoration-dotted underline-offset-2 hover:text-foreground data-[state=open]:text-foreground data-[state=open]:outline data-[state=open]:outline-1 data-[state=open]:outline-offset-[3px] data-[state=open]:outline-primary"
          title={why}
          data-testid={`plugin-cell-${cell.target}`}
        >
          {cell.carry === 'as_skill' ? <Trans>as a skill</Trans> : <Trans>left out</Trans>}
        </button>
      </PopoverTrigger>
      <PopoverContent side="top" sideOffset={10} className="w-80" data-testid="plugin-cell-why">
        <div className="flex items-center gap-2 text-sm font-medium">
          <TargetIcon target={cell.target} />
          {cell.carry === 'as_skill' ? <Trans>{name} goes in as a skill</Trans> : <Trans>{name} is left out</Trans>}
        </div>
        <p className="mt-2 text-sm">{means}</p>
        <p className="mt-1 text-xs text-muted-foreground">{why}</p>
        <div className="mt-3 flex justify-end">
          <Button size="sm" variant="outline" onClick={() => setOpen(false)}>
            <Trans>Got it</Trans>
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  );
}

function AddParts({ projectId, plugin, onClose }: { projectId: string; plugin: PluginView; onClose: () => void }) {
  const refresh = useRefreshPlugin(projectId, plugin.id);
  const { data: all } = useQuery({
    queryKey: ['plugin-parts', projectId],
    queryFn: () => AgentPlugin.candidates(projectId),
    refetchOnMount: 'always',
  });
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState('');
  useEffect(() => setChosen(new Set(plugin.parts.filter((p) => p.change !== 'gone').map(partId))), [plugin.parts]);
  const save = async () => {
    setBusy(true);
    setRefused('');
    try {
      await AgentPlugin.setParts(plugin.id, chosenParts(all ?? [], chosen));
      await refresh();
      onClose();
    } catch (error) {
      const { code, message } = describeApiError(error);
      setRefused(refusalWords(code, message));
      setBusy(false);
    }
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-[560px]">
        <DialogHeader>
          <DialogTitle>
            <Trans>What goes in</Trans>
          </DialogTitle>
        </DialogHeader>
        {all && <PartPicker all={all} chosen={chosen} onChange={setChosen} />}
        {refused && <Refused>{refused}</Refused>}
        <DialogFooter>
          <Button size="sm" variant="outline" onClick={onClose}>
            <Trans>Cancel</Trans>
          </Button>
          <Button size="sm" disabled={!all || busy} onClick={() => void save()} data-testid="plugin-parts-save">
            <Trans>Save</Trans>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
