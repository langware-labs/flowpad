/**
 * Connects one chat channel to an agent that exists: how it connects, then the code that links it. Flowpad's own bot
 * is a data source of the agent (`DataSource.step`), so the channel is the agent's from here on and moves with it
 * when it is published. Every other way is the data source dialog's own form.
 */
import { DataSource, type Agent, type DataDriver } from '@sdk';
import { ExitCode } from '@sdk/models/ReturnedValue';
import { Trans, useLingui } from '@lingui/react/macro';
import { ExternalLink, Loader2 } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';

import { DataSourceDialog } from '@src/components/data-sources/DataSourceDialog';
import { GroupChoice } from '@src/components/data-sources/GroupChoice';
import { type SourceChoice, wayKey, waysOf } from '@src/components/data-sources/use-source-specs';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@src/components/ui/dialog';
import { errorMessage } from '@src/lib/error-message';
import { lucideByName } from '@src/lib/lucide-by-name';
import { LinkCode } from '@src/pages/hub-home/first-agent/connect-options';

const POLL_MS = 3000;

const isLinked = async (source: DataSource) => (await source.step('connected')).exit_code === ExitCode.OK;

/** The person left before the bot was seen linked. Asked once more: a link made since the last look is kept. */
async function removeUnlinked(source: DataSource) {
  if (!(await isLinked(source))) await source.delete();
}

/** What the bot's connect step shows a person (`SetupShown`). */
interface Shown {
  link?: string;
  code?: string;
}

export function AgentConnectDialog({
  agent,
  choice,
  bot,
  own,
  onClose,
}: {
  agent: Agent;
  /** The channel, as the list of channels draws it. */
  choice: SourceChoice;
  /** The driver of Flowpad's own bot on this channel. */
  bot: DataDriver;
  /** The channel's other ways: the person's own account or bot. */
  own: DataDriver[];
  onClose: () => void;
}) {
  const { t } = useLingui();
  const title = choice.label;
  const Glyph = lucideByName(choice.iconName);
  const ways = [bot, ...own].flatMap(waysOf);
  const [way, setWay] = useState(ways[0]);
  const [ownOpen, setOwnOpen] = useState(false);
  const [shown, setShown] = useState<Shown | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Made on Connect; removed again when the person leaves before it is linked.
  const source = useRef<DataSource | null>(null);
  const linked = useRef(false);
  const left = useRef(false);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    left.current = false;
    return () => {
      left.current = true;
      if (source.current && !linked.current) void removeUnlinked(source.current).catch(() => undefined);
    };
  }, []);

  const connect = async () => {
    // Opened in the click, sent on after the call: a window opened after an await is eaten by popup blockers.
    const tab = window.open('', '_blank');
    tab?.document.write(`<p style="font:16px system-ui;margin:2rem">${t`Opening ${title}…`}</p>`);
    setBusy(true);
    setError(null);
    try {
      if (!source.current) {
        const made = new DataSource({
          name: bot.default_name || title,
          provider: bot.name ?? undefined,
          status: 'new',
          owner: agent.typeId.toString(),
        });
        await made.save();
        if (left.current) {
          tab?.close();
          return await made.delete();
        }
        source.current = made;
      }
      const answer = await source.current.step('connect');
      const next = (answer.value as { shown?: Shown } | null)?.shown;
      if (answer.exit_code !== ExitCode.OK || !next) throw new Error(answer.detail || t`The hub did not give a code.`);
      if (tab && next.link) tab.location.href = next.link;
      else tab?.close();
      setShown(next);
    } catch (e) {
      tab?.close();
      setError(errorMessage(e, t`The hub did not give a code.`));
    } finally {
      setBusy(false);
    }
  };

  const check = useCallback(async () => {
    if (!source.current || !(await isLinked(source.current)) || linked.current) return;
    linked.current = true;
    onCloseRef.current();
  }, []);
  useEffect(() => {
    if (!shown) return;
    const timer = window.setInterval(() => void check().catch(() => undefined), POLL_MS);
    return () => window.clearInterval(timer);
  }, [shown, check]);

  if (ownOpen)
    return (
      <DataSourceDialog
        open
        onOpenChange={(open) => !open && onClose()}
        owner={agent.typeId}
        initial={{ ...choice, spec: way.driver, offer: way.offer, picked: true }}
        variant="channel"
      />
    );

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-[720px]" data-testid="agent-connect-dialog">
        <nav className="flex flex-wrap items-center gap-1.5 text-xs" data-testid="agent-connect-crumbs">
          <span className="inline-flex items-center gap-1 text-muted-foreground">
            ✓ <Trans>Channel</Trans>:
            <Glyph className="h-3 w-3 shrink-0" />
            <span className="text-foreground">{title}</span>
          </span>
          <span className="text-muted-foreground">›</span>
          <span className="font-semibold text-foreground">
            2. <Trans>Connect bot</Trans>
          </span>
        </nav>
        <DialogTitle className="text-base font-semibold">
          {shown ? <Trans>Connect {title}</Trans> : <Trans>How should it connect to {title}?</Trans>}
        </DialogTitle>
        <DialogDescription className="sr-only">
          <Trans>People who write to it on {title} reach this agent.</Trans>
        </DialogDescription>
        {shown ? (
          <div className="flex flex-col gap-2 text-sm">
            <div>
              <Button
                disabled={!shown.link}
                onClick={() => shown.link && window.open(shown.link, '_blank', 'noopener')}
                data-testid="agent-connect-link"
              >
                <Trans>Connect Flow to {title}</Trans>
                <ExternalLink className="ms-2 h-3 w-3" />
              </Button>
            </div>
            <LinkCode code={shown.code ?? ''} />
          </div>
        ) : (
          <div className="flex flex-col gap-3">
            <GroupChoice ways={ways} selected={wayKey(way)} onPick={setWay} />
            <div className="flex items-center gap-2">
              <Button variant="secondary" onClick={onClose} data-testid="agent-connect-back">
                ← <Trans>Back</Trans>
              </Button>
              <Button
                disabled={busy}
                onClick={() => (way.driver === bot ? void connect() : setOwnOpen(true))}
                data-testid="agent-connect-go"
              >
                {busy && <Loader2 className="me-2 h-4 w-4 animate-spin" />}
                {way.driver === bot ? <Trans>Connect Flow to {title}</Trans> : <Trans>Next</Trans>}
              </Button>
            </div>
          </div>
        )}
        {error && (
          <p className="text-xs text-destructive" role="alert" data-testid="agent-connect-error">
            {error}
          </p>
        )}
      </DialogContent>
    </Dialog>
  );
}
