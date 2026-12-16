/** Share an agent by email — modelled on `ShareEndpointDialog`; the logic is in `share-agent.ts`. */
import { TypeId, type Agent, type ConversationParticipant } from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2, X } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';

import { AddressBookButton } from '@src/components/contact-picker/AddressBookButton';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';
import { Button } from '@src/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@src/components/ui/dialog';
import { useMembers } from '@src/hooks/use-members';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import { pickInvitableEmails } from '@src/pages/hub-home/share-sandbox';

import { shareAgentByEmail } from './share-agent';

export interface ShareAgentDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  agent: Agent;
}

export function ShareAgentDialog({ open, onOpenChange, agent }: ShareAgentDialogProps) {
  const { t } = useLingui();
  const { currentUser } = useAuth();
  const [selected, setSelected] = useState<ConversationParticipant[]>([]);
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);

  useEffect(() => {
    if (!open) return;
    setSelected([]);
    setProblems([]);
  }, [open, agent.id]);

  // Who it is shared with: the agent's hub roster (owner only — the hub refuses it to anyone else).
  const { members, removeMember, refresh } = useMembers(useMemo(() => (open ? new TypeId('agent', agent.id) : null), [open, agent.id]));
  const sharedWith = members.filter((m) => m.user_id && m.user_id !== currentUser?.id && !m.roles?.includes('owner'));
  const handleRemove = useCallback(
    async (userId: string) => {
      try {
        await removeMember(userId);
      } catch (err) {
        notify.error({ title: t`Could not remove`, message: errorMessage(err, t`Could not remove`) });
      }
    },
    [removeMember, t],
  );

  const agentName = agent.getDisplayName() || agent.name || 'agent';

  const handleSubmit = useCallback(async () => {
    const emails = pickInvitableEmails(selected, [], currentUser?.email);
    if (emails.length === 0) {
      setProblems([t`Add someone to share with.`]);
      return;
    }
    setBusy(true);
    setProblems([]);
    // Always resolves — failures are reported per address.
    const { granted, failed } = await shareAgentByEmail(agent, emails);
    setProblems(failed.map((f) => `${f.email} — ${f.reason}`));
    if (granted.length > 0) {
      void refresh();
      notify.success({ title: t`Shared with ${granted.join(', ')}`, message: t`They'll get an email with the agent.` });
    }
    // Stay open on any failure so the sender can correct or retry just those addresses.
    if (failed.length === 0) onOpenChange(false);
    setBusy(false);
  }, [agent, selected, currentUser?.email, onOpenChange, refresh, t]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg" data-testid="share-agent-dialog">
        <DialogHeader>
          <DialogTitle>
            <Trans>Share {agentName}</Trans>
          </DialogTitle>
          <DialogDescription>
            <Trans>They'll get an email with a link to this agent.</Trans>
          </DialogDescription>
        </DialogHeader>

        <div className="flex items-center gap-2">
          <ContactPicker
            value={selected}
            onChange={setSelected}
            excludeUserId={currentUser?.id ?? undefined}
            disabled={busy}
            includeGroups={false}
            placeholder={t`Share by name or email…`}
            testId="share-agent-input"
          />
          <AddressBookButton value={selected} onChange={setSelected} excludeUserId={currentUser?.id ?? undefined} />
        </div>

        <div className="rounded-md border border-border bg-muted/40 px-2.5 py-1.5 text-xs text-muted-foreground">
          <Trans>
            People you share with can view this agent and its files, and run it in their own box when it is public. They
            can't edit, deploy or share it on.
          </Trans>
        </div>

        {sharedWith.length > 0 && (
          <ul className="flex flex-col gap-1 text-sm" data-testid="share-agent-members">
            {sharedWith.map((m) => (
              <li key={m.user_id} className="flex items-center justify-between gap-2">
                <span className="truncate">{m.name || m.email}</span>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => void handleRemove(m.user_id!)}
                  aria-label={t`Remove ${m.email ?? m.name ?? ''}`}
                  data-testid={`share-agent-remove-${m.user_id}`}
                >
                  <X className="h-3.5 w-3.5" />
                </Button>
              </li>
            ))}
          </ul>
        )}

        {problems.length > 0 && (
          <ul className="flex flex-col gap-0.5 text-xs text-destructive" role="alert">
            {problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        )}

        <DialogFooter className="mt-4">
          <Button variant="ghost" onClick={() => onOpenChange(false)} disabled={busy}>
            <Trans>Cancel</Trans>
          </Button>
          <Button onClick={() => void handleSubmit()} disabled={busy} data-testid="share-agent-submit">
            {busy && <Loader2 className="me-1.5 h-3.5 w-3.5 animate-spin" />}
            <Trans>Share</Trans>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
