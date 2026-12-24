import { useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { isStaffTicket, type Conversation } from '@sdk';
import { isClosedConversation } from '@sdk/entities/conversation';
import { useAuth, useCloudStatus } from '@sdk/react/hooks';
import { Switch } from '@src/components/ui/switch';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { conversationSenderId } from './conversation-category';

/**
 * Whether the desk's assistant answers on this ticket, for the desk's staff, at the end of the participants line. The
 * hub moves it (a pickup disables it, giving the ticket back enables it); this changes it at any other time.
 */
export function TicketAssistantSwitch({ conversation }: { conversation: Conversation }) {
  const { t } = useLingui();
  const { cloudUser } = useAuth();
  const viewerId = conversationSenderId(cloudUser?.id, useCloudStatus().login.user);
  const [saving, setSaving] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const enabled = conversation.assistant_enabled;
  if (enabled == null || !isStaffTicket(conversation, viewerId) || isClosedConversation(conversation.status)) return null;

  const requester = conversation.initiated_by;
  const asker =
    conversation.participants?.find((p) => p.address === requester)?.name ||
    conversation.members?.find((m) => m.user_id === requester)?.name ||
    t`the customer`;
  const hint = !enabled
    ? t`The assistant does not write to ${asker}. Enable it to let it answer again.`
    : conversation.picked_up_by?.length
      ? t`The assistant answers ${asker} until you disable it.`
      : t`The assistant answers ${asker}. Picking the ticket up disables it.`;
  const change = async (next: boolean) => {
    setSaving(true);
    setFailure(null);
    try {
      await conversation.setAssistant(next);
    } catch (e) {
      setFailure(errorMessage(e, t`Could not change the assistant`));
    } finally {
      setSaving(false);
    }
  };
  return (
    <span
      className="inline-flex shrink-0 items-center gap-1.5 border-s border-border ps-4"
      title={hint}
      data-testid="assistant-toggle"
    >
      <span className={cn('font-medium', enabled ? 'text-emerald-600 dark:text-emerald-500' : 'text-muted-foreground')}>
        {enabled ? t`Assistant enabled` : t`Assistant disabled`}
      </span>
      <Switch
        checked={enabled}
        disabled={saving}
        onCheckedChange={(next) => void change(next)}
        aria-label={t`Assistant`}
        data-testid="assistant-switch"
      />
      {failure && (
        <span className="rounded border border-destructive/50 bg-destructive/10 px-1.5 py-0.5" role="alert">
          {failure}
        </span>
      )}
    </span>
  );
}
