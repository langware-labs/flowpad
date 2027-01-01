import { ProcessKind, type AgenticProcess, type MessageAttachment } from '@sdk';
import { useLingui } from '@lingui/react/macro';
import { Play } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { prepareAgentSession } from '@src/components/agents/use-agent-launcher';
import { Button } from '@src/components/ui/button';
import { startContextWorker } from '@src/components/workers/context-worker';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';
import { StartingFor } from '@src/pages/hub-home/PhoneMachineCard';
import { homeMachineUrl } from '@src/pages/hub-home/use-open-machine';
import { buildSkillTestPrompt } from './test-prompt';

/**
 * Run a received skill: a Vibe session in the project it was installed in, else its conversation's, else the one the
 * person picks. The skill is installed there first and named in the prompt: the worker finds a skill by its name in
 * `<project>/.claude/skills/`. In Vibe, its questions show as a form on the display, and its report beside the chat.
 */
export function useRunReceivedSkill(): (attachment: MessageAttachment, userPrompt?: string | null) => Promise<void> {
  const { navigation } = useDockNavigation();
  const { t } = useLingui();
  const running = useRef(false);

  return useCallback(
    async (attachment, userPrompt) => {
      if (running.current) return;
      running.current = true;
      let process: AgenticProcess | null = null;
      try {
        if (!attachment.name) throw new Error('skill has no name to run');
        const started = await startContextWorker(attachment.typeId, {
          kind: ProcessKind.Chat,
          pty_mode: false,
          fresh: true,
          canSkip: false, // a skill is installed in a project
        });
        if (!started) return;
        process = await prepareAgentSession(started.process_id);
        if (!process?.project_id) throw new Error('the session has no project');
        if (!attachment.installed) await attachment.install('project', process.project_id);
        void navigation.enterVibe({ processId: process.id });
        void process
          .prompt(buildSkillTestPrompt(attachment.name, userPrompt))
          .catch((error) => console.error('[skill-run] prompt failed', error));
      } catch (error) {
        console.error('[skill-run] failed to start run session', error);
        void process?.delete().catch(() => {}); // it never opened
        notify.error({ title: t`Could not start`, message: t`Failed to start the skill run session.` });
      } finally {
        running.current = false;
      }
    },
    [navigation, t],
  );
}

/**
 * "Run skill" on the cloud, where nothing runs: opens the person's home machine on this same conversation, in this
 * tab, once it is up. Beside it: that the machine is starting, or that it could not.
 */
export function RunSkillOnHomeMachine({ conversationId }: { conversationId: string }) {
  const { t } = useLingui();
  const [since, setSince] = useState<number | null>(null);
  const [failed, setFailed] = useState(false);
  const here = useRef(true);
  useEffect(() => {
    here.current = true;
    return () => {
      here.current = false;
    };
  }, []);
  const start = () => {
    setSince(Date.now());
    setFailed(false);
    homeMachineUrl(DockPointer.forConversation(conversationId).toUrl())
      .then((url) => {
        if (here.current) window.location.assign(url);
      })
      .catch((error: unknown) => {
        console.error('[skill-run] the home machine did not open', error);
        if (!here.current) return;
        setSince(null);
        setFailed(true);
      });
  };
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button size="sm" onClick={start} disabled={since !== null} data-testid="skill-run-home-machine">
        <Play aria-hidden />
        {t`Run skill`}
      </Button>
      {(since !== null || failed) && (
        <span className="text-xs text-muted-foreground" role="status">
          {since !== null ? (
            <>
              {t`Home machine`} · <StartingFor since={since} />
            </>
          ) : (
            t`Your home machine could not start. Run the skill again to retry.`
          )}
        </span>
      )}
    </div>
  );
}
