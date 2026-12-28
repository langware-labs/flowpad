import {
  LLMEndpoint,
  type Agent,
  type Deployment,
  type PublicDeployment,
  type PublicDeploymentMode,
  type PublicDeploymentOp,
  type PublicDeploymentSetup,
  type PublicDeploymentsState,
  type PublicInviteCode,
} from '@sdk';
import { Plural, Trans, useLingui } from '@lingui/react/macro';
import { ExternalLink, Loader2, Mail, MoreHorizontal, Pause, Play, Plus, RefreshCw, Trash2 } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { endpointIdFromTypeId, endpointTypeId } from '@src/components/llm-endpoints/llm-endpoints-pointer';
import { fundingSources } from '@src/components/llm-endpoints/funding-sources';
import { useLlmEndpoints } from '@src/components/llm-endpoints/use-llm-endpoints';
import { StatePill } from '@src/components/items/ItemCard';
import type { ItemState } from '@src/components/items/item-state';
import { Button, buttonVariants } from '@src/components/ui/button';
import { Checkbox } from '@src/components/ui/checkbox';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { CopyButton } from '@src/components/ui/copy-button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { Input } from '@src/components/ui/input';
import { Label } from '@src/components/ui/label';
import { RadioGroup, RadioGroupItem } from '@src/components/ui/radio-group';
import { Switch } from '@src/components/ui/switch';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { notify } from '@src/notifications';
import { formatTimeAgo } from '@src/utils/format-time-ago';

import {
  DEFAULT_CAP_USD,
  DEFAULT_MAX_DEPLOYMENTS,
  joinsOneMachine,
  openPcLink,
  turnOnPublicDeployments,
  useVisitorRole,
} from './agent-public-access';
import { InviteCodesDialog } from './InviteCodesDialog';
import { ItMessageDialog } from './ItMessageDialog';
import { KeysTheyCanRead } from './KeysTheyCanRead';
import { machineSizeName, useMachineSizeLine } from './MachineSizeChips';
import { useSharedWith } from './use-share-people';

const POLL_MS = 10_000;

interface Draft {
  mode: PublicDeploymentMode;
  max: number | null;
  source: string;
  capUsd: number | null;
}

function draftOf(state: PublicDeploymentsState | null): Draft {
  const s = state?.settings;
  if (!s) return { mode: 'code', max: DEFAULT_MAX_DEPLOYMENTS, source: '', capUsd: DEFAULT_CAP_USD };
  return { mode: s.mode, max: s.max_deployments, source: s.llm_source ?? '', capUsd: s.cap_usd ?? DEFAULT_CAP_USD };
}

const sameDraft = (a: Draft, b: Draft) =>
  a.mode === b.mode && a.max === b.max && a.source === b.source && a.capUsd === b.capUsd;

/** An invite code as the owner sees it: only its last four characters. */
export const maskCode = (last4: string) => `••••${last4}`;

/** Who may open public deployments, in words. */
export function useModeLabel() {
  const { t } = useLingui();
  return (mode: PublicDeploymentMode) => (mode === 'link' ? t`Anyone with the link` : t`Only with a code`);
}

/**
 * One line per invite: a code, the machine it opened (if any) and who it is for. Link visitors (no code) get a
 * line of their own after the codes. Revoked codes are left out: their machine is gone and they open nothing.
 */
export interface InviteLine {
  code: PublicInviteCode | null;
  box: PublicDeployment | null;
}

export function inviteLines(state: PublicDeploymentsState): InviteLine[] {
  const boxOf = new Map(state.deployments.filter((d) => d.code_id).map((d) => [d.code_id as string, d]));
  const lines: InviteLine[] = state.codes
    .filter((c) => c.state !== 'revoked')
    .map((code) => ({ code, box: boxOf.get(code.id) ?? null }));
  for (const box of state.deployments) if (!box.code_id) lines.push({ code: null, box });
  return lines;
}

/**
 * The switch is the link and the codes only: whoever was added by name stays in when it is off. On a shared deployment
 * so does whoever came by the link or a code, and the roster does not tell them apart: it is read again when who came by
 * the codes (`byCode`) changes.
 */
function NamedPeople({ deploymentId, joins, byCode }: { deploymentId: string; joins: boolean; byCode: string }) {
  const { sharedWith, refresh } = useSharedWith(deploymentId);
  useEffect(() => {
    if (joins) void refresh();
  }, [joins, refresh, byCode]);
  if (sharedWith.length === 0) return null;
  return (
    <p className="text-xs text-muted-foreground" data-testid="agent-named-people">
      {joins ? (
        <Plural
          value={sharedWith.length}
          one="# person can talk to it, and keeps access when Sharing is off. Remove them with Share, on the agent's page."
          other="# people can talk to it, and keep access when Sharing is off. Remove them with Share, on the agent's page."
        />
      ) : (
        <Plural
          value={sharedWith.length}
          one="# person was added by name, and keeps access when Sharing is off. Remove them with Share, on the agent's page."
          other="# people were added by name, and keep access when Sharing is off. Remove them with Share, on the agent's page."
        />
      )}
    </p>
  );
}

/** Who the agent is open to, and what they were given: its link and codes, the machines they opened, and the limits. */
export function AgentAutoLaunchTab({
  agent,
  deployment,
}: {
  agent: Agent;
  /** The deployment it is shared from; absent for sharing that was set up before one was named. */
  deployment?: Deployment;
}) {
  const deploymentId = deployment?.id;
  // On a shared deployment nobody gets a machine: none to limit, fund or manage, only who each code let in.
  const joins = joinsOneMachine(deployment);
  const { t } = useLingui();
  const sizeLine = useMachineSizeLine();
  const modeLabel = useModeLabel();
  const [role, setRole, roleKnown] = useVisitorRole(agent, true);
  const [state, setState] = useState<PublicDeploymentsState | null>(null);
  // Why it was never read: "not shared" is only what the hub answered.
  const [unread, setUnread] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft>(draftOf(null));
  const [busy, setBusy] = useState(false);
  const [codesOpen, setCodesOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [revoking, setRevoking] = useState<PublicInviteCode | null>(null);
  // Names as typed, before the hub has them: the poll must not overwrite what is being edited.
  const [names, setNames] = useState<Record<string, string>>({});
  const [resetting, setResetting] = useState<PublicDeployment | null>(null);
  // Refill: the lines whose machines get a new, unspent budget, and its $ (empty: the deployment's).
  const [refilling, setRefilling] = useState<PublicDeployment[] | null>(null);
  const [refillUsd, setRefillUsd] = useState('');
  const [rowBusy, setRowBusy] = useState<string | null>(null);
  const [itOpen, setItOpen] = useState(false);
  // Lines picked for a bulk operation, by line key; the bar's operations run on every one of them.
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkConfirm, setBulkConfirm] = useState<'reset' | 'revoke' | null>(null);
  // IT Enabled per machine as this screen last set it, over what the hub reported.
  const [itOn, setItOn] = useState<Record<string, boolean>>({});

  // The hub's own answer: a visitor budget may be carved from any endpoint the caller may ALLOCATE from
  // (`agent._source_refusal`) -- the same list the New deployment wizard offers.
  const { endpoints } = useLlmEndpoints();
  const sources = useMemo(() => fundingSources(endpoints), [endpoints]);
  // The saved source's name when this account cannot see it in its endpoints list.
  const [savedSourceName, setSavedSourceName] = useState<string | null>(null);
  const savedSource = state?.settings?.llm_source ?? '';
  useEffect(() => {
    const listed = endpoints.some((e) => endpointTypeId(e.id) === savedSource);
    if (!savedSource || listed) return;
    let live = true;
    LLMEndpoint.getById<LLMEndpoint>(endpointIdFromTypeId(savedSource))
      .then((e) => live && setSavedSourceName(e?.name ?? null))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [savedSource, endpoints]);

  const agentRef = useRef(agent);
  agentRef.current = agent;
  const savedKey = useRef<string | null>(null);
  const load = useCallback(async () => {
    try {
      const next = await agentRef.current.publicDeployments();
      // A fresh read resets the draft only when the saved settings changed, so a poll keeps an edit.
      const key = JSON.stringify(next.settings);
      if (key !== savedKey.current) {
        savedKey.current = key;
        setDraft(draftOf(next));
      }
      setState(next);
    } catch (e) {
      setUnread(errorMessage(e, ''));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, agent.id]);

  // Poll only while boxes can exist (on, or some left over): each read costs a provider call per box.
  const watching = Boolean(state?.settings?.allow_visitor_deployment) || (state?.deployments.length ?? 0) > 0;
  useEffect(() => {
    if (!watching) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'hidden') void load();
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [watching, load]);

  if (!state && unread !== null)
    return (
      <p className="text-sm text-destructive" role="alert" title={unread} data-testid="agent-autolaunch-unread">
        <Trans>Could not read how this agent is shared.</Trans>{' '}
        <button
          type="button"
          className="text-primary underline-offset-2 hover:underline"
          onClick={() => {
            setUnread(null);
            void load();
          }}
        >
          <Trans>Try again</Trans>
        </button>
      </p>
    );
  if (!state) return <Loader2 className="h-4 w-4 animate-spin" data-testid="agent-autolaunch-loading" />;

  const enabled = state.settings?.allow_visitor_deployment === true;
  const from = state.settings?.deployment_id;
  const lines = inviteLines(state);
  // Off there with codes or machines left is still that deployment's: Revoke and Reset here would act on them.
  if (deploymentId && from && from !== deploymentId && (enabled || lines.length > 0)) {
    return (
      <p className="text-sm text-muted-foreground" data-testid="agent-autolaunch-elsewhere">
        <Trans>
          This agent is shared from another of its deployments. The people it was shared with are listed there.
        </Trans>
      </p>
    );
  }
  const saved = draftOf(state);
  // Every public box is funded: a visitor came for the agent, never to set up a token source. The
  // first enable takes the owner's first endpoint; they can pick another below.
  const source = draft.source || (sources[0] ? endpointTypeId(sources[0].id) : '');
  const ready = roleKnown && (joins || (Boolean(source) && draft.capUsd !== null && draft.capUsd > 0));
  const link = openPcLink(agent);
  const activeCodes = lines.filter((l) => l.code).length;
  const nameOf = (code: PublicInviteCode) => names[code.id] ?? code.name ?? '';
  const saveName = async (code: PublicInviteCode) => {
    const next = (names[code.id] ?? code.name ?? '').trim();
    if (next === (code.name ?? '')) return;
    try {
      await agent.renamePublicCode(code.id, next);
      await load();
    } catch (e) {
      notify.error({ title: t`Could not rename the invite`, message: errorMessage(e, t`The hub refused the change.`) });
    } finally {
      setNames((prev) => {
        const rest = { ...prev };
        delete rest[code.id];
        return rest;
      });
    }
  };
  const revoke = async (code: PublicInviteCode) => {
    try {
      await agent.revokePublicCode(code.id);
      await load();
    } catch (e) {
      notify.error({ title: t`Could not revoke the code`, message: errorMessage(e, t`The hub refused the change.`) });
    }
  };
  // Who a reset or a revoke is about: the invite's name when it has one, else its code.
  const whoOf = (code: PublicInviteCode | null | undefined) =>
    code?.name ? code.name : code ? maskCode(code.last4) : t`this visitor`;
  const resettingWho = whoOf(state.codes.find((c) => c.id === resetting?.code_id));
  const resettingCode = resetting?.code_last4 ? maskCode(resetting.code_last4) : '';
  const revokingWho = revoking?.name || revoking?.used_by || whoOf(revoking);

  const enable = async () => {
    if (!ready) return;
    setBusy(true);
    try {
      const setup: PublicDeploymentSetup = {
        mode: draft.mode,
        ...(deploymentId ? { deployment_id: deploymentId } : {}),
        ...(joins ? {} : { max_deployments: draft.max, llm_source: source, cap_usd: draft.capUsd as number }),
      };
      const stamped = await turnOnPublicDeployments(agent, setup, state.settings, role);
      if (stamped !== role) setRole(stamped);
      setEditing(false);
      await load();
    } catch (e) {
      notify.error({
        title: t`Could not turn on public deployments`,
        message: errorMessage(e, t`The hub refused the change.`),
        forceToast: true,
      });
    } finally {
      setBusy(false);
    }
  };

  const disable = async () => {
    setBusy(true);
    try {
      await agent.disablePublicDeployments();
      await load();
    } catch (e) {
      notify.error({
        title: t`Could not turn off public deployments`,
        message: errorMessage(e, t`The hub refused the change.`),
        forceToast: true,
      });
    } finally {
      setBusy(false);
    }
  };

  const manage = async (row: PublicDeployment, op: PublicDeploymentOp) => {
    // Opened in the click, filled after the call: a window opened after an await is eaten by popup blockers.
    const tab = op === 'open' ? window.open('about:blank', '_blank') : null;
    setRowBusy(row.node_typeid);
    try {
      const result = await agent.managePublicDeployment(row.node_typeid, op);
      if (op === 'open' && result.workspace_url) {
        if (tab) tab.location.href = result.workspace_url;
        else window.open(result.workspace_url, '_blank');
      }
      await load();
    } catch (e) {
      tab?.close();
      notify.error({
        title: t`Could not change the sandbox`,
        message: errorMessage(e, t`The hub refused the change.`),
      });
    } finally {
      setRowBusy(null);
    }
  };

  const itStateOf = (d: PublicDeployment): boolean | null => itOn[d.node_typeid] ?? d.it_enabled ?? null;
  // The tooltip of a machine's "IT messages" item: what it is, and what a click does.
  const itTip = (on: boolean | null) =>
    on === null
      ? t`Not known yet for this machine. Click to turn them on.`
      : on
        ? t`You can send this machine IT messages. Never while someone is signed in. Click to turn them off.`
        : t`This machine refuses IT messages. Click to turn them on.`;

  const toggleIt = async (row: PublicDeployment) => {
    const next = !(itStateOf(row) ?? false);
    setRowBusy(row.node_typeid);
    try {
      const boxes = await agent.setItSessions([row.node_typeid], next);
      const box = boxes.find((b) => b.node_typeid === row.node_typeid);
      if (box?.error) throw new Error(box.error);
      setItOn((prev) => ({ ...prev, [row.node_typeid]: box ? box.on : next }));
    } catch (e) {
      notify.error({
        title: t`Could not change the IT messages`,
        message: errorMessage(e, t`The machine did not answer.`),
      });
    } finally {
      setRowBusy(null);
    }
  };

  const lineKey = (l: InviteLine) => (l.code?.id ?? l.box?.node_typeid) as string;
  const picked = lines.filter((l) => selected.has(lineKey(l)));
  const pickedBoxes = picked.flatMap((l) => (l.box ? [l.box] : []));
  const pickedCodes = picked.flatMap((l) => (l.code ? [l.code] : []));
  const isPaused = (d: PublicDeployment) => d.status.toUpperCase() === 'PAUSED';
  const allPicked = lines.length > 0 && picked.length === lines.length;
  const toggleLine = (key: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  // One operation over every picked line; each failure is counted, the rest still run.
  // `boxes`: the machines it runs on (a line's own Refill passes its one machine).
  const runBulk = async (
    op: 'pause' | 'resume' | 'reset' | 'refill' | 'revoke' | 'it-on' | 'it-off',
    boxes: PublicDeployment[] = pickedBoxes,
  ) => {
    setBulkBusy(true);
    let failed = 0;
    let reason: unknown = null;
    try {
      if (op === 'it-on' || op === 'it-off') {
        const on = op === 'it-on';
        const boxes = await agent.setItSessions(
          pickedBoxes.map((d) => d.node_typeid),
          on,
        );
        failed = boxes.filter((b) => b.error).length;
        reason = boxes.find((b) => b.error)?.error ?? null;
        setItOn((prev) => ({
          ...prev,
          ...Object.fromEntries(boxes.filter((b) => !b.error).map((b) => [b.node_typeid, b.on])),
        }));
      } else {
        const results = await Promise.allSettled(
          op === 'revoke'
            ? pickedCodes.map((c) => agent.revokePublicCode(c.id))
            : boxes
                .filter((d) => op === 'reset' || op === 'refill' || (op === 'pause' ? !isPaused(d) : isPaused(d)))
                .map((d) =>
                  agent.managePublicDeployment(
                    d.node_typeid,
                    op,
                    op === 'refill' ? Number(refillUsd) || undefined : undefined,
                  ),
                ),
        );
        const rejected = results.filter((r): r is PromiseRejectedResult => r.status === 'rejected');
        failed = rejected.length;
        reason = rejected[0]?.reason ?? null;
        await load();
      }
      if (op === 'revoke') setSelected(new Set());
    } catch (e) {
      failed = Math.max(failed, 1);
      reason = e;
    } finally {
      setBulkBusy(false);
    }
    if (failed)
      notify.error({
        title: t`Could not change ${failed} of the selected`,
        message: errorMessage(reason, t`The hub refused the change.`),
      });
  };

  type BulkOp = Parameters<typeof runBulk>[0];
  const hasBoxes = pickedBoxes.length > 0;
  // The bar's buttons: each shows only when some picked line can take it.
  const bulkActions: { id: BulkOp; label: string; disabled?: boolean; confirm?: 'reset' | 'revoke' }[] = [
    ...(hasBoxes
      ? [
          { id: 'it-on' as const, label: t`IT messages on` },
          { id: 'it-off' as const, label: t`IT messages off` },
          { id: 'pause' as const, label: t`Pause`, disabled: !pickedBoxes.some((d) => !isPaused(d)) },
          { id: 'resume' as const, label: t`Resume`, disabled: !pickedBoxes.some(isPaused) },
          { id: 'reset' as const, label: t`Reset`, confirm: 'reset' as const },
          { id: 'refill' as const, label: t`Refill budget` },
        ]
      : []),
    ...(pickedCodes.length > 0 ? [{ id: 'revoke' as const, label: t`Revoke`, confirm: 'revoke' as const }] : []),
  ];
  const bulkConfirmText = {
    reset: {
      title: t`Reset ${pickedBoxes.length} machines?`,
      description: t`Wipes each machine and starts it fresh from the agent's project. Anything not shared is lost.`,
      label: t`Reset`,
    },
    revoke: {
      title: t`Revoke ${pickedCodes.length} invites?`,
      description: joins
        ? t`The codes stop working, and whoever they let in can no longer talk to the agent.`
        : t`The codes stop working and their machines are deleted.`,
      label: t`Revoke`,
    },
  }[bulkConfirm ?? 'reset'];

  const machineState = (status: string): [state: ItemState, label?: string] => {
    switch (status.toUpperCase()) {
      case 'READY':
        return ['running'];
      case 'PAUSED':
        return ['paused'];
      case 'STARTING':
        return ['starting'];
      case 'STOPPED':
        return ['off', t`Stopped`];
      default:
        return ['off', status];
    }
  };

  return (
    <div className="flex flex-col gap-4" data-testid="agent-autolaunch">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-base font-semibold">
          <Trans>Sharing</Trans>
        </h2>
        <Switch
          checked={enabled}
          disabled={busy || (!enabled && !ready)}
          onCheckedChange={(v) => void (v ? enable() : disable())}
          aria-label={t`Sharing`}
          data-testid="agent-autolaunch-allow"
        />
        {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
        <span className="ms-auto flex items-center gap-2">
          {enabled && link && (
            <CopyButton
              value={link}
              className={buttonVariants({ variant: 'outline', size: 'sm' })}
              title={link}
              label={<Trans>Copy link</Trans>}
              testId="agent-autolaunch-link-copy"
            />
          )}
          {(enabled || lines.length > 0) && (
            <Button size="sm" onClick={() => setCodesOpen(true)} data-testid="agent-autolaunch-codes">
              <Plus className="h-3.5 w-3.5" />
              <Trans>New code</Trans>
            </Button>
          )}
          {state.deployments.length > 0 && (
            <DropdownMenu modal={false}>
              <DropdownMenuTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-8 w-8 text-muted-foreground"
                  aria-label={t`More`}
                  title={t`More`}
                  data-testid="agent-invite-more"
                >
                  <MoreHorizontal className="h-4 w-4" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="min-w-48">
                <DropdownMenuItem
                  onSelect={() => setItOpen(true)}
                  title={t`Ask every machine that takes IT messages one thing; the answers come back as one conversation in your Stream Inbox.`}
                  data-testid="it-message-send-open"
                >
                  <Mail />
                  <Trans>Send IT message</Trans>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          )}
        </span>
      </div>
      {enabled && !editing && (
        <p className="text-sm text-muted-foreground" data-testid="agent-invite-summary">
          {[
            modeLabel(saved.mode),
            !joins && saved.max !== null ? t`up to ${saved.max} machines` : null,
            joins ? null : t`$${saved.capUsd ?? 0} per person`,
          ]
            .filter(Boolean)
            .join(' · ')}
          <button
            type="button"
            className="ms-2 text-primary underline-offset-2 hover:underline"
            onClick={() => setEditing(true)}
            data-testid="agent-invite-edit-settings"
          >
            <Trans>Edit</Trans>
          </button>
        </p>
      )}
      {enabled && editing && (
        <div className="flex flex-col gap-3 rounded-md border p-3" data-testid="agent-invite-settings">
          <RadioGroup
            value={draft.mode}
            onValueChange={(v) => setDraft({ ...draft, mode: v as PublicDeploymentMode })}
            className="gap-1.5"
            aria-label={t`Who can open it`}
          >
            <label className="flex items-center gap-2 text-sm">
              <RadioGroupItem value="link" data-testid="agent-autolaunch-mode-link" />
              {modeLabel('link')}
            </label>
            <label className="flex items-center gap-2 text-sm">
              <RadioGroupItem value="code" data-testid="agent-autolaunch-mode-code" />
              {modeLabel('code')}
            </label>
          </RadioGroup>

          {!joins && (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <Label htmlFor="agent-autolaunch-max" className="text-xs">
                <Trans>Machines at once, at most</Trans>
              </Label>
              <Input
                id="agent-autolaunch-max"
                type="number"
                min={1}
                className="h-8 w-20 text-xs"
                value={draft.max ?? ''}
                placeholder={t`no limit`}
                onChange={(e) => setDraft({ ...draft, max: e.target.value === '' ? null : Number(e.target.value) })}
                data-testid="agent-autolaunch-max"
              />
              <Label htmlFor="agent-autolaunch-cap" className="ms-3 text-xs">
                <Trans>$ per person</Trans>
              </Label>
              <Input
                id="agent-autolaunch-cap"
                type="number"
                min={0}
                step="0.5"
                className="h-8 w-24 text-xs"
                value={draft.capUsd ?? ''}
                onChange={(e) => setDraft({ ...draft, capUsd: e.target.value === '' ? null : Number(e.target.value) })}
                data-testid="agent-autolaunch-cap"
              />
              <Label htmlFor="agent-autolaunch-source" className="ms-3 text-xs">
                <Trans>paid from</Trans>
              </Label>
              <select
                id="agent-autolaunch-source"
                className="h-8 min-w-0 flex-1 rounded-md border border-input bg-background px-2 text-xs"
                value={draft.source}
                onChange={(e) => setDraft({ ...draft, source: e.target.value })}
                data-testid="agent-autolaunch-source"
              >
                {!draft.source && <option value="">{t`Choose the LLM endpoint people spend`}</option>}
                {sources.map((e) => (
                  <option key={e.id} value={endpointTypeId(e.id)}>
                    {e.name}
                  </option>
                ))}
                {/* The saved source, even when this account cannot allocate from it any more. */}
                {draft.source && !sources.some((e) => endpointTypeId(e.id) === draft.source) && (
                  <option value={draft.source}>
                    {endpoints.find((e) => endpointTypeId(e.id) === draft.source)?.name ||
                      savedSourceName ||
                      draft.source}
                  </option>
                )}
              </select>
            </div>
          )}

          <div className="flex gap-2">
            <Button
              size="sm"
              onClick={() => void enable()}
              disabled={busy || !ready || sameDraft(draft, saved)}
              data-testid="agent-autolaunch-update"
            >
              <Trans>Save</Trans>
            </Button>
            <Button
              variant="ghost"
              size="sm"
              disabled={busy}
              onClick={() => {
                setDraft(saved);
                setEditing(false);
              }}
            >
              <Trans>Cancel</Trans>
            </Button>
          </div>
        </div>
      )}
      {deployment && (
        <NamedPeople
          deploymentId={deployment.id}
          joins={joins}
          byCode={lines.map((l) => l.code?.used_by ?? '').join()}
        />
      )}
      {!joins && (
        <>
          <KeysTheyCanRead agent={agent} deployment={deployment} />
          <p className="text-xs text-muted-foreground" data-testid="agent-autolaunch-consent">
            <Trans>
              Each visitor gets a copy of this agent&apos;s project in their own sandbox. Review the Git history before
              enabling public deployments. Earlier commits may include names and email addresses.
            </Trans>
          </p>
        </>
      )}
      {!joins && !enabled && sources.length === 0 && (
        <p className="text-xs text-destructive" data-testid="agent-autolaunch-no-source">
          <Trans>Add an LLM endpoint you administer first (LLM Endpoints): visitors are funded from it.</Trans>
        </p>
      )}

      {lines.length > 0 && (
        <div className="flex min-h-8 flex-wrap items-center gap-3 px-3 text-xs">
          <Checkbox
            checked={allPicked ? true : picked.length > 0 ? 'indeterminate' : false}
            onCheckedChange={(v) => setSelected(v === true ? new Set(lines.map(lineKey)) : new Set())}
            aria-label={t`Select all`}
            data-testid="agent-invite-select-all"
          />
          {picked.length === 0 ? (
            <span data-testid="agent-invite-count">
              {joins ? (
                <Plural value={activeCodes} one="# code" other="# codes" />
              ) : (
                <Trans>
                  {activeCodes} codes · {state.deployments.length} machines
                </Trans>
              )}
            </span>
          ) : (
            <span className="flex flex-1 flex-wrap items-center gap-2" data-testid="agent-invite-bulk">
              <span className="flex-1 font-medium">
                <Trans>{picked.length} selected</Trans>
              </span>
              {bulkBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {bulkActions.map((a) => (
                <Button
                  key={a.id}
                  variant={a.confirm ? 'ghost' : 'outline'}
                  size="sm"
                  className="h-7 px-2 text-xs"
                  disabled={bulkBusy || a.disabled}
                  onClick={() =>
                    a.id === 'refill'
                      ? setRefilling(pickedBoxes)
                      : a.confirm
                        ? setBulkConfirm(a.confirm)
                        : void runBulk(a.id)
                  }
                  data-testid={`agent-invite-bulk-${a.id}`}
                >
                  {a.label}
                </Button>
              ))}
              <Button variant="link" size="sm" className="h-7 px-1 text-xs" onClick={() => setSelected(new Set())}>
                <Trans>Clear</Trans>
              </Button>
            </span>
          )}
        </div>
      )}
      {lines.length > 0 ? (
        <ul className="flex flex-col divide-y rounded-md border" data-testid="agent-invite-lines">
          {lines.map((line) => {
            const { code, box: d } = line;
            const rowSize = d?.machine_size ?? code?.machine_size;
            const key = lineKey(line);
            const paused = !!d && isPaused(d);
            const rowLocked = !!d && rowBusy === d.node_typeid;
            const [boxState, boxLabel] = d ? machineState(d.status) : [];
            const it = d ? itStateOf(d) : null;
            return (
              <li
                key={key}
                className="flex items-center gap-3 px-3 py-2.5"
                data-testid={d ? 'agent-autolaunch-deployment' : 'agent-invite-unused'}
              >
                <Checkbox
                  checked={selected.has(key)}
                  onCheckedChange={() => toggleLine(key)}
                  aria-label={t`Select`}
                  data-testid="agent-invite-select"
                />
                <span className="flex min-w-0 flex-1 items-center gap-2">
                  {code ? (
                    <>
                      {/* As wide as its text, so the code sits beside the name. */}
                      <span className="inline-grid min-w-0 text-sm font-medium">
                        <span className="invisible col-start-1 row-start-1 truncate whitespace-pre" aria-hidden>
                          {nameOf(code) || t`Add a name`}
                        </span>
                        <Input
                          size={1}
                          className="col-start-1 row-start-1 h-auto w-full min-w-0 border-0 bg-transparent p-0 text-sm font-medium shadow-none placeholder:font-normal focus-visible:ring-0 md:text-sm"
                          value={nameOf(code)}
                          placeholder={t`Add a name`}
                          aria-label={t`Name of invite ••••${code.last4}`}
                          onChange={(e) => setNames((prev) => ({ ...prev, [code.id]: e.target.value }))}
                          onBlur={() => void saveName(code)}
                          onKeyDown={(e) => e.key === 'Enter' && (e.target as HTMLInputElement).blur()}
                          data-testid="agent-invite-name"
                        />
                      </span>
                      <span className="shrink-0 font-mono text-xs text-muted-foreground">{maskCode(code.last4)}</span>
                    </>
                  ) : (
                    <span className="text-sm text-muted-foreground">{t`Link visitor`}</span>
                  )}
                </span>
                {!joins && (
                  <span
                    className="w-16 shrink-0 text-xs text-muted-foreground"
                    title={rowSize ? sizeLine(rowSize) : undefined}
                    data-testid="invite-machine-size"
                  >
                    {rowSize && t(machineSizeName[rowSize])}
                  </span>
                )}
                <span className={cn('shrink-0', joins ? 'max-w-[50%]' : 'w-24')}>
                  {boxState ? (
                    <StatePill state={boxState} label={boxLabel} />
                  ) : code?.used_by ? (
                    <span className="block truncate text-xs" title={code.used_by} data-testid="agent-invite-used-by">
                      {code.used_by}
                    </span>
                  ) : (
                    <span className="text-xs text-muted-foreground">{t`Not used yet`}</span>
                  )}
                </span>
                {!joins && (
                  <span className="w-24 shrink-0 text-xs text-muted-foreground">
                    {d ? formatTimeAgo(d.last_used_at) : null}
                  </span>
                )}
                <span className={cn('flex shrink-0 items-center justify-end gap-1', !joins && 'w-[8.5rem]')}>
                  {d && (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={rowLocked}
                      onClick={() => void manage(d, 'open')}
                      data-testid="agent-invite-open"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                      <Trans>Open</Trans>
                    </Button>
                  )}
                  {(d || code) && (
                    <DropdownMenu modal={false}>
                      <DropdownMenuTrigger asChild>
                        <Button
                          variant="ghost"
                          size="icon"
                          className="h-8 w-8 text-muted-foreground"
                          disabled={rowLocked}
                          aria-label={t`More`}
                          title={t`More`}
                          data-testid="agent-invite-row-more"
                        >
                          {rowLocked ? (
                            <Loader2 className="h-4 w-4 animate-spin" />
                          ) : (
                            <MoreHorizontal className="h-4 w-4" />
                          )}
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end" className="min-w-48">
                        {d && (
                          <>
                            <DropdownMenuItem
                              onSelect={() => void manage(d, paused ? 'resume' : 'pause')}
                              data-testid="agent-invite-pause"
                            >
                              {paused ? <Play /> : <Pause />}
                              {paused ? <Trans>Resume</Trans> : <Trans>Pause</Trans>}
                            </DropdownMenuItem>
                            <DropdownMenuItem onSelect={() => setResetting(d)} data-testid="agent-invite-reset">
                              <RefreshCw />
                              <Trans>Reset machine</Trans>
                            </DropdownMenuItem>
                            <DropdownMenuItem onSelect={() => setRefilling([d])} data-testid="agent-invite-refill">
                              <Plus />
                              <Trans>Refill budget</Trans>
                            </DropdownMenuItem>
                            <DropdownMenuItem
                              onSelect={() => void toggleIt(d)}
                              title={itTip(it)}
                              data-it-enabled={it === null ? 'unknown' : String(it)}
                              data-testid="it-sessions-state"
                            >
                              <Mail />
                              {it === null ? t`IT messages` : it ? t`IT messages: on` : t`IT messages: off`}
                            </DropdownMenuItem>
                          </>
                        )}
                        {d && code && <DropdownMenuSeparator />}
                        {code && (
                          <DropdownMenuItem
                            className="text-destructive"
                            onSelect={() => setRevoking(code)}
                            data-testid="agent-invite-revoke"
                          >
                            <Trash2 />
                            <Trans>Revoke</Trans>
                          </DropdownMenuItem>
                        )}
                      </DropdownMenuContent>
                    </DropdownMenu>
                  )}
                </span>
              </li>
            );
          })}
        </ul>
      ) : (
        enabled && (
          <p className="text-xs text-muted-foreground" data-testid="agent-autolaunch-no-deployments">
            <Trans>No invites yet.</Trans>
          </p>
        )
      )}

      {/* Mounted only while open: the conversation dialog navigates, and this tab also renders outside a router. */}
      {itOpen && (
        <ItMessageDialog
          agent={agent}
          open
          onClose={() => setItOpen(false)}
          machines={state.deployments.length}
          off={state.deployments.filter((d) => itStateOf(d) === false).length}
        />
      )}
      <InviteCodesDialog agent={agent} joins={joins} open={codesOpen} onOpenChange={setCodesOpen} onChanged={load} />
      <ConfirmDialog
        open={resetting !== null}
        onOpenChange={(o) => !o && setResetting(null)}
        title={t`Reset ${resettingWho}'s machine?`}
        description={t`Wipes the machine and starts it fresh from the agent's project. Anything not shared is lost. The code ${resettingCode} stays ${resettingWho}'s.`}
        confirmLabel={t`Reset`}
        cancelLabel={t`Cancel`}
        variant="destructive"
        onConfirm={() => resetting && void manage(resetting, 'reset')}
        testId="agent-autolaunch-reset"
      />
      <ConfirmDialog
        open={refilling !== null}
        onOpenChange={(o) => {
          if (!o) {
            setRefilling(null);
            setRefillUsd('');
          }
        }}
        title={t`Refill the LLM budget of ${refilling?.length ?? 0} machines?`}
        description={t`Each machine gets a new budget with nothing spent. The machine and its work stay as they are.`}
        confirmLabel={t`Refill`}
        cancelLabel={t`Cancel`}
        onConfirm={() => refilling && void runBulk('refill', refilling)}
        testId="agent-invite-refill-confirm"
      >
        <div className="flex items-center gap-2 text-xs">
          <span>
            <Trans>$ per person</Trans>
          </span>
          <Input
            type="number"
            min={0.5}
            step={0.5}
            className="h-8 w-24 text-xs"
            value={refillUsd}
            placeholder={String(saved.capUsd ?? '')}
            onChange={(e) => setRefillUsd(e.target.value)}
            aria-label={t`New budget in dollars`}
            data-testid="agent-invite-refill-usd"
          />
        </div>
      </ConfirmDialog>
      <ConfirmDialog
        open={revoking !== null}
        onOpenChange={(o) => !o && setRevoking(null)}
        title={t`Revoke ${revokingWho}'s invite?`}
        description={
          revoking?.state !== 'in_use'
            ? t`The code stops working.`
            : joins
              ? t`The code stops working, and whoever it let in can no longer talk to the agent.`
              : t`The code stops working and its machine is deleted.`
        }
        confirmLabel={t`Revoke`}
        cancelLabel={t`Cancel`}
        variant="destructive"
        onConfirm={() => revoking && void revoke(revoking)}
        testId="invite-code-revoke"
      />
      <ConfirmDialog
        open={bulkConfirm !== null}
        onOpenChange={(o) => !o && setBulkConfirm(null)}
        title={bulkConfirmText.title}
        description={bulkConfirmText.description}
        confirmLabel={bulkConfirmText.label}
        cancelLabel={t`Cancel`}
        variant="destructive"
        onConfirm={() => bulkConfirm && void runBulk(bulkConfirm)}
        testId="agent-invite-bulk-confirm"
      />
    </div>
  );
}
