/**
 * Who may view the agent itself: people it was shared with by name, and anyone with its link. A deployment is what is
 * shared now, so nobody is added here: what was given before is seen and taken back.
 */
import { Agent, Project, TypeId } from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { Trans, useLingui } from '@lingui/react/macro';
import { X } from 'lucide-react';
import { useMemo, useState } from 'react';

import { Button } from '@src/components/ui/button';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { useMembers } from '@src/hooks/use-members';
import { errorMessage } from '@src/lib/error-message';

import { linkCanView, stopLinkView, useVisitorRole } from './agent-public-access';
import { useAgentProjectId } from './use-agent-secrets';

/** One line of the list: a person, or (`userId` null) everyone the link reaches. */
interface Viewer {
  userId: string | null;
  name: string;
}

export function AgentViewers({ agent }: { agent: Agent }) {
  const { t } = useLingui();
  const { currentUser } = useAuth();
  const [role, setRole] = useVisitorRole(agent, true);
  const { members, removeMember } = useMembers(useMemo(() => new TypeId(Agent.type, agent.id), [agent.id]));
  const others = members.filter((m) => m.user_id && m.user_id !== currentUser?.id && !m.roles?.includes('owner'));
  // Whoever is in the project sees the agent through it: that is the project's to take back, and refused here.
  const projectId = useAgentProjectId(agent);
  const through = others.length > 0 ? projectId : null;
  const project = useMembers(useMemo(() => (through ? new TypeId(Project.type, through) : null), [through]));
  const inProject = new Set(project.members.map((m) => m.user_id));
  const [removing, setRemoving] = useState<Viewer | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const viewers: Viewer[] = [
    ...(linkCanView(role) ? [{ userId: null, name: t`Anyone with the link` }] : []),
    ...(through && !project.ready ? [] : others.filter((m) => !inProject.has(m.user_id))).map((m) => ({
      userId: m.user_id!,
      name: m.name || m.email || '',
    })),
  ];
  const remove = async ({ userId }: Viewer) => {
    setBusy(true);
    setProblem(null);
    try {
      if (userId) await removeMember(userId);
      else setRole(await stopLinkView(agent));
    } catch (e) {
      setProblem(errorMessage(e, t`Could not remove`));
    } finally {
      setBusy(false);
    }
  };

  if (viewers.length === 0) return null;
  return (
    <div className="mt-3 max-w-md text-sm" data-testid="agent-viewers">
      <p className="text-muted-foreground">
        <Trans>Can view this agent, from when it was shared directly:</Trans>
      </p>
      <ul>
        {viewers.map((viewer) => (
          <li key={viewer.userId ?? 'link'} className="flex items-center justify-between gap-2">
            <span className="truncate">{viewer.name}</span>
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8 shrink-0 text-muted-foreground"
              disabled={busy}
              onClick={() => setRemoving(viewer)}
              aria-label={t`Remove ${viewer.name}`}
              data-testid={`agent-viewer-remove-${viewer.userId ?? 'link'}`}
            >
              <X className="h-4 w-4" />
            </Button>
          </li>
        ))}
      </ul>
      {problem && (
        <p className="text-xs text-destructive" role="alert">
          {problem}
        </p>
      )}
      <ConfirmDialog
        open={removing !== null}
        onOpenChange={(open) => !open && setRemoving(null)}
        title={removing?.userId ? t`Remove ${removing.name}?` : t`Stop access by link?`}
        description={t`They can no longer view this agent. To give access again, share one of its deployments.`}
        confirmLabel={t`Remove`}
        cancelLabel={t`Cancel`}
        variant="destructive"
        onConfirm={() => void remove(removing!)}
        testId="agent-viewer-remove-confirm"
      />
    </div>
  );
}
