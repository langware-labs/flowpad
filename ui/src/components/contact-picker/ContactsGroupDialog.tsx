import { useEffect, useState } from 'react';
import { Loader2, Trash2, UsersRound } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { accountOf, ContactsGroup, participantFromAccount, type ConversationParticipant } from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { useContext as useDataContext } from '@src/hooks/useContext';
import { notify } from '@src/notifications';
import { Button } from '@src/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@src/components/ui/dialog';
import { Input } from '@src/components/ui/input';
import { Label } from '@src/components/ui/label';
import { AddressBookButton } from './AddressBookButton';
import { ContactPicker } from './ContactPicker';

interface ContactsGroupDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Given: the group's card — rename it, change its members, delete it. Absent: a new group. */
  group?: ContactsGroup | null;
  /** The people to start a new group with (a conversation's participants). */
  initialMembers?: ConversationParticipant[];
}

/**
 * A contacts group: its name and its members, picked with the same autocomplete used when adding
 * people to a conversation. The saved group shows up in every ContactPicker dropdown, where selecting
 * it adds its members to the conversation. Opened on a group, it is that group's card.
 */
export function ContactsGroupDialog({ open, onOpenChange, group = null, initialMembers }: ContactsGroupDialogProps) {
  const { t } = useLingui();
  const ctx = useDataContext();
  const { cloudUser } = useAuth();
  const [name, setName] = useState('');
  const [members, setMembers] = useState<ConversationParticipant[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    setName(group?.name ?? '');
    setMembers(group ? group.contacts.map(participantFromAccount) : (initialMembers ?? []));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- seeded once per opening
  }, [open, group]);

  const canSave = name.trim().length > 0 && members.length > 0 && !busy;

  const run = async (work: () => Promise<void>, failure: string) => {
    setBusy(true);
    try {
      await work();
      onOpenChange(false);
    } catch (err) {
      notify.error({ title: failure, message: err instanceof Error ? err.message : undefined });
    } finally {
      setBusy(false);
    }
  };

  const handleSave = () => {
    if (!canSave) return;
    const trimmed = name.trim();
    const contacts = members.map(accountOf).filter((a) => a !== null);
    void run(async () => {
      if (group) {
        group.name = trimmed;
        group.contacts = contacts;
        await group.save();
      } else {
        await new ContactsGroup({ name: trimmed, contacts }).save();
        notify.success({ title: t`Contacts group "${trimmed}" created` });
      }
    }, group ? t`Failed to save contacts group` : t`Failed to create contacts group`);
  };

  const handleDelete = () => {
    if (group) void run(() => group.delete(), t`Failed to delete contacts group`);
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (!busy) onOpenChange(o);
      }}
    >
      <DialogContent className="sm:max-w-md" data-testid={group ? 'contacts-group-card' : 'create-contacts-group-dialog'}>
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <UsersRound className="h-5 w-5 text-primary" />
            {group ? group.displayName : <Trans>New contacts group</Trans>}
          </DialogTitle>
          <DialogDescription>
            <Trans>Pick a group in any conversation to add all its members at once.</Trans>
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-4">
          <div className="grid gap-1.5">
            <Label htmlFor="contacts-group-name">
              <Trans>Group name</Trans>
            </Label>
            <Input
              id="contacts-group-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={t`e.g. My class`}
              disabled={busy}
              autoFocus
              data-testid="contacts-group-name-input"
            />
          </div>

          <div className="grid gap-1.5">
            <Label>
              <Trans>Members</Trans>
            </Label>
            <div className="flex items-end gap-2">
              <div className="flex-1">
                <ContactPicker
                  value={members}
                  onChange={setMembers}
                  channelContacts="pick"
                  excludeUserId={cloudUser?.id ?? ctx.user?.id}
                  enabled={open}
                  disabled={busy}
                  includeGroups={false}
                  testId="contacts-group-member-input"
                />
              </div>
              <AddressBookButton
                value={members}
                onChange={setMembers}
                excludeUserId={cloudUser?.id ?? ctx.user?.id}
                enabled={open}
                disabled={busy}
              />
            </div>
          </div>
        </div>

        <DialogFooter>
          {group && (
            <Button
              type="button"
              variant="ghost"
              className="me-auto text-muted-foreground"
              onClick={handleDelete}
              disabled={busy}
              data-testid="contacts-group-delete"
            >
              <Trash2 className="me-1.5 h-4 w-4" />
              <Trans>Delete group</Trans>
            </Button>
          )}
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>
            <Trans>Cancel</Trans>
          </Button>
          <Button
            type="button"
            onClick={handleSave}
            disabled={!canSave}
            data-testid="contacts-group-create"
          >
            {busy ? <Loader2 className="me-2 h-4 w-4 animate-spin" /> : null}
            {group ? <Trans>Save</Trans> : <Trans>Create</Trans>}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
