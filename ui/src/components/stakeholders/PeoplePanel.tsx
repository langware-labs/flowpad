import { useMemo, useState, type ReactNode } from 'react';
import { X } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Project, TypeId, type IChatRoom, type StakeholderKind } from '@sdk';
import { ContactsDialog } from '@src/components/contact-picker/ContactsDialog';
import { SourceChip, useChannelAttribution } from '@src/components/conversation/channel-attribution';
import { personName } from '@src/components/conversation/participant-display';
import { Button } from '@src/components/ui/button';
import { useMembers } from '@src/hooks/use-members';

type Held = IChatRoom & { kind: StakeholderKind };

function Box({ title, count, children, testId }: { title: ReactNode; count: number; children: ReactNode; testId: string }) {
  return (
    <div className="flex flex-col divide-y rounded-md border" data-testid={testId}>
      <div className="flex items-center gap-2 px-3 py-2 text-xs font-semibold">
        {title}
        <span className="rounded-full bg-muted px-1.5 text-[10px] font-medium text-muted-foreground">{count}</span>
      </div>
      {children}
    </div>
  );
}

/**
 * Project Home's People tab: who has access (Members, the hub's roster) beside who the project is
 * about (Stakeholders: rooms and trusted people attached to it, kept on this computer). A stakeholder
 * is attached from the address book and detached here, with Undo.
 */
export function PeoplePanel({ project }: { project: Project }) {
  const { t } = useLingui();
  const typeId = useMemo(() => new TypeId(Project.type, project.id), [project.id]);
  const { members } = useMembers(typeId);
  const { attributionForChannel } = useChannelAttribution();
  const [book, setBook] = useState<'closed' | 'browse' | 'attach'>('closed');
  const [detached, setDetached] = useState<Held | null>(null);
  const held: Held[] = [
    ...project.stakeholders.rooms.map((r) => ({ ...r, kind: 'room' as const })),
    ...project.stakeholders.profiles.map((p) => ({ ...p, kind: 'person' as const })),
  ];
  const set = (entry: Held, attached: boolean) =>
    void project.setStakeholder(entry.kind, entry, attached).then(() => setDetached(attached ? null : entry));
  return (
    <section data-testid="project-people">
      <div className="mb-2 flex items-center gap-3">
        <h3 className="text-sm font-semibold text-foreground">
          <Trans>People</Trans>
        </h3>
        <Button variant="outline" size="sm" className="h-7 px-2 text-xs" onClick={() => setBook('browse')} data-testid="people-address-book">
          <Trans>Address book</Trans>
        </Button>
      </div>
      <div className="grid max-w-3xl grid-cols-1 items-start gap-3 sm:grid-cols-2">
        <Box title={<Trans>Members</Trans>} count={members.length} testId="people-members">
          {members.length === 0 && (
            <div className="px-3 py-2 text-xs text-muted-foreground">
              <Trans>No members</Trans>
            </div>
          )}
          {members.map((m, i) => (
            <div key={m.user_id || m.email || i} className="flex items-center gap-3 px-3 py-2 text-sm">
              <span className="flex size-5 shrink-0 items-center justify-center rounded-full bg-muted text-[10px] font-semibold">
                {personName(m).slice(0, 1).toUpperCase()}
              </span>
              <span className="truncate font-medium">{personName(m)}</span>
              <span className="truncate text-xs capitalize text-muted-foreground">{m.roles?.[0] ?? ''}</span>
            </div>
          ))}
        </Box>
        <Box title={<Trans>Stakeholders</Trans>} count={held.length} testId="people-stakeholders">
          {held.map((entry) => {
            const attribution = attributionForChannel(entry.channel);
            const channel = attribution?.label ?? entry.channel;
            return (
              <div
                key={`${entry.kind}:${entry.channel}:${entry.address}`}
                className="flex items-center gap-3 px-3 py-2 text-sm"
                data-testid="people-stakeholder"
              >
                <SourceChip attribution={attribution} iconOnly />
                <span className="truncate font-medium">{entry.name || entry.address}</span>
                <span className="truncate text-xs text-muted-foreground">
                  {entry.kind === 'room' ? <Trans>{channel} room</Trans> : entry.address}
                </span>
                <button
                  type="button"
                  className="ms-auto rounded p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
                  title={t`Detach from this project`}
                  aria-label={t`Detach from this project`}
                  onClick={() => set(entry, false)}
                  data-testid="people-detach"
                >
                  <X className="size-3.5" />
                </button>
              </div>
            );
          })}
          {detached && (
            <div className="flex items-center gap-2 px-3 py-2 text-xs text-muted-foreground" data-testid="people-detached">
              <Trans>{detached.name || detached.address} detached</Trans>
              <button type="button" className="font-medium text-foreground underline" onClick={() => set(detached, true)} data-testid="people-undo">
                <Trans>Undo</Trans>
              </button>
            </div>
          )}
          <button
            type="button"
            className="px-3 py-2 text-start text-xs text-muted-foreground hover:bg-accent"
            onClick={() => setBook('attach')}
            data-testid="people-attach"
          >
            <Trans>+ Attach room or person</Trans>
          </button>
        </Box>
      </div>
      <ContactsDialog
        open={book !== 'closed'}
        onOpenChange={(open) => !open && setBook('closed')}
        attachTo={book === 'attach' ? project : null}
      />
    </section>
  );
}
