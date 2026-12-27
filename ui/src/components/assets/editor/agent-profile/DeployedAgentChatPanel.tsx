import { Agent, AgentChat, type AgentChatMessage, Deployment, AgentMode } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { useQuery } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';

import { AgentAvatar } from '@src/components/agents/AgentAvatar';
import { startDeploymentSession } from '@src/components/agents/use-agent-launcher';
import { CompactExecutionInput } from '@src/components/entity-execution-panel/CompactExecutionInput';
import { badgeVariants } from '@src/components/ui/badge';
import { errorMessage } from '@src/lib/error-message';
import { Button } from '@src/components/ui/button';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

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
export function DeployedAgentChatPanel({ agent, deployment }: { agent: Agent; deployment: Deployment }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const [conversationId, setConversationId] = useState<string | null>(() => remembered(deployment.id));
  const [messages, setMessages] = useState<ShownMessage[]>([]);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The answer has not started after a moment: the person's machine is waking (paused) or starting (first message).
  const [waking, setWaking] = useState(false);
  const abort = useRef<AbortController | null>(null);

  const { data: chat, isLoading } = useQuery({
    queryKey: ['agent-chat', deployment.id],
    queryFn: () => chatOf(agent, deployment),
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

  const send = useCallback(
    async (text: string) => {
      if (sending || !chat) return;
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
        for await (const event of chat.send(text, { conversationId, signal: controller.signal })) {
          if (event.type !== 'conversation') started();
          if (event.type === 'conversation') {
            setConversationId(event.conversationId);
            remember(deployment.id, event.conversationId);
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
    [chat, conversationId, deployment.id, sending],
  );

  const newChat = () => {
    abort.current?.abort();
    remember(deployment.id, null);
    setConversationId(null);
    setMessages([]);
    setError(null);
  };

  const openSession = async () => {
    setError(null);
    try {
      void navigation.enterVibe({ processId: await startDeploymentSession(agent, deployment.id) });
    } catch (err) {
      setError(errorMessage(err, t`The session could not be opened.`));
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col bg-background" data-testid="deployed-agent-chat">
      <div className="flex h-12 shrink-0 items-center gap-2 border-b px-3">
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
            <Trans>Published agent</Trans>
          </button>
        </div>
        <Button variant="ghost" size="sm" onClick={newChat} data-testid="deployed-agent-chat-new">
          <Trans>New chat</Trans>
        </Button>
        <Button variant="ghost" size="sm" onClick={() => void openSession()} data-testid="deployed-agent-open-session">
          <Trans>Open a session on this machine</Trans>
        </Button>
      </div>

      <div
        className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4 text-sm"
        data-testid="deployed-agent-chat-messages"
      >
        {!isLoading && !chat && !sending ? (
          <p className="text-muted-foreground" data-testid="deployed-agent-chat-unavailable">
            <Trans>This placement has no chat endpoint yet.</Trans>
          </p>
        ) : messages.length === 0 ? (
          <p className="text-muted-foreground">
            <Trans>Send a message to this agent.</Trans>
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
                        <Trans>Waking up…</Trans>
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
        disabled={!chat}
        placeholder={t`Message the agent…`}
        draftScope={`agent-chat:${agent.id}`}
      />
    </div>
  );
}
