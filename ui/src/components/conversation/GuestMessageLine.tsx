import { useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Download, FileText, Loader2, ShieldAlert, ShieldCheck, ShieldQuestion, ShieldX } from 'lucide-react';
import {
  GuestFileStatus,
  GuestMessageStatus,
  getGuestMessageFile,
  getHeldGuestMessage,
  rejectGuestMessage,
  releaseGuestMessage,
  type GuestFileMeta,
  type GuestMessageMeta,
  type HeldGuestMessage,
} from '@sdk';
import { Button } from '@src/components/ui/button';
import { CopyButton } from '@src/components/ui/copy-button';
import { AgentCard } from './AgentCard';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import { formatBytes } from '@src/utils/format-bytes';

/** What a person is doing to a guest message while its button spins. */
enum GuestMessageAction {
  SHOW = 'show',
  RELEASE = 'release',
  REJECT = 'reject',
}

/** One file of a guest message: its name and size, how screening went for it, and a download for whoever may open it. */
function GuestFileChip({
  file,
  index,
  status,
  reasons,
  conversationId,
  guestMessageId,
}: {
  file: GuestFileMeta;
  index: number;
  status?: GuestFileStatus;
  reasons?: string[];
  conversationId: string;
  guestMessageId: string;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  const isImage = file.media_type.startsWith('image/');
  const note =
    status === GuestFileStatus.HELD
      ? isImage
        ? t`held — a person must release it`
        : (reasons?.[0] ?? t`held — a person must release it`)
      : status === GuestFileStatus.FLAGGED
        ? t`flagged by screening`
        : null;

  const download = async () => {
    setBusy(true);
    try {
      const got = await getGuestMessageFile(conversationId, guestMessageId, index);
      const url = URL.createObjectURL(got.blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = got.name || file.name;
      link.click();
      // Revoked on the next turn: revoking at once can cancel the download in Safari and Firefox.
      setTimeout(() => URL.revokeObjectURL(url), 0);
    } catch (e: unknown) {
      notify.error({ title: t`Could not download the file`, message: errorMessage(e, ''), forceToast: true });
    } finally {
      setBusy(false);
    }
  };

  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-md border bg-muted/20 px-2 py-1"
      data-testid="guest-message-file"
      data-status={status ?? ''}
    >
      <FileText className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
      <span className="max-w-[16rem] truncate" title={file.name}>
        {file.name}
      </span>
      <span className="text-muted-foreground">{formatBytes(file.size)}</span>
      {note && (
        <span className="text-red-600" data-testid="guest-message-file-note">
          {note}
        </span>
      )}
      <Button
        size="sm"
        variant="ghost"
        className="h-6 px-1"
        disabled={busy}
        onClick={() => void download()}
        aria-label={t`Download ${file.name}`}
        data-testid="guest-message-file-download"
      >
        {busy ? <Loader2 className="h-3 w-3 animate-spin" /> : <Download className="h-3 w-3" />}
      </Button>
    </span>
  );
}

/**
 * What the support agent wrote to a ticket's team side, as the team conversation shows it: a shield for how the
 * hub's screening went and, once it passed (or a person released it), the text. A held one hides its text behind
 * "Show text" -- fetched only then, for the person deciding -- with Release and Reject next to it.
 */
export function GuestMessageLine({
  guestMessage,
  conversationId,
  senderName,
  senderId,
  text,
  timestamp,
}: {
  guestMessage: GuestMessageMeta;
  conversationId: string;
  senderName: string;
  senderId?: string | null;
  text: string;
  timestamp?: string;
}) {
  const { t, i18n } = useLingui();
  const [held, setHeld] = useState<HeldGuestMessage | null>(null);
  const [busy, setBusy] = useState<GuestMessageAction | null>(null);
  const fail = (title: string, e: unknown) => notify.error({ title, message: errorMessage(e, ''), forceToast: true });

  const show = async () => {
    setBusy(GuestMessageAction.SHOW);
    try {
      setHeld(await getHeldGuestMessage(conversationId, guestMessage.id));
    } catch (e: unknown) {
      fail(t`Could not load the held message`, e);
    } finally {
      setBusy(null);
    }
  };
  const decide = async (verb: GuestMessageAction.RELEASE | GuestMessageAction.REJECT) => {
    setBusy(verb);
    try {
      await (verb === GuestMessageAction.RELEASE ? releaseGuestMessage : rejectGuestMessage)(
        conversationId,
        guestMessage.id,
      );
    } catch (e: unknown) {
      fail(verb === GuestMessageAction.RELEASE ? t`Could not release the message` : t`Could not reject the message`, e);
    } finally {
      setBusy(null);
    }
  };

  const status = guestMessage.status;
  // The reasons as the reader's language lists them ("a, b and c"); the sentence around them is one translated string.
  const reasons = guestMessage.reasons?.length
    ? new Intl.ListFormat(i18n.locale, { type: 'conjunction' }).format(guestMessage.reasons)
    : '';
  const lines = {
    [GuestMessageStatus.PENDING]: {
      icon: ShieldQuestion,
      tone: 'text-muted-foreground',
      label: t`Being screened`,
    },
    [GuestMessageStatus.PASSED]: {
      icon: ShieldCheck,
      tone: 'text-emerald-600',
      // A plain note that passed is just a note: nothing to say about its screening.
      label: guestMessage.draft ? t`A draft for the customer, not sent because a person handles this ticket` : null,
    },
    [GuestMessageStatus.HELD]: {
      icon: ShieldAlert,
      tone: 'text-red-600',
      label: reasons ? t`Held by screening — ${reasons}` : t`Held by screening`,
    },
    [GuestMessageStatus.REJECTED]: { icon: ShieldX, tone: 'text-red-600', label: t`Rejected` },
  };
  // A status this build does not know yet (a newer hub) reads as "being screened" rather than crashing the view.
  const line = lines[status] ?? lines[GuestMessageStatus.PENDING];
  const Icon = line.icon;

  return (
    <AgentCard
      senderName={senderName || t`Support agent`}
      senderId={senderId}
      timestamp={timestamp}
      kind={t`Note for you`}
      data-testid="guest-message-line"
      data-status={status}
    >
      {line.label && (
        <span className={`flex items-center gap-1.5 text-xs ${line.tone}`}>
          <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden />
          <span data-testid="guest-message-label">{line.label}</span>
        </span>
      )}
      {status === GuestMessageStatus.PASSED && text && (
        <p
          className="whitespace-pre-wrap rounded-md border bg-muted/20 px-2 py-1.5 text-sm"
          data-testid="guest-message-text"
        >
          {text}
        </p>
      )}
      {status === GuestMessageStatus.PASSED && guestMessage.draft && text && (
        <div>
          <CopyButton
            value={text}
            testId="guest-message-copy-draft"
            className="inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 text-xs hover:bg-muted/40"
            iconClassName="h-3.5 w-3.5"
            label={t`Copy the draft`}
          />
        </div>
      )}
      {status === GuestMessageStatus.PASSED && !!guestMessage.files?.length && (
        <div className="flex flex-wrap gap-1.5" data-testid="guest-message-files">
          {guestMessage.files.map((file, index) => (
            <GuestFileChip
              key={index}
              file={file}
              index={index}
              status={GuestFileStatus.PASSED}
              conversationId={conversationId}
              guestMessageId={guestMessage.id}
            />
          ))}
        </div>
      )}
      {status === GuestMessageStatus.HELD && (
        <div className="flex flex-col gap-1.5">
          {held ? (
            <p
              className="whitespace-pre-wrap rounded-md border border-red-500/40 bg-red-500/5 px-2 py-1.5 text-sm"
              data-testid="guest-message-held-text"
            >
              {held.text}
            </p>
          ) : (
            <div>
              <Button
                size="sm"
                variant="ghost"
                disabled={busy !== null}
                onClick={() => void show()}
                data-testid="guest-message-show"
              >
                {busy === GuestMessageAction.SHOW && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                {t`Show text`}
              </Button>
            </div>
          )}
          {!!held?.files?.length && (
            <div className="flex flex-wrap gap-1.5" data-testid="guest-message-held-files">
              {held.files.map((file) => (
                <GuestFileChip
                  key={file.index}
                  file={file}
                  index={file.index}
                  status={file.status}
                  reasons={file.reasons}
                  conversationId={conversationId}
                  guestMessageId={guestMessage.id}
                />
              ))}
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              disabled={busy !== null}
              onClick={() => void decide(GuestMessageAction.RELEASE)}
              data-testid="guest-message-release"
            >
              {busy === GuestMessageAction.RELEASE && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
              {t`Release`}
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={busy !== null}
              onClick={() => void decide(GuestMessageAction.REJECT)}
              data-testid="guest-message-reject"
            >
              {busy === GuestMessageAction.REJECT && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
              {t`Reject`}
            </Button>
          </div>
        </div>
      )}
    </AgentCard>
  );
}
