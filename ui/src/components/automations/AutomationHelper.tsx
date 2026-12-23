/**
 * The helper docked under a message automation: a chat about the automation that is open, one per automation.
 *
 * It sees the form and it fills the form; the person saves. Both ways go through the session's context data:
 *   page → helper   `setDisplayContext`: the form as it is on screen, written before every send and, while the
 *                   helper works, whenever the form changes (`flow context display`, the skill's `form`)
 *   helper → page   `context_data.automation_form`: the fields the skill's `propose` put there (`newProposal`)
 * The agent's side is the auto-stream-inbox skill, "On the automation page".
 */
import { useLingui } from '@lingui/react/macro';
import { AgenticProcess, ProcessKind, Trigger, TypeId, isWorking, type AutomationForm, type AutomationProposal } from '@sdk';
import { useEntity } from '@sdk/react/hooks';
import { useEffect, useMemo, useRef } from 'react';
import { EntityExecutionPanel } from '@src/components/entity-execution-panel';
import { useProcessesForTarget } from '@src/components/entity-execution-panel/hooks/useProcessesForTarget';
import { useFlowpadAssistantProject } from '@src/components/floating-chat/useFlowpadAssistantProject';
import { MODE_ICONS } from '@src/components/view-mode/mode-vocabulary';
import { useDebounced } from '@src/hooks/useDebounced';
import { mostRecentProcess } from '@src/utils/process-recency';

const VibeIcon = MODE_ICONS.vibe;

/** What the page tells its helper. The skill's `form`, `decide` and `propose` read these names. */
interface AutomationPageState {
  /** null = a new automation, not saved yet. */
  automation: { id: string; name: string } | null;
  on: boolean;
  form: AutomationForm;
  /** Fields of the form that differ from the saved automation. */
  unsaved: string[];
  /** What the form still needs before it can be saved. */
  missing: string[];
  /** The message it was started from. */
  message: string | null;
  /** What the last "Would it catch this?" answered. */
  last_test: { would_catch: boolean; why: string | null } | null;
  /** The version of the helper's last proposal the form already took. */
  took: number;
}

export const automationChatKey = (id: string) => `automation:${id}`;

/** The chat kept for one automation, and what it proposed. */
export function useAutomationChat(chatKey: string, enabled: boolean) {
  const { project, target: assistant } = useFlowpadAssistantProject();
  // A surface of the assistant's project, so these chats stay out of the assistant's own "Recent".
  const target = assistant && enabled ? `${assistant}/automations` : null;
  const { processes } = useProcessesForTarget(target, { processType: ProcessKind.Chat });
  const found = useMemo(
    () => mostRecentProcess(processes.filter((p) => p.context_key === chatKey)),
    [processes, chatKey],
  );
  const typeId = useMemo(() => (found?.id ? new TypeId(AgenticProcess.type, found.id) : null), [found?.id]);
  const { data } = useEntity<AgenticProcess>(typeId, { watch: true });
  const process = (found && data) || found || null;
  const proposal = (process?.context_data?.automation_form ?? null) as AutomationProposal | null;
  return { chatKey, project, target, process, proposal };
}

/** The fields proposed after version `took`; null when there is nothing new. */
export function newProposal(proposal: AutomationProposal | null, took: number): AutomationForm | null {
  const fresh = Object.entries(proposal?.form ?? {}).filter(
    ([field]) => (proposal?.at?.[field as keyof AutomationForm] ?? 0) > took,
  );
  return fresh.length ? (Object.fromEntries(fresh) as AutomationForm) : null;
}

/** The person saved: what was proposed is theirs now, and a new automation's chat becomes the saved one's. */
export async function settleAutomationChat(process: AgenticProcess, triggerId: string): Promise<void> {
  if (Object.keys((process.context_data?.automation_form as AutomationProposal | undefined)?.form ?? {}).length)
    await Trigger.clearProposal(process.id);
  if (process.context_key === automationChatKey(triggerId)) return;
  process.context_key = automationChatKey(triggerId);
  await process.save();
}

export function AutomationHelper({
  chat,
  state,
  onStarted,
}: {
  chat: ReturnType<typeof useAutomationChat>;
  state: AutomationPageState;
  /** The first message made the session. */
  onStarted: () => void;
}) {
  const { t } = useLingui();
  const { project, target, process } = chat;
  const latest = useRef(state);
  latest.current = state;
  // One write at a time: an older state must not land after a newer one.
  const writes = useRef<Promise<unknown>>(Promise.resolve());
  const told = useRef('');
  const tell = async (to: AgenticProcess) => {
    told.current = JSON.stringify(latest.current);
    const next = writes.current.then(() => to.setDisplayContext({ ...latest.current }));
    writes.current = next.catch(() => undefined);
    await next;
  };

  const working = !!process && isWorking(process.status);
  // A working helper is told the form once the person pauses, not on every key.
  const settled = useDebounced(JSON.stringify(state));
  useEffect(() => {
    if (!working || !process || settled === told.current) return;
    void tell(process).catch((e) => console.error('[AutomationHelper] could not tell the form', e));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the state is its JSON
  }, [working, process?.id, settled]);

  const processContext = useMemo(
    () => ({
      instructions:
        'You are the helper docked under one message automation the user has open in Flowpad. Follow the ' +
        'auto-stream-inbox skill, section "On the automation page": read the form with its `form` command before ' +
        'you answer, change it only with `propose`, and leave saving to the user.',
      // The page is what this session shows, so it can speak for itself; the empty form says it is docked at one.
      contextData: { last_shown: { kind: 'dock', view_type: 'automations' }, automation_form: {} },
    }),
    [],
  );

  if (!target) return null;
  return (
    <div className="shrink-0 px-6 pb-4 pt-2">
      <section
        className="overflow-hidden rounded-xl border bg-background focus-within:border-primary"
        aria-label={t`Automate messages like this`}
        data-testid="automation-agent"
      >
        <EntityExecutionPanel
          docked={
            <span title={t`Automate messages like this`}>
              <VibeIcon className="size-4 text-violet-500" aria-hidden />
            </span>
          }
          target={target}
          processType={ProcessKind.Chat}
          contextKey={chat.chatKey}
          processContext={processContext}
          defaultProjectId={project?.id}
          defaultWorkdir={project?.fs_storage_mount_path}
          beforeSend={tell}
          onProcessCreated={onStarted}
          placeholder={
            state.automation
              ? t`Ask about this automation, or say what to change`
              : t`What should happen with messages like this?`
          }
          allowAttachments
          dense
        />
      </section>
    </div>
  );
}
