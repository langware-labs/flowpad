import { X } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import type { IChatRoom, Project, StakeholderKind } from '@sdk';
import { SourceChip, useChannelAttribution } from '@src/components/conversation/channel-attribution';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { useStakeholderProjects } from './use-stakeholders';

/**
 * The projects a room or a person is a stakeholder of, on its card: detach from one, attach to another.
 * `entries` is the room, or every profile of the person; an untrusted person cannot be attached.
 */
export function StakeholderProjects({
  kind,
  entries,
  trusted = true,
}: {
  kind: StakeholderKind;
  entries: IChatRoom[];
  trusted?: boolean;
}) {
  const { t } = useLingui();
  const { projects, holding } = useStakeholderProjects();
  if (!entries.length) return null;
  const held = holding(kind, entries);
  const free = projects.filter((p) => !held.includes(p));
  const set = (p: Project, attached: boolean) =>
    void Promise.all(
      entries
        .filter((e) => attached || p.holdsStakeholder(kind, e.channel, e.address))
        .map((e) => p.setStakeholder(kind, e, attached)),
    );
  return (
    <div className="flex flex-col divide-y rounded-md border" data-testid="stakeholder-projects">
      <div className="px-3 py-2 text-xs font-semibold">
        <Trans>Projects</Trans>
      </div>
      {held.map((p) => (
        <div key={p.id} className="flex items-center gap-3 px-3 py-2 text-sm" data-testid="stakeholder-project">
          <span className="truncate font-medium">{p.displayName}</span>
          <span className="text-xs text-muted-foreground">
            <Trans>stakeholder</Trans>
          </span>
          <button
            type="button"
            className="ms-auto rounded p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
            title={t`Detach from this project`}
            aria-label={t`Detach from this project`}
            onClick={() => set(p, false)}
            data-testid="stakeholder-project-detach"
          >
            <X className="size-3.5" />
          </button>
        </div>
      ))}
      <DropdownMenu>
        <DropdownMenuTrigger asChild disabled={!trusted || free.length === 0}>
          <button
            type="button"
            className="px-3 py-2 text-start text-xs text-muted-foreground hover:bg-accent disabled:opacity-50"
            title={trusted ? undefined : t`Trust this contact first: only a trusted contact can be attached`}
            data-testid="stakeholder-project-attach"
          >
            <Trans>+ Attach to project</Trans>
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="max-h-72 w-64 overflow-y-auto">
          {free.map((p) => (
            <DropdownMenuItem key={p.id} onSelect={() => set(p, true)} data-testid={`stakeholder-project-option-${p.id}`}>
              {p.displayName}
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

/** A room's card (address book): what it is, and the projects it is attached to. */
export function RoomDialog({ room, onClose }: { room: IChatRoom; onClose: () => void }) {
  const { attributionForChannel } = useChannelAttribution();
  const attribution = attributionForChannel(room.channel);
  const channel = attribution?.label ?? room.channel;
  const name = room.name || room.address;
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md" data-testid="room-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <SourceChip attribution={attribution} iconOnly />
            {name}
          </DialogTitle>
        </DialogHeader>
        <div className="flex flex-col gap-3 text-sm">
          <div className="min-w-0">
            <div className="truncate font-medium">{name}</div>
            <div className="truncate text-xs text-muted-foreground">
              <Trans>{channel} room</Trans>
            </div>
          </div>
          <StakeholderProjects kind="room" entries={[room]} />
        </div>
        <DialogFooter>
          <Button onClick={onClose}>
            <Trans>Done</Trans>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
