/**
 * Share an agent: with whom, and whether they may change it. Its whole project goes with it, and the dialog says so
 * before anything is shared (`share-agent.ts`).
 */
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2 } from 'lucide-react';
import { useState } from 'react';
import { teamTypeIdOf, type Agent, type ConversationParticipant, type Project } from '@sdk';
import { useAuth } from '@sdk/react/hooks';

import { AddressBookButton } from '@src/components/contact-picker/AddressBookButton';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';
import { participantLabel } from '@src/components/conversation/participant-display';
import { Button } from '@src/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@src/components/ui/dialog';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { useCloudLoginGate } from '@src/hooks/use-cloud-login-gate';
import { describeApiError, errorMessage } from '@src/lib/error-message';

import { AgentAccess, publishForSharing, shareAgent } from './share-agent';

/** What the publish answers for a git project whose changes are only on this computer. */
const UNSAVED = new Set(['not_committed', 'not_pushed']);

/** How a picked person or team is addressed. The pickers offer only whom Flowpad reaches (`on={null}`). */
const addressOf = (p: ConversationParticipant) =>
  teamTypeIdOf(p)?.toString() ?? ((p.email ?? '').trim().toLowerCase() || (p.user_id ?? '').trim() || null);

export function ShareAgentDialog({ agent, project, onClose }: { agent: Agent; project: Project; onClose: () => void }) {
  const { t } = useLingui();
  const { currentUser } = useAuth();
  const ensureCloudLogin = useCloudLoginGate();
  const [selected, setSelected] = useState<ConversationParticipant[]>([]);
  const [access, setAccess] = useState(AgentAccess.View);
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  // The project has changes that are not in git yet: sharing sends them only once the person says so.
  const [unsaved, setUnsaved] = useState(false);
  const [shared, setShared] = useState<string[]>([]);
  const agentName = agent.displayName;
  const projectName = project.name ?? t`its project`;

  const share = async () => {
    const login = await ensureCloudLogin();
    if (!login.ok) {
      setProblems([login.error]);
      return;
    }
    setBusy(true);
    setProblems([]);
    try {
      await publishForSharing(agent, unsaved);
      setUnsaved(false);
      const teams = selected.flatMap((p) => teamTypeIdOf(p) ?? []);
      const people = selected.flatMap((p) => (teamTypeIdOf(p) ? [] : (addressOf(p) ?? [])));
      const nameOf = (who: string) => {
        const picked = selected.find((p) => addressOf(p) === who);
        return picked ? participantLabel(picked) : who;
      };
      const outcome = await shareAgent(project, agent.typeId, { people, teams, access });
      setShared((now) => [...now, ...outcome.shared.map(nameOf)]);
      setProblems(outcome.failed.map((f) => `${nameOf(f.who)}: ${errorMessage(f.error, t`could not be added`)}`));
      setSelected(selected.filter((p) => !outcome.shared.includes(addressOf(p) ?? '')));
    } catch (error) {
      // Refused again after they said to commit: it could not be done, and the refusal says why.
      if (!unsaved && UNSAVED.has(describeApiError(error).code)) setUnsaved(true);
      else setProblems([errorMessage(error, t`Could not share`)]);
    } finally {
      setBusy(false);
    }
  };

  const sharedWith = shared.join(', ');
  const done = shared.length > 0 && selected.length === 0 && problems.length === 0;

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="flex flex-col gap-4 sm:max-w-lg" data-testid="share-agent-dialog">
        <DialogHeader>
          <DialogTitle className="pe-6">
            <Trans>Share {agentName}</Trans>
          </DialogTitle>
          <DialogDescription>
            {done ? (
              <Trans>They got a message that opens {agentName} in the project.</Trans>
            ) : (
              <Trans>
                The agent is part of the project <strong>{projectName}</strong>, so the whole project is shared.
              </Trans>
            )}
          </DialogDescription>
        </DialogHeader>

        {done ? (
          <p className="text-sm" data-testid="share-agent-done">
            <Trans>
              Shared with <strong>{sharedWith}</strong>
            </Trans>
          </p>
        ) : (
          <>
            <ContactPicker
              value={selected}
              onChange={setSelected}
              excludeUserId={currentUser?.id}
              disabled={busy}
              includeTeams
              on={null}
              placeholder={t`Add people by name or email…`}
              testId="share-agent-people"
              trailing={
                <AddressBookButton value={selected} onChange={setSelected} excludeUserId={currentUser?.id} on={null} />
              }
            />
            <div className="flex flex-col gap-2">
              <SegmentedControl
                options={[
                  [AgentAccess.View, t`Can view`],
                  [AgentAccess.Edit, t`Can edit`],
                ]}
                value={access}
                onChange={setAccess}
                disabled={busy}
                ariaLabel={t`What they can do`}
                testId="share-agent-access"
                className="self-start"
              />
              <p className="text-xs text-muted-foreground" data-testid="share-agent-access-means">
                {access === AgentAccess.Edit ? (
                  <Trans>
                    They can change the project and publish new versions. Your deployments of it then run those
                    versions, with your keys.
                  </Trans>
                ) : (
                  <Trans>They can open the project and run its agents on their own computer.</Trans>
                )}
              </p>
            </div>
            <p className="text-xs text-muted-foreground">
              <Trans>
                They see the project's files, its other agents and the names of its conversations. Keys and .env files
                are not shared.
              </Trans>
            </p>
            {unsaved && (
              <p className="text-sm" role="alert" data-testid="share-agent-unsaved">
                <Trans>The project has changes that are not in git yet. Commit and push them to share it.</Trans>
              </p>
            )}
          </>
        )}

        {problems.length > 0 && (
          <ul
            className="flex flex-col gap-0.5 text-xs text-destructive"
            role="alert"
            data-testid="share-agent-problems"
          >
            {problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        )}

        <DialogFooter>
          {done ? (
            <Button onClick={onClose} data-testid="share-agent-close">
              <Trans>Done</Trans>
            </Button>
          ) : (
            <Button onClick={() => void share()} disabled={busy || !selected.length} data-testid="share-agent-submit">
              {busy && <Loader2 className="h-4 w-4 animate-spin" />}
              {unsaved ? <Trans>Commit and share</Trans> : <Trans>Share</Trans>}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
