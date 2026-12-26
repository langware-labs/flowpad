/**
 * One asset of a conversation: whether it is here, and the one thing to do about it. It is part of the conversation,
 * in one fixed place right after the message that brought the asset; while it needs this person a copy is pinned on
 * top (`AssetExchangePinned`). The words are for ANY asset: nothing here knows what one is for.
 */
import { createElement, useEffect, useMemo, useState, type ReactNode } from 'react';
import { i18n } from '@lingui/core';
import { msg } from '@lingui/core/macro';
import type { MessageDescriptor } from '@lingui/core';
import { Trans, useLingui } from '@lingui/react/macro';
import { Check, LoaderCircle } from 'lucide-react';
import {
  AssetExchange,
  Conversation,
  dataContext,
  TypeId,
  WebApp,
  type AnyEntity,
  type AssetExchangeLine as Line,
  type ExchangePerson,
  type GitignoredReference,
} from '@sdk';
import { usePeople } from '@src/components/contacts/person';
import { avatarColorForParticipant } from '@src/components/conversation/avatar-color';
import { participantInitials } from '@src/components/conversation/participant-display';
import { useThingIcon } from '@src/components/graph-view/ui/ShownEntityIcon';
import { GitignoredNotice } from '@src/components/share-to-conversation/GitignoredNotice';
import { Avatar, AvatarFallback } from '@src/components/ui/avatar';
import { Button } from '@src/components/ui/button';
import { WebAppIcon } from '@src/components/webapp-display/WebAppIcon';
import { useEntity } from '@src/hooks/entity-hooks';
import { capital } from '@src/lib/capital';
import { errorMessage } from '@src/lib/error-message';
import { listOf } from '@src/lib/list-of';
import { cn } from '@src/lib/utils';
import { buildDockPointer } from '@src/navigation/entity-pointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { humanizeType } from '@src/utils/humanize';
import { isPinned, useAssetExchange, useReadLinesAgain } from './use-asset-exchange';

/** What a person calls one of each, inside a sentence. A type without a word here is called by its own name. */
const WORDS: Record<string, MessageDescriptor> = {
  micro_app: msg`app`,
  skill: msg`skill`,
  agent: msg`agent`,
  subagent: msg`sub-agent`,
  mcp: msg`MCP server`,
  data_driver: msg`channel`,
  data_source: msg`data source`,
  markdown: msg`document`,
  icon_pack: msg`icons`,
};
const wordFor = (type: string) => (WORDS[type] ? i18n._(WORDS[type]) : humanizeType(type).toLowerCase());
/** The words above that name several things: "these icons". */
const SEVERAL = new Set(['icon_pack']);

/** Faces drawn before the sentence that names everyone. */
const MAX_FACES = 3;
/** Files git keeps out, in the answer to a share that would send them. */
const privateFilesOf = (error: unknown): GitignoredReference[] | null => {
  const data = (error as { response?: { data?: { data?: { code?: string; gitignored?: GitignoredReference[] } } } })?.response?.data?.data;
  return data?.code === 'share_has_gitignored' ? (data.gitignored ?? null) : null;
};

const SMALL = 'h-7 shrink-0 gap-1.5 px-2.5 text-xs [&_svg]:size-3.5';

function Say({ children, loud = false }: { children: string; loud?: boolean }) {
  return (
    <span className={cn('min-w-0 truncate pe-1 text-xs', loud ? 'text-foreground' : 'text-muted-foreground')} title={children}>
      {children}
    </span>
  );
}

/** What is going on, where the button would be. */
function Waiting({ children, spins = false }: { children: ReactNode; spins?: boolean }) {
  return (
    <Button variant="outline" disabled className={cn(SMALL, 'text-muted-foreground shadow-none disabled:opacity-100')}>
      {spins ? <LoaderCircle className="animate-spin" /> : <Check />}
      {children}
    </Button>
  );
}

/** Who asked, in full weight, right beside the button that answers them. */
function Asked({ people, type }: { people: ExchangePerson[]; type: string }) {
  const { t } = useLingui();
  const word = wordFor(type);
  const known = usePeople();
  const named = [...people]
    .sort((a, b) => Number(a.me) - Number(b.me))
    .map((p) => ({ ...p, user_id: p.id, name: known({ user_id: p.id, name: p.name }).name || p.name }));
  const who = listOf(named.map((p) => (p.me ? t`you` : p.name)));
  const sentence = SEVERAL.has(type) ? t`${who} requested these ${word}` : t`${who} requested this ${word}`;
  return (
    <span className="flex min-w-0 items-center gap-2 pe-1.5 text-sm text-foreground" data-testid="asset-exchange-asked">
      <span className="flex shrink-0 -space-x-1.5">
        {named.slice(0, MAX_FACES).map((p) => (
          <Avatar key={p.id || p.name} className="h-6 w-6 ring-2 ring-background">
            <AvatarFallback className={cn('text-[10px] font-semibold text-white', avatarColorForParticipant(p, p.me))}>
              {participantInitials(p)}
            </AvatarFallback>
          </Avatar>
        ))}
      </span>
      <span className="truncate font-semibold" title={sentence}>
        {sentence}
      </span>
    </span>
  );
}

/** Its own icon once it is here, its type's until then. */
function AssetIcon({ type, entity }: { type: string; entity: AnyEntity | null | undefined }) {
  const thingIcon = useThingIcon();
  return entity instanceof WebApp ? <WebAppIcon app={entity} /> : createElement(thingIcon(type, { id: entity?.id }), { className: 'size-4 shrink-0', 'aria-hidden': true });
}

interface AssetExchangeLineProps {
  conversationId: string;
  line: Line;
  pinned?: boolean;
  /** How Open opens it here, when not on its own screen; null: it has nothing to open here. */
  open?: (() => void) | null;
}

export function AssetExchangeLine({ conversationId, line, pinned = false, open }: AssetExchangeLineProps) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const readAgain = useReadLinesAgain(conversationId);
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState('');
  const [privateFiles, setPrivateFiles] = useState<GitignoredReference[] | null>(null);

  const { type } = new TypeId(line.asset.typeid);
  const local = useMemo(() => (line.local ? new TypeId(line.local) : null), [line.local]);
  const { data: entity, notFound } = useEntity<AnyEntity>(local, { watch: true });
  // It was deleted some other way than from here: the line says so at once, not at the next message.
  useEffect(() => {
    if (notFound) void readAgain();
  }, [notFound, readAgain]);

  const act = async (verb: (assets: AssetExchange) => Promise<unknown>) => {
    setBusy(true);
    setRefusal('');
    try {
      await verb(new AssetExchange(conversationId));
      setPrivateFiles(null);
    } catch (error) {
      const files = privateFilesOf(error);
      setPrivateFiles(files);
      if (!files) setRefusal(errorMessage(error, t`It did not work`));
    } finally {
      await readAgain();
      setBusy(false);
    }
  };
  const button = (label: ReactNode, verb: (assets: AssetExchange) => Promise<unknown>, quiet = false) => (
    <Button variant={quiet ? 'outline' : 'default'} className={SMALL} disabled={busy} onClick={() => void act(verb)}>
      {label}
    </Button>
  );

  const id = line.asset.typeid;
  const word = wordFor(type);
  const others = line.requesters.filter((who) => !who.me);
  const giver = line.source_name;
  const from = giver ? (line.source === 'hub' ? t`Published by ${giver}` : t`Shared by ${giver}`) : '';

  const right = (): ReactNode => {
    if (!dataContext.caps.localFiles) return <Say>{t`Install it from the Flowpad desktop app`}</Say>;
    switch (line.state) {
      case 'checking':
        return (
          <Waiting spins>
            <Trans>Checking availability</Trans>
          </Waiting>
        );
      case 'installing':
        return (
          <>
            {from && <Say>{from}</Say>}
            <Waiting spins>
              <Trans>Installing</Trans>
            </Waiting>
          </>
        );
      case 'install':
        return (
          <>
            {from && <Say>{from}</Say>}
            {button(<Trans>Install</Trans>, (assets) => assets.install(id))}
          </>
        );
      case 'failed': {
        const { reason } = line;
        return (
          <>
            <Say loud>{t`Installation failed: ${reason}`}</Say>
            {button(<Trans>Retry</Trans>, (assets) => assets.install(id))}
          </>
        );
      }
      case 'not_found':
        return (
          <>
            {others.length ? <Asked people={others} type={type} /> : <Say>{t`Not found`}</Say>}
            {button(<Trans>Request</Trans>, (assets) => assets.request(id))}
          </>
        );
      case 'requested': {
        const everyone = listOf(line.sent_to);
        return (
          <>
            {others.length ? <Asked people={line.requesters} type={type} /> : everyone && <Say>{t`Sent to ${everyone}`}</Say>}
            <Waiting>
              <Trans>Requested</Trans>
            </Waiting>
          </>
        );
      }
      case 'available': {
        if (others.length)
          return (
            <>
              <Asked people={others} type={type} />
              {button(<Trans>Share</Trans>, (assets) => assets.share(id))}
            </>
          );
        const receivers = listOf(line.shared_with);
        const screen = local && buildDockPointer(local, { type: Conversation.type, id: conversationId });
        const onOpen = open === undefined && screen ? () => navigation.openDock(screen) : open;
        return (
          <>
            {receivers ? <Say>{t`Shared with ${receivers}`}</Say> : line.removable && from && <Say>{from}</Say>}
            <span className="inline-flex shrink-0 items-center gap-1 pe-1 text-xs font-medium text-emerald-500">
              <Check className="size-3.5" />
              <Trans>Available</Trans>
            </span>
            {onOpen && (
              <Button variant="outline" className={SMALL} onClick={onOpen}>
                <Trans>Open</Trans>
              </Button>
            )}
            {line.removable && button(<Trans>Remove</Trans>, (assets) => assets.remove(id), true)}
          </>
        );
      }
    }
  };

  const failed = line.state === 'failed' || !!refusal;
  const asksForIt = line.state === 'available' && others.length > 0;
  return (
    <div
      className={cn(
        'flex shrink-0 flex-col gap-2 px-4 py-2 text-sm text-foreground',
        pinned ? 'border-b' : 'rounded-md border',
        failed
          ? 'border-l-2 border-l-red-500 bg-red-500/10'
          : asksForIt
            ? 'border-primary/50 bg-primary/20'
            : pinned
              ? 'border-border bg-background'
              : 'border-border bg-muted/20',
      )}
      data-testid={pinned ? 'asset-exchange-line' : 'asset-exchange-in-chat'}
      data-state={line.state}
      data-asset={id}
    >
      {/* Where both halves do not fit, the right one takes a row of its own. */}
      <div className="flex min-h-7 flex-wrap items-center gap-x-2 gap-y-1.5">
        <span className="flex min-w-0 items-center gap-2" title={line.asset.name}>
          <span className="shrink-0 text-muted-foreground">
            <AssetIcon type={type} entity={entity} />
          </span>
          <span className="truncate">
            {line.needed ? t`Required ${word}` : capital(word)}: <strong className="font-semibold">{line.asset.title || line.asset.name}</strong>
          </span>
        </span>
        <span className="ms-auto flex min-w-0 items-center justify-end gap-1.5">
          {refusal && line.state !== 'failed' && <Say loud>{refusal}</Say>}
          {right()}
        </span>
      </div>
      {privateFiles && (
        <GitignoredNotice
          items={privateFiles}
          busy={busy}
          confirmLabel={<Trans>Share anyway</Trans>}
          onConfirm={() => void act((assets) => assets.share(id, { includeGitignored: true }))}
          onCancel={() => setPrivateFiles(null)}
        />
      )}
    </div>
  );
}

/** The lines that need this person, on top of the conversation: a few of them, the rest by scrolling, or they leave no
 * room for the conversation itself. */
export function AssetExchangePinned({ conversationId }: { conversationId: string }) {
  const { lines } = useAssetExchange(conversationId);
  const pinned = lines.filter(isPinned);
  if (!pinned.length) return null;
  return (
    <div className="max-h-52 shrink-0 overflow-y-auto">
      {pinned.map((line) => (
        <AssetExchangeLine key={line.asset.typeid} conversationId={conversationId} line={line} pinned />
      ))}
    </div>
  );
}
