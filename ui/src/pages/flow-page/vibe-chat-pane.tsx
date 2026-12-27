import { EntityExecutionPanel } from '@src/components/entity-execution-panel';
import { SettingsCheckbox } from '@src/components/entity-execution-panel/ExecutionSettingsPopover';
import { QuickPromptsMenu } from '@src/components/notes/QuickPromptsMenu';
import { SessionRunsAsSwitch } from '@src/components/terminal/interactive-terminal/SessionRunsAsSwitch';
import { useVibeSwitch } from '@src/components/view-mode/use-vibe-switch';
import { startAgentSession } from '@src/components/agents/use-agent-launcher';
import { useLaunchingAgent, useVibeOnlyAgent } from '@src/hooks/use-launching-agent';
import {
  continueVibeSessionForProject,
  createVibeProcessForProject,
  embedVibeSubagent,
} from './use-start-vibe-session';
import { chatTargetForProject } from '@src/lib/chat-target';
import { useAgentContext } from '@src/contexts/agent-context';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications/notify';
import { SessionModelSelect } from './session-model-select';
import { VibeWorkerSelect } from './vibe-worker-select';
import { VibeDocChip } from './vibe-doc-chip';
import { normalizeWorkerType, type WorkerType } from '@src/components/workers/worker-types';
import { useDefaultWorkerType } from '@src/contexts/HarnessCapabilitiesContext';
import { AgenticProcess, HarnessField, ProcessKind, toplog } from '@sdk';
import { claimTabSwitchReady, sinceTabSwitch } from '@src/navigation/tab-switch-state';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import type { AssetWorkContext } from './asset-work-context';
import { useKeyedAssetPromptContext } from './asset-work-context';
import { VibeWorkerSwitchDialog, type VibeWorkerSwitchIntent } from './VibeWorkerSwitchDialog';

interface VibeChatPaneProps {
  process: AgenticProcess | null;
  workContext?: AssetWorkContext | null;
  /**
   * The session bar's New is creating a build right now (`useNewBuild`): the
   * composer is held shut until the new process lands, so nothing typed goes
   * into the previous chat (FLOWPAD-2045).
   */
  newSessionPending?: boolean;
}

/** The way out of Vibe for a session whose bar draws no Vibe switch (a vibe-only agent's). */
function VibeModeSetting({ processId }: { processId: string }) {
  const { t } = useLingui();
  const { inVibe, toggle } = useVibeSwitch({ processId }, { workspace: true });
  return (
    <SettingsCheckbox label={t`Vibe mode`} checked={inVibe} onChange={toggle} testId="execution-settings-vibe-mode" />
  );
}

/** Process-bound chat shared by the process Display and asset-child shells. */
export function VibeChatPane({ process, workContext = null, newSessionPending = false }: VibeChatPaneProps) {
  const { t } = useLingui();
  const { project } = useAgentContext();
  const { navigation } = useDockNavigation();
  const defaultWorkerType = useDefaultWorkerType();
  const { promptContext, consume } = useKeyedAssetPromptContext(workContext);
  // A vibe-only agent's session has no tabs and no surface switch: New / Recent
  // replace this session in place instead of opening a tab beside it.
  const vibeOnlyAgent = useVibeOnlyAgent(process?.id);
  // Another worker is still this agent: the chat it moves to is opened as the agent too.
  const launchingAgent = useLaunchingAgent(process);
  const workerEnforced = !!launchingAgent?.worker_type && !!launchingAgent.enforced?.includes(HarnessField.Worker);
  const [pendingWorkerSwitch, setPendingWorkerSwitch] = useState<{
    workerType: WorkerType;
    sourceProcess: AgenticProcess;
    projectId: string | null;
    workdir: string | null | undefined;
    /** The chat never ran a turn — nothing to carry over, so no question to ask. */
    empty: boolean;
  } | null>(null);
  const [workerSwitchIntent, setWorkerSwitchIntent] = useState<VibeWorkerSwitchIntent | null>(null);

  // The bar's New blanks this chat at once, for instant feedback while the real
  // process spins up; the effective reset once it lands is `initialProcessId`
  // changing underneath, same as picking a session from history.
  // Only when New turns on under this chat: a pane that first mounts while New is
  // still pending (New pressed on the terminal pane) is already the NEW session,
  // and blanking it would make the first send create yet another one.
  const blankChat = useRef<(() => void) | null>(null);
  const wasPending = useRef(newSessionPending);
  useEffect(() => {
    if (newSessionPending && !wasPending.current) blankChat.current?.();
    wasPending.current = newSessionPending;
  }, [newSessionPending]);

  // `tab_switch` ready point for the vibe workspace chat: the process history is
  // in the stream (EntityExecutionPanel hydrates the same idempotent load) and
  // the next frame paints it. Once per process this pane is bound to — a switch
  // between the workspace's child tabs keeps the pane and only repaints the
  // Display, which the `painted` line covers.
  useEffect(() => {
    if (!process || !toplog.isOn('tab_switch')) return;
    const started = performance.now();
    void process.loadHistory().then(() => {
      if (!process.historyLoaded) return; // useHistoryLoadAlert logs the failure
      requestAnimationFrame(() => {
        if (!claimTabSwitchReady()) return;
        toplog.log(
          'tab_switch',
          `ready ${sinceTabSwitch()} kind=vibe mode=cold proc=${process.id.slice(0, 8)} history_ms=${Math.round(performance.now() - started)}`,
        );
      });
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per bound process, not per entity instance
  }, [process?.id]);

  // The vibe composer is the PROJECT's build surface, so its target is the
  // project's chat target — the one key `openNewChat` and
  // `createVibeProcessForProject` both stamp (see `chatTargetForProject`).
  //
  // Deliberately NOT read off the open process. A session minted by a task
  // runner carries THAT runner's subject entity as its target — a diagnosis
  // terminal is keyed to its FlowpadDiagnosis so a second "Open in terminal"
  // click reconnects instead of spawning a duplicate. Inheriting it pointed the
  // composer at an entity owning no builds, which disabled "Recent" outright,
  // and would have stamped the same wrong target on the next chat created here.
  //
  // The process's own target survives only as a project-less fallback, for the
  // "Recent" list and a new chat; a chat with neither can still be talked to.
  const chatProjectId = project?.id ?? process?.project_id ?? null;
  const chatTarget = !process
    ? null
    : chatProjectId
      ? chatTargetForProject(chatProjectId)
      : (process.target_typeid_str ?? null);

  const handleActiveWorkerChange = useCallback(
    ({
      workerType,
      activeProcess,
      projectId,
      workdir,
    }: {
      workerType: WorkerType;
      activeProcess: AgenticProcess;
      projectId: string | null;
      workdir: string | null | undefined;
    }) => {
      setPendingWorkerSwitch({
        workerType,
        sourceProcess: activeProcess,
        projectId,
        workdir,
        empty: !activeProcess.session_id,
      });
    },
    [],
  );

  const runWorkerSwitch = useCallback(
    async (intent: VibeWorkerSwitchIntent, requested?: typeof pendingWorkerSwitch) => {
      const pending = requested ?? pendingWorkerSwitch;
      if (!pending || !pending.projectId || workerSwitchIntent) return;
      setWorkerSwitchIntent(intent);
      const options = {
        projectId: pending.projectId,
        workdir: pending.workdir ?? undefined,
        navigation,
        workerType: pending.workerType,
        targetVfsPath: pending.sourceProcess.target_typeid_str ?? undefined,
      };
      try {
        if (launchingAgent) {
          const goingOn = intent === 'continue';
          const message = goingOn ? await pending.sourceProcess.continuationPrompt() : null;
          const processId = await startAgentSession(launchingAgent, pending.projectId, {
            workerType: pending.workerType,
            autoPrompt: !goingOn,
          });
          await navigation.enterVibe({ processId });
          if (message) {
            const moved = await AgenticProcess.getById<AgenticProcess>(processId);
            moved?.prompt(message).catch((e) => console.error('[Vibe] prompt failed', e));
          }
        } else if (intent === 'continue') {
          await continueVibeSessionForProject({
            ...options,
            sourceProcess: pending.sourceProcess,
          });
        } else {
          await createVibeProcessForProject(options);
        }
        setPendingWorkerSwitch(null);
      } catch (error) {
        console.error('[Vibe] Failed to switch worker:', error);
        notify.error({ title: t`Could not start`, message: t`Failed to start the build session.` });
        // An empty chat switches without asking: left pending, it would be tried again and again.
        if (pending.empty) setPendingWorkerSwitch(null);
      } finally {
        setWorkerSwitchIntent(null);
      }
    },
    [launchingAgent, navigation, pendingWorkerSwitch, t, workerSwitchIntent],
  );

  // An empty chat has no conversation to continue, so "Continue this conversation"
  // was a question with one real answer: start the new worker's chat directly.
  useEffect(() => {
    if (pendingWorkerSwitch?.empty) void runWorkerSwitch('new', pendingWorkerSwitch);
  }, [pendingWorkerSwitch, runWorkerSwitch]);

  return (
    <>
      <EntityExecutionPanel
        target={chatTarget}
        processType={ProcessKind.Chat}
        linkSurface="vibe"
        showAgentSetting
        settingsActions={vibeOnlyAgent && process ? <VibeModeSetting processId={process.id} /> : null}
        className="h-full border-e border-border"
        dense
        allowAttachments
        composerDisabled={newSessionPending}
        // New is the session bar's, over this pane (one affordance, not two): the function
        // form hides the panel's own new-session button, renders nothing, and hands over
        // the panel's reset for that New to blank the chat with.
        leadingSlot={({ startNewSession }) => {
          blankChat.current = startNewSession;
          return null;
        }}
        emptyStateText={t`What do you want to work on`}
        historyLabel={t`Build history`}
        historyTriggerLabel={t`Recent`}
        historyOnLeft
        // "Recent" lists the PROJECT's conversational sessions, not just those
        // sharing this panel's target — so a session opened from a diagnosis or
        // a transcript is reachable from the build composer it belongs to.
        historyProjectId={chatProjectId}
        afterHistorySlot={<VibeDocChip process={process} />}
        pastSessionsLabel={t`Past builds`}
        noPastSessionsLabel={t`No past builds`}
        defaultProjectId={project?.id ?? null}
        defaultWorkdir={project?.fs_storage_mount_path ?? null}
        defaultWorkerType={defaultWorkerType}
        composerTrailingSlot={({ process: active, send, lastPrompt }) => (
          <>
            {/* No worker dot: a chat has a worker only during a turn, and its status is right here. */}
            <QuickPromptsMenu projectId={active.project_id} lastPromptText={lastPrompt} onSend={send} />
            <SessionRunsAsSwitch process={active} />
          </>
        )}
        modelSelectSlot={({ value, disabled, onChange, activeProcess }) => (
          <SessionModelSelect
            value={value}
            onChange={onChange}
            disabled={disabled}
            activeProcess={activeProcess}
            workerType={defaultWorkerType}
          />
        )}
        workerSelectSlot={({ value, disabled, onChange }) => (
          <VibeWorkerSelect
            value={normalizeWorkerType(value)}
            onChange={(next) => onChange(next)}
            disabled={disabled || !project?.id}
            setByAgent={workerEnforced}
          />
        )}
        onActiveWorkerChange={workerEnforced ? undefined : handleActiveWorkerChange}
        initialProcessId={process?.id ?? null}
        promptContext={promptContext ? { label: t`Working on ${promptContext.label}`, text: promptContext.text } : null}
        onPromptContextConsumed={promptContext ? () => consume(promptContext.key) : undefined}
        // History resumes the saved layout and position. Only New creates a Vibe tab beside this one.
        onProcessSelected={(processId) => void navigation.openShellProcess(processId)}
        onProcessCreated={async (newProcess) => {
          await newProcess.enableAssistant();
          await embedVibeSubagent(newProcess);
          if (vibeOnlyAgent) void navigation.enterVibe({ processId: newProcess.id });
          else void navigation.openVibeTabBeside(newProcess.id);
        }}
      />
      <VibeWorkerSwitchDialog
        open={!!pendingWorkerSwitch && !pendingWorkerSwitch.empty}
        workerType={pendingWorkerSwitch?.workerType ?? defaultWorkerType}
        inFlight={workerSwitchIntent}
        onStartNew={() => void runWorkerSwitch('new')}
        onContinue={() => void runWorkerSwitch('continue')}
        onCancel={() => {
          if (!workerSwitchIntent) setPendingWorkerSwitch(null);
        }}
      />
    </>
  );
}
