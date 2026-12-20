import { Agent, AgentChat, type AgentChatMessage, Deployment, AgentMode } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Loader2, Maximize2 } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';

import { AgentAvatar } from '@src/components/agents/AgentAvatar';
import { agentIntroText } from '@src/components/agents/AgentIntroMessage';
import { prepareAgentSession } from '@src/components/agents/use-agent-launcher';
import { CompactExecutionInput } from '@src/components/entity-execution-panel/CompactExecutionInput';
import { MarkdownView } from '@src/components/markdown-view';
import { badgeVariants } from '@src/components/ui/badge';
import { errorMessage } from '@src/lib/error-message';
import { Button } from '@src/components/ui/button';
import { useLocale } from '@src/contexts/locale-context';
import { cn } from '@src/lib/utils';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

interface DeployedAgentChatPanelProps {
  agent: Agent;
  /** Null: it does not run on this computer yet, and the first message starts it (`trying`). */
  deployment: Deployment | null;
  /** The agent's own page: trying it on this computer, with no "deployed" wording and no machine session. */
  trying?: TryingAgent;
}

export interface TryingAgent {
  /** Run the agent on this computer, and answer its deployment here. */
  start: () => Promise<Deployment>;
  /** Open the agent as a full chat of its own. */
  openFull: () => void;
  openingFull: boolean;
  /** Why it cannot be tried yet (nothing written in it), instead of a composer. */
  notYet: string | null;
  /** It has not answered here yet and runs nowhere else: trying it is the next thing to do, and the panel says so. */
  next: boolean;
  /** The agent answered a message. */
  onAnswered: () => void;
}

/** Where this viewer's conversation with one placement's chat is remembered (a per-viewer convenience). */
function conversationKey(deploymentId: string): string {
  return `flowpad.agent-chat.${deploymentId}`;
}

function remembered(deploymentId: string): string | null {
  try {
    return localStorage.getItem(conversationKey(deploymentId));
  } catch {
    return null;
  }
}

function remember(deploymentId: string, conversationId: string | null): void {
  try {
    if (conversationId) localStorage.setItem(conversationKey(deploymentId), conversationId);
    else localStorage.removeItem(conversationKey(deploymentId));
  } catch {
    // Storage is a convenience; a fresh conversation is the fallback.
  }
}

/** A private deployment answers each person on their own machine: the agent's Chat API, routed by who calls. */
function chatOf(agent: Agent, deployment: Deployment): Promise<AgentChat | null> {
  return deployment.agent_mode === AgentMode.Private
    ? Promise.resolve(AgentChat.forAgent(agent.id))
    : AgentChat.forDeployment(deployment);
}

const chatKey = (deploymentId: string | undefined) => ['agent-chat', deploymentId];

/** How long an answer may take to start before the panel says the agent is waking up. */
const WAKING_AFTER_MS = 1500;

interface ShownMessage extends AgentChatMessage {
  tools?: string[];
}

/**
 * Chat with an agent on one placement — through that placement's `chat` endpoint.
 *
 * The same endpoint a hub page, a published app or any OpenAI client uses: this
 * computer answers a local placement, a cloud box answers its own (this backend
 * forwards to the hub, the hub to the box). "Open a session" is the owner's other
 * door: a process on that machine, for looking under the hood.
 */
export function DeployedAgentChatPanel({ agent, deployment, trying }: DeployedAgentChatPanelProps) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const [conversationId, setConversationId] = useState<string | null>(() =>
    deployment ? remembered(deployment.id) : null,
  );
  const [messages, setMessages] = useState<ShownMessage[]>([]);
  const locale = useLocale();
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The answer has not started after a moment: the person's machine is waking (paused) or starting (first message).
  const [waking, setWaking] = useState(false);
  const abort = useRef<AbortController | null>(null);

  const queryClient = useQueryClient();
  const { data: chat, isLoading } = useQuery({
    queryKey: chatKey(deployment?.id),
    queryFn: () => chatOf(agent, deployment!),
    enabled: !!deployment,
  });

  // The conversation remembered when the panel opened is shown as it stands. Only
  // that one: an id learned from a turn names what is already on screen, and a
  // refetch racing the next turn would replace it.
  const resumed = useRef(conversationId);
  useEffect(() => {
    const past = resumed.current;
    if (!chat || !past) return;
    let live = true;
    chat
      .history(past)
      .then((messages) => live && setMessages((shown) => (shown.length ? shown : messages)))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [chat]);

  useEffect(() => () => abort.current?.abort(), []);

  const answered = messages.some((message) => message.role === 'assistant' && !!message.content);
  const onAnswered = trying?.onAnswered;
  useEffect(() => {
    if (answered) onAnswered?.();
  }, [answered, onAnswered]);

  const send = useCallback(
    async (text: string) => {
      if (sending) return;
      setError(null);
      setSending(true);
      setMessages((prev) => [...prev, { role: 'user', content: text }, { role: 'assistant', content: '', tools: [] }]);
      const controller = new AbortController();
      abort.current = controller;
      const wakingTimer = setTimeout(() => setWaking(true), WAKING_AFTER_MS);
      const started = () => {
        clearTimeout(wakingTimer);
        setWaking(false);
      };
      const patchReply = (patch: (reply: ShownMessage) => ShownMessage) =>
        setMessages((prev) => [...prev.slice(0, -1), patch(prev[prev.length - 1])]);
      try {
        // Not running here yet: this message starts it.
        const target = deployment ?? (await trying!.start());
        const live = chat ?? (await chatOf(agent, target));
        if (!live) throw new Error(t`It has no chat yet. Try again in a moment.`);
        if (!chat) {
          // A deployment is on screen before its chat exists: the panel may have read "none" while this one started.
          await queryClient.cancelQueries({ queryKey: chatKey(target.id) });
          queryClient.setQueryData(chatKey(target.id), live);
        }
        for await (const event of live.send(text, { conversationId, signal: controller.signal })) {
          if (event.type !== 'conversation') started();
          if (event.type === 'conversation') {
            setConversationId(event.conversationId);
            remember(target.id, event.conversationId);
          } else if (event.type === 'text') patchReply((reply) => ({ ...reply, content: reply.content + event.text }));
          else if (event.type === 'tool')
            patchReply((reply) => ({ ...reply, tools: [...(reply.tools ?? []), event.name] }));
          else if (event.type === 'error') setError(event.message);
        }
      } catch (err) {
        if (!controller.signal.aborted) setError(errorMessage(err, String(err)));
      } finally {
        started();
        setSending(false);
      }
    },
    [agent, chat, conversationId, deployment, queryClient, sending, t, trying],
  );

  const newChat = () => {
    abort.current?.abort();
    if (deployment) remember(deployment.id, null);
    setConversationId(null);
    setMessages([]);
    setError(null);
  };

  const openSession = async () => {
    if (!deployment) return;
    const receipt = await agent.useDeployment(deployment.id, true);
    await prepareAgentSession(receipt.process_id);
    void navigation.enterVibe({ processId: receipt.process_id });
  };

  const intro = agentIntroText(agent, locale);
  // A conversation remembered from before was already tried: nothing to point at while it loads.
  const next = !!trying?.next && !trying.notYet && !resumed.current;
  const canSend = trying ? !trying.notYet && (!deployment || !!chat) : !!chat;
  return (
    <div
      className="flex min-h-0 flex-1 flex-col bg-background"
      data-next={next || undefined}
      data-testid="deployed-agent-chat"
    >
      <div
        className={cn(
          'flex h-10 shrink-0 items-center gap-1 border-b pe-1',
          trying ? 'border-input ps-4 text-sm font-medium' : 'h-12 gap-2 px-3',
        )}
      >
        {trying ? (
          <span className="flex-1">
            {next ? <Trans>Try your agent before you deploy</Trans> : <Trans>Try it</Trans>}
          </span>
        ) : (
          <>
            <AgentAvatar agent={agent} className="h-8 w-8 text-xs" data-testid="deployed-agent-chat-avatar" />
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm font-semibold" data-testid="deployed-agent-chat-title">
                {agent.displayName}
              </div>
              <button
                type="button"
                className={badgeVariants({
                  variant: 'secondary',
                  className: 'mt-0.5 cursor-pointer px-1.5 py-0 text-[10px]',
                })}
                onClick={() => navigation.openDock(agent.dockPointer)}
                data-testid="deployed-agent-chat-agent-link"
              >
                <Trans>Deployed agent</Trans>
              </button>
            </div>
          </>
        )}
        <Button variant="ghost" size="sm" onClick={newChat} data-testid="deployed-agent-chat-new">
          <Trans>New chat</Trans>
        </Button>
        {trying ? (
          <Button
            variant="ghost"
            size="icon"
            className="h-8 w-8 text-muted-foreground"
            onClick={trying.openFull}
            disabled={trying.openingFull || agent.enabled === false}
            aria-label={t`Open as a full chat`}
            title={t`Open as a full chat`}
            data-testid="agent-chat"
          >
            {trying.openingFull ? <Loader2 className="h-4 w-4 animate-spin" /> : <Maximize2 className="h-4 w-4" />}
          </Button>
        ) : (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void openSession()}
            data-testid="deployed-agent-open-session"
          >
            <Trans>Open a session on this machine</Trans>
          </Button>
        )}
      </div>

      <div
        className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4 text-sm"
        data-testid="deployed-agent-chat-messages"
      >
        {trying && intro && (
          <div data-testid="agent-intro-message">
            <MarkdownView value={intro} compact />
          </div>
        )}
        {deployment && !isLoading && !chat && !sending ? (
          <p className="text-muted-foreground" data-testid="deployed-agent-chat-unavailable">
            <Trans>This placement has no chat endpoint yet.</Trans>
          </p>
        ) : messages.length === 0 && next && agent.starter_prompts.length > 0 ? (
          <div className="flex flex-wrap gap-2" data-testid="agent-try-prompts">
            {agent.starter_prompts.map((prompt) => (
              <button
                key={prompt}
                type="button"
                className="rounded-full border border-primary/40 px-3 py-1.5 text-start text-sm text-primary transition-colors hover:bg-primary/10"
                onClick={() => void send(prompt)}
              >
                {prompt}
              </button>
            ))}
          </div>
        ) : messages.length === 0 ? (
          <p className="text-muted-foreground">
            {trying
              ? (trying.notYet ??
                (deployment
                  ? intro
                    ? null
                    : t`Send a message to the agent.`
                  : t`Your first message starts it on this computer.`))
              : t`Send a message to this deployed agent.`}
          </p>
        ) : (
          messages.map((message, index) => (
            <div
              key={index}
              className={message.role === 'user' ? 'ms-8 self-end rounded-md bg-muted px-3 py-2' : 'me-8'}
              data-testid={`deployed-agent-chat-${message.role}`}
            >
              {message.tools?.length ? (
                <div className="mb-1 text-[11px] text-muted-foreground">{message.tools.join(' · ')}</div>
              ) : null}
              <div className="whitespace-pre-wrap">
                {message.content ||
                  (message.role === 'assistant' && sending ? (
                    waking && index === messages.length - 1 ? (
                      <span className="italic text-muted-foreground" data-testid="deployed-agent-chat-waking">
                        {deployment ? <Trans>Waking up…</Trans> : <Trans>Starting it on this computer…</Trans>}
                      </span>
                    ) : (
                      '…'
                    )
                  ) : (
                    ''
                  ))}
              </div>
            </div>
          ))
        )}
        {error && (
          <p className="text-destructive" role="alert" data-testid="deployed-agent-chat-error">
            {error}
          </p>
        )}
      </div>

      <CompactExecutionInput
        inline
        onSend={send}
        holdSend={sending}
        disabled={!canSend}
        focusOnOpen={next}
        placeholder={trying ? t`Message the agent…` : t`Message this deployed agent…`}
        draftScope={`agent-chat:${agent.id}`}
      />
    </div>
  );
}
