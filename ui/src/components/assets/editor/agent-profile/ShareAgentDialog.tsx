/** Share an agent: with people, by name or email, and with anyone who has its link. The invite logic is in `share-agent.ts`. */
import {
  clearPublicAccess,
  PUBLIC_VIEWER_ROLE,
  setPublicAccess,
  TypeId,
  type Agent,
  type AgentVersionState,
  type ConversationParticipant,
  type PublicDeploymentsState,
} from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { Trans, useLingui } from '@lingui/react/macro';
import { Check, Copy, Globe, Loader2, Play, X } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';

import { AddressBookButton } from '@src/components/contact-picker/AddressBookButton';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';
import { endpointTypeId } from '@src/components/llm-endpoints/llm-endpoints-pointer';
import { fundingSources } from '@src/components/llm-endpoints/funding-sources';
import { useLlmEndpoints } from '@src/components/llm-endpoints/use-llm-endpoints';
import { Button } from '@src/components/ui/button';
import { useCopied } from '@src/components/ui/copy-button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@src/components/ui/dialog';
import { Switch } from '@src/components/ui/switch';
import { useMembers } from '@src/hooks/use-members';
import { errorMessage } from '@src/lib/error-message';
import { pickInvitableEmails } from '@src/pages/hub-home/share-sandbox';

import { DEFAULT_CAP_USD, DEFAULT_MAX_DEPLOYMENTS, turnOnPublicDeployments } from './AgentAutoLaunchTab';
import { agentLaunchLink, useVisitorRole, VISITOR_RUNNER_ROLE } from './agent-public-access';
import { AgentPublishButton } from './AgentPublishButton';
import { shareAgentByEmail } from './share-agent';

export interface ShareAgentDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  agent: Agent;
  /** Sharing lands on the published hub row, so an unpublished agent is offered Publish first; null = not read yet. */
  version: AgentVersionState | null;
  /** Re-reads the version that decides "published". */
  onPublished: () => void | Promise<void>;
}

export function ShareAgentDialog({ open, onOpenChange, agent, version, onPublished }: ShareAgentDialogProps) {
  const { copied, copy } = useCopied();
  const agentName = agent.getDisplayName() || agent.name || 'agent';
  const published = version?.published === true;
  const link = published ? agentLaunchLink(agent) : null;
  /** Someone is picked and not added yet: Done would drop them without a word. */
  const [picking, setPicking] = useState(false);
  const { t } = useLingui();

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg" data-testid="share-agent-dialog">
        <DialogHeader>
          <DialogTitle>
            <Trans>Share {agentName}</Trans>
          </DialogTitle>
          <DialogDescription className="sr-only">
            <Trans>
              People you share with can view this agent and its files. They can't edit, deploy or share it on.
            </Trans>
          </DialogDescription>
        </DialogHeader>
        {published ? (
          <ShareControls agent={agent} onPicking={setPicking} />
        ) : (
          // Unknown (`version` unread) is not "unpublished": nothing is offered until it is known.
          version && (
            <div className="flex items-center gap-3 rounded-md border px-3 py-2.5 text-sm">
              <span className="min-w-0 flex-1">
                <Trans>Publish the agent first, then share it.</Trans>
              </span>
              <AgentPublishButton agent={agent} onPublished={onPublished} testId="share-agent-publish" />
            </div>
          )
        )}
        <DialogFooter>
          {link && (
            <Button
              variant="outline"
              size="sm"
              onClick={() => void copy(link)}
              title={link}
              data-testid="agent-launch-link-copy"
            >
              {copied ? <Check className="h-3.5 w-3.5 text-green-500" /> : <Copy className="h-3.5 w-3.5" />}
              <Trans>Copy link</Trans>
            </Button>
          )}
          <Button
            size="sm"
            disabled={published && picking}
            title={published && picking ? t`Add the people you picked, or remove them` : undefined}
            onClick={() => onOpenChange(false)}
            data-testid="share-agent-done"
          >
            <Trans>Done</Trans>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Who can reach the published agent: the people added, and the two things its link may let anyone do. */
function ShareControls({ agent, onPicking }: { agent: Agent; onPicking: (picking: boolean) => void }) {
  const { t } = useLingui();
  const { currentUser } = useAuth();
  const [selected, setSelected] = useState<ConversationParticipant[]>([]);
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  useEffect(() => {
    onPicking(selected.length > 0);
    return () => onPicking(false);
  }, [selected.length, onPicking]);

  // Who it is shared with: the agent's hub roster (owner only — the hub refuses it to anyone else).
  const { members, removeMember, refresh } = useMembers(useMemo(() => new TypeId('agent', agent.id), [agent.id]));
  const sharedWith = members.filter((m) => m.user_id && m.user_id !== currentUser?.id && !m.roles?.includes('owner'));

  /** One change at a time; a refusal is said here, in the dialog it happened in. */
  const act = useCallback(async (run: () => Promise<void>, failure: string) => {
    setBusy(true);
    setProblems([]);
    try {
      await run();
    } catch (e) {
      setProblems([errorMessage(e, failure)]);
    } finally {
      setBusy(false);
    }
  }, []);

  const add = () => {
    const emails = pickInvitableEmails(selected, [], currentUser?.email);
    if (emails.length === 0) return setProblems([t`Add someone to share with.`]);
    void act(
      async () => {
        // Always resolves — failures are reported per address, and stay picked to be corrected or tried again.
        const { granted, failed } = await shareAgentByEmail(agent, emails);
        setProblems(failed.map((f) => `${f.email} — ${f.reason}`));
        setSelected(selected.filter((p) => !granted.includes((p.email ?? '').toLowerCase())));
        if (granted.length > 0) await refresh();
      },
      t`Could not share`,
    );
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center gap-2">
        <div className="min-w-0 flex-1">
          <ContactPicker
            value={selected}
            onChange={setSelected}
            excludeUserId={currentUser?.id ?? undefined}
            disabled={busy}
            includeGroups={false}
            placeholder={t`Add people by name or email…`}
            testId="share-agent-input"
          />
        </div>
        <AddressBookButton value={selected} onChange={setSelected} excludeUserId={currentUser?.id ?? undefined} />
        <Button variant="outline" className="text-xs" onClick={add} disabled={busy} data-testid="share-agent-submit">
          <Trans>Add</Trans>
        </Button>
      </div>

      {sharedWith.length > 0 && (
        <ul className="flex flex-col gap-1 text-sm" data-testid="share-agent-members">
          {sharedWith.map((m) => (
            <li key={m.user_id} className="flex items-center justify-between gap-2">
              <span className="truncate" title={m.email ?? undefined}>
                {m.name || m.email}
              </span>
              <span className="flex shrink-0 items-center gap-1 text-xs text-muted-foreground">
                <Trans>Can view</Trans>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-8 w-8"
                  disabled={busy}
                  onClick={() => void act(() => removeMember(m.user_id!), t`Could not remove`)}
                  aria-label={t`Remove ${m.name || m.email || ''}`}
                  data-testid={`share-agent-remove-${m.user_id}`}
                >
                  <X className="h-4 w-4" />
                </Button>
              </span>
            </li>
          ))}
        </ul>
      )}

      <LinkSwitches agent={agent} busy={busy} act={act} />

      {problems.length > 0 && (
        <ul className="flex flex-col gap-0.5 text-xs text-destructive" role="alert">
          {problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

const rolesOf = (role: string | null) => (role ?? '').split(', ').filter(Boolean);

/** What anyone with the link may do: view the agent, and run it on a machine of their own. */
function LinkSwitches({
  agent,
  busy,
  act,
}: {
  agent: Agent;
  busy: boolean;
  act: (run: () => Promise<void>, failure: string) => Promise<void>;
}) {
  const { t } = useLingui();
  const [role, setRole, roleKnown] = useVisitorRole(agent, true);
  const [invites, setInvites] = useState<PublicDeploymentsState | null>(null);
  const [unread, setUnread] = useState(false);
  // Both switches write the one visitor stamp, so neither moves before what it holds now is known.
  const known = roleKnown && !!invites;
  const { endpoints } = useLlmEndpoints();

  const load = useCallback(async () => setInvites(await agent.publicDeployments()), [agent]);
  useEffect(() => {
    setUnread(false);
    load().catch(() => setUnread(true));
  }, [load]);

  const settings = invites?.settings ?? null;
  const invitesOn = settings?.allow_visitor_deployment === true;
  const canRun = invitesOn && settings?.mode === 'link';
  // The runner role alone is what invite codes need: it is not "anyone can view".
  const canView = rolesOf(role).some((r) => r !== VISITOR_RUNNER_ROLE);
  const saved = endpoints.find((e) => endpointTypeId(e.id) === settings?.llm_source);
  const source =
    settings?.llm_source ?? (fundingSources(endpoints)[0] ? endpointTypeId(fundingSources(endpoints)[0].id) : '');
  const sourceName = (saved ?? fundingSources(endpoints)[0])?.name ?? t`your tokens`;
  const cap = settings?.cap_usd ?? DEFAULT_CAP_USD;

  const setView = (on: boolean) =>
    act(
      async () => {
        const roles = on
          ? [...rolesOf(role), PUBLIC_VIEWER_ROLE]
          : rolesOf(role).filter((r) => invitesOn && r === VISITOR_RUNNER_ROLE);
        const access = roles.length
          ? await setPublicAccess(agent.typeId, 'visitor', roles)
          : await clearPublicAccess(agent.typeId, 'visitor');
        setRole(access.roles.join(', ') || null);
      },
      t`Could not change who can view it`,
    );

  const setRun = (on: boolean) =>
    act(
      async () => {
        // Codes already given keep working: off goes back to "only with a code", and turns it all off without codes.
        const codesLive = invites?.codes.some((c) => c.state !== 'revoked');
        if (!on && !codesLive) await agent.disablePublicDeployments();
        else
          setRole(
            await turnOnPublicDeployments(
              agent,
              {
                mode: on ? 'link' : 'code',
                max_deployments: settings ? settings.max_deployments : DEFAULT_MAX_DEPLOYMENTS,
                ...(settings ? { wrong_code_limit_per_hour: settings.wrong_code_limit_per_hour } : {}),
                llm_source: source,
                cap_usd: cap,
              },
              role,
            ),
          );
        await load();
      },
      t`Could not change who can run it`,
    );

  return (
    <>
      <LinkSwitch
        icon={<Globe className="h-4 w-4 shrink-0 text-muted-foreground" />}
        label={t`Anyone with the link can view`}
        checked={canView}
        disabled={busy || !known}
        onChange={(on) => void setView(on)}
        testId="agent-public-access"
      />
      <LinkSwitch
        icon={<Play className="h-4 w-4 shrink-0 text-muted-foreground" />}
        label={t`Anyone with the link can run it`}
        sub={
          source
            ? t`Each gets a machine of their own, up to $${cap} from ${sourceName}`
            : t`Needs an LLM endpoint you administer: each person's machine is paid from it.`
        }
        checked={canRun}
        busy={!invites && !unread}
        disabled={busy || !known || (!canRun && !source)}
        onChange={(on) => void setRun(on)}
        testId="agent-public-run"
      />
      {unread && (
        <p className="text-xs text-destructive" role="alert" data-testid="agent-public-unread">
          <Trans>Could not read who can use the link. Open Share again to retry.</Trans>
        </p>
      )}
    </>
  );
}

function LinkSwitch({
  icon,
  label,
  sub,
  checked,
  busy = false,
  disabled,
  onChange,
  testId,
}: {
  icon: ReactNode;
  label: string;
  sub?: string;
  checked: boolean;
  busy?: boolean;
  disabled: boolean;
  onChange: (on: boolean) => void;
  testId: string;
}) {
  return (
    <div className="flex items-center gap-3 rounded-md border px-3 py-2.5">
      {icon}
      <div className="min-w-0 flex-1">
        <div className="text-sm">{label}</div>
        {sub && <div className="text-xs text-muted-foreground">{sub}</div>}
      </div>
      {busy && <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" />}
      <Switch
        checked={checked}
        disabled={disabled}
        onCheckedChange={onChange}
        aria-label={label}
        data-testid={testId}
      />
    </div>
  );
}
