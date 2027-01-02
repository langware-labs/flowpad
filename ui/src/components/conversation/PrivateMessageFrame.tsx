import { useEffect, useState, type ReactNode } from 'react';
import { AutomationPrefix } from '@src/components/automations/AutomationPrefix';
import { ContactName } from '@src/components/contacts/ContactName';
import { useLingui } from '@lingui/react/macro';
import { EyeOff } from 'lucide-react';
import { CARD_FILE, FlowMessage, PrefKey, TypeId } from '@sdk';
import { sendToChannel } from '@sdk/entities/notifications';
import { RelatedList } from '@src/components/related-items/RelatedItems';
import { relatedGroupOf, useRelatedFilter, type RelatedGroup } from '@src/components/related-items/related-filter';
import { useRelatedItems } from '@src/components/related-items/use-related-items';
import { Button } from '@src/components/ui/button';
import { updateMessage } from '@src/components/stream-inbox-view/stream-inbox-api';
import { useCloudLoginGate } from '@src/hooks/use-cloud-login-gate';
import { usePreference } from '@src/hooks/use-preference';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import { draftFiles } from './flow-message-drafts';

/** Where the draft already is: there when asked for. */
const STARTS_HIDDEN: readonly RelatedGroup[] = ['conversations', 'project'];

/**
 * A private message in the feed: whatever the message draws (`children`), in a NOTE: box seen by this
 * person only, with Share (send it to everyone, as the last message) and Dismiss. Seeing it reads it.
 * What it came from (its session, its automation, the message it answers) is a panel beside it, under it when
 * there is no room; one linked to nothing has no panel.
 * `channel`: the conversation answers on a channel (email, Slack), so sharing sends its text and files there.
 */
export function PrivateMessageFrame({
  fm,
  channel,
  onDone,
  children,
}: {
  fm: FlowMessage;
  channel?: boolean;
  onDone?: () => void;
  children: ReactNode;
}) {
  const { t } = useLingui();
  const ensureCloudLogin = useCloudLoginGate();
  const [busy, setBusy] = useState(false);
  const automation = fm.writtenByAutomation;
  const filter = useRelatedFilter('draft', STARTS_HIDDEN);
  const related = useRelatedItems(new TypeId(FlowMessage.type, fm.id ?? ''));
  const [closed, setClosed] = usePreference<boolean>(PrefKey.RELATED_DRAFT_CLOSED);
  const linked =
    related.failed ||
    !!related.rows?.some((row) => {
      const group = relatedGroupOf(row.type);
      return !STARTS_HIDDEN.includes(group) || !filter.hidden.has(group);
    });

  useEffect(() => {
    if (fm.id && !fm.is_read) void updateMessage(fm.id, { is_read: true }).catch(() => undefined);
  }, [fm.id, fm.is_read]);

  const run = async (work: () => Promise<void>, failed: string) => {
    setBusy(true);
    try {
      await work();
      onDone?.();
    } catch (err: unknown) {
      notify.error({ title: failed, message: errorMessage(err, ''), forceToast: true });
    } finally {
      setBusy(false);
    }
  };
  const share = () =>
    run(async () => {
      if (channel) {
        // The file a message is drawn by is for the app, not something to mail.
        const files = (await draftFiles(fm)).filter((f) => f.name !== CARD_FILE);
        await sendToChannel(fm.conversation_id ?? '', fm.text ?? '', undefined, { files: files.length ? files : undefined });
        await fm.delete();
        return;
      }
      const gate = await ensureCloudLogin();
      if (!gate.ok) throw new Error(gate.error);
      await fm.sendDraft();
    }, t`Could not share the message`);

  return (
    <div
      className="my-1 rounded-md border border-amber-600/50 bg-amber-500/15 p-2 dark:border-amber-500/40 dark:bg-amber-500/10"
      data-testid="private-message"
    >
      <div className="mb-1 flex items-center gap-2 text-xs text-muted-foreground">
        <span className="shrink-0 text-sm font-bold text-amber-800 dark:text-amber-300">{t`NOTE:`}</span>
        <EyeOff className="h-3.5 w-3.5 shrink-0" />
        <span className="min-w-0 flex-1 truncate">
          {t`Only you can see this`}
          {automation ? (
            <>
              {' · '}
              <AutomationPrefix mark={automation} />
              <bdi>{automation.name}</bdi>
            </>
          ) : (
            fm.sender_name && (
              <>
                {' · '}
                <ContactName contact={{ name: fm.sender_name, user_id: fm.sender_id }}>{fm.sender_name}</ContactName>
              </>
            )
          )}
        </span>
        {linked && closed && (
          <Button
            size="sm"
            variant="ghost"
            className="h-6 px-2 text-xs"
            onClick={() => setClosed(false)}
            data-testid="private-message-related"
          >
            {t`Related`}
          </Button>
        )}
        <Button
          size="sm"
          variant="ghost"
          className="h-6 px-2 text-xs"
          disabled={busy}
          onClick={() => void run(() => fm.delete(), t`Could not dismiss the message`)}
          data-testid="private-message-dismiss"
        >
          {t`Dismiss`}
        </Button>
        <Button size="sm" className="h-6 px-2 text-xs" disabled={busy} onClick={() => void share()} data-testid="private-message-share">
          {t`Share with everyone`}
        </Button>
      </div>
      {/* The message takes the width there is; with less than both need, the panel goes under it. */}
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-0 grow-[999] basis-80">{children}</div>
        {linked && !closed && (
          <aside className="min-w-0 grow basis-60 rounded-md border border-amber-600/30 bg-background/60 dark:border-amber-500/30">
            <RelatedList related={related} filter={filter} compact={{ onClose: () => setClosed(true) }} />
          </aside>
        )}
      </div>
    </div>
  );
}
