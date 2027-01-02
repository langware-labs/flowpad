/**
 * ProcessToolbar — the top bar of a running AgenticProcess, the same on every
 * surface, Vibe open or closed: [+ New] [Dismiss] — title [Restart] — [chips] [Fork] | [Vibe] [session actions].
 *
 * Every session action other than Fork lives in the session actions menu
 * (`SessionActionsMenu`). On the terminal surface Restart also shows as a
 * button beside the title, and the menu has a Debug row (CLI flags, gutters,
 * raw-stream viewers) — both are terminal things, absent from the chat.
 * In Vibe the workspace draws this same bar over its session pane (`workspace`).
 *
 * Restart awareness is backend-driven: any worker-relevant change flips
 * `process.restart_required`. On the terminal surface the Restart button
 * glows; elsewhere the session actions button does, since restart lives in
 * its menu there.
 */

import { AgenticProcess, dataManager, Shell } from '@sdk';
import { WorkerStatus } from '@sdk/process/agentic-types.js';
import { InteractiveTabHeader } from './InteractiveTabHeader';
import { CompactIconAction } from '@src/components/entity-actions/CompactIconAction';
import { NewSessionPill } from '@src/components/entity-execution-panel/NewSessionPill';
import { EditableTitle } from '@src/components/organization/budgets/EditableTitle';
import { TooltipProvider } from '@src/components/ui/tooltip';
import { normalizeWorkerType } from '@src/components/workers/worker-types';
import { X } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { useLingui } from '@lingui/react/macro';
import { useSessionSurface } from '@src/contexts/view-mode-context';
import { openNewChatOrExplain } from '@src/navigation/open-new-chat';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import type { DebugControls } from './DebugMenu';
import { ProcessSourceChips } from './ProcessSourceChips';
import { RestartButton } from './RestartButton';
import { SessionAnchor } from './SessionAnchor';
import type { ColVisibility, TraceFilters } from './InteractiveTerminal';
import { EntityNotesBadge } from '@src/components/notes/TabNotes';
import { resolveProcessDisplayName } from '@src/components/terminal/process-display-name';

/** The bar as a Vibe workspace draws it over its session pane. */
export interface WorkspaceBar {
  /** The pane shows the session's terminal (else its chat). */
  terminal: boolean;
  /** New there starts a new build — what Vibe's New always did. */
  onNew: () => void;
  /** A new build is being created; New waits for it. */
  newPending: boolean;
}

interface ProcessToolbarProps {
  process: AgenticProcess;
  traceFilters: TraceFilters;
  onTraceFiltersChange: (f: TraceFilters) => void;
  colVis: ColVisibility;
  onColVisChange: (v: ColVisibility) => void;
  sessionStartTime?: string | null;
  lastMessageTime?: string | null;
  /** Embedded mode: hide nav-out actions (New, Fork, …). */
  embedded?: boolean;
  /** Called when the close button is clicked (only shown when embedded=true). */
  onClose?: () => void;
  /** Shell entity for the PTY viewers and prompt injection. */
  shell?: Shell | null;
  /** Drawn by a Vibe workspace over its session pane; absent on the session's own tab. */
  workspace?: WorkspaceBar | null;
}

export function ProcessToolbar({
  process,
  traceFilters,
  onTraceFiltersChange,
  colVis,
  onColVisChange,
  sessionStartTime,
  lastMessageTime,
  embedded,
  onClose,
  shell,
  workspace,
}: ProcessToolbarProps) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const handleInjectPrompt = useCallback((text: string) => void shell?.sendInput(text + '\r'), [shell]);
  // An embedded terminal is always an xterm, whatever the app's mode says; in a
  // workspace the pane says which one is on screen.
  const tabSurface = useSessionSurface();
  const onTerminalSurface = workspace ? workspace.terminal : tabSurface === 'terminal' || !!embedded;

  // Entities mutate in place. Observe names as well as runtime state so a
  // title arriving after the turn settles still repaints the header.
  // initialFetch=false avoids fetching again while subscribing.
  const snapshot = () =>
    JSON.stringify([
      process.name,
      process.restart_required,
      process.status,
      process.workerStatus,
    ]);
  useSyncExternalStore(
    useCallback((cb) => dataManager.subscribe(process.typeId, cb, false), [process]),
    snapshot,
    snapshot,
  );

  // Console-only warning on API_TIMEOUT; the effect re-runs on status
  // transitions, so this fires once per stall.
  useEffect(() => {
    if (process.workerStatus === WorkerStatus.API_TIMEOUT) {
      console.warn(
        `[ProcessToolbar] SubAgent ${String(process.typeId)} is taking a long time to respond — the Anthropic API may be slow or unresponsive.`,
      );
    }
  }, [process.workerStatus, process.typeId]);

  const processDisplayName = useMemo(() => resolveProcessDisplayName(process), [process.name]);

  // The menu's Debug row — memoized, so the memoized SessionAnchor does not repaint on every render.
  const debug = useMemo<DebugControls | null>(
    () => (onTerminalSurface ? { traceFilters, onTraceFiltersChange, colVis, onColVisChange, shell } : null),
    [onTerminalSurface, traceFilters, onTraceFiltersChange, colVis, onColVisChange, shell],
  );

  // + New: in Vibe a new build (the workspace's own New); on the session's tab a new
  // chat with the same harness, in the Chat | Terminal last picked (`openNewChat`).
  const [startingChat, setStartingChat] = useState(false);
  const startNewChat = () => {
    if (startingChat) return;
    setStartingChat(true);
    void openNewChatOrExplain(navigation, {
      workerType: normalizeWorkerType(process.worker_type),
      projectId: process.project_id ?? undefined,
    }).finally(() => setStartingChat(false));
  };
  const newButton = (
    <span className="me-1 flex items-center gap-1.5">
      <NewSessionPill
        onClick={workspace ? workspace.onNew : startNewChat}
        disabled={workspace ? workspace.newPending : startingChat}
        title={workspace ? t`New build` : t`New chat`}
      />
    </span>
  );

  const restart = onTerminalSurface && <RestartButton process={process} />;

  // The same rename as the tab's: it pins the name and shows on the tab too.
  const renameSession = async (next: string) => {
    try {
      await AgenticProcess.renameById(process.id, next);
      process.markEdit();
    } catch (error) {
      notify.error({ title: t`Could not rename session`, message: errorMessage(error, t`Rename failed.`) });
    }
  };

  // Entity name — centered in the header, truncated before it would reach the
  // buttons on either side. Restart right beside it.
  // A tab note shows here too, beside the name, so it is seen while working in the session.
  const titleSlot = !embedded && (
    <span className="flex min-w-0 items-center gap-1.5">
      <EditableTitle
        name={processDisplayName}
        onRename={renameSession}
        manage
        editIcon
        headingClassName="max-w-[240px] text-xs font-medium text-foreground"
        testIdPrefix="process-header"
      />
      <EntityNotesBadge target={{ typeId: process.typeId, name: processDisplayName }} />
      {restart && <span className="flex shrink-0">{restart}</span>}
    </span>
  );

  // Optional bits (source chips, Close) sit left of the anchor so they never move it.
  const rightSlot = (
    <>
      {!embedded && <ProcessSourceChips process={process} />}
      {embedded && onClose && (
        <CompactIconAction icon={X} testId="process-toolbar-close" label={t`Close terminal`} onClick={onClose} />
      )}
      <SessionAnchor
        process={process}
        embedded={embedded}
        workspace={!!workspace}
        sessionStartTime={sessionStartTime}
        lastMessageTime={lastMessageTime}
        // A workspace's chat pane has no terminal to type into: the session's own queue takes it.
        onInjectPrompt={workspace && !onTerminalSurface ? undefined : handleInjectPrompt}
        glowOnRestart={!onTerminalSurface}
        debug={debug}
      />
    </>
  );

  return (
    <TooltipProvider delayDuration={300}>
      {/* An embedded terminal has no title, so its Restart keeps the left corner. */}
      <InteractiveTabHeader leading={embedded ? restart : newButton} title={titleSlot} right={rightSlot} />
    </TooltipProvider>
  );
}
