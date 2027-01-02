import { useEffect, useRef } from 'react';
import { useNavigation } from 'react-router';
import type { ITask } from '@sdk/entities/task';
import type { IConversation } from '@sdk/entities/conversation';
import { useContext } from '@src/hooks/useContext';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useRouterInFlight } from '@src/navigation/useRouterInFlight';
import { loadProjectById, stampProject } from './apply-project-choice';
import { useProjectMapping } from './useProjectMapping';

/**
 * What happens on its own to a conversation in view, apart from any launch:
 *
 *   1. Auto-apply: the mapping table already maps the sender's project → stamp
 *      the conversation silently. Once per subject.
 *   2. The app's active project changes away from the conversation's own → a
 *      jump to that project's home, never a re-filing. A conversation with no
 *      project is not filed under the one on screen: only its person says which.
 *
 * The subject is the task when present, the conversation otherwise; remote
 * provenance always lives on the conversation.
 */
export function useProjectMappingSync(
  task: ITask | null | undefined,
  conversation: IConversation | null | undefined,
  /** False where no local project can be mapped (the hub page): the mapping is never read. */
  { enabled = true }: { enabled?: boolean } = {},
) {
  const { mapping, loaded: mappingLoaded } = useProjectMapping({ enabled });
  const ctx = useContext();
  const { navigation, currentDock } = useDockNavigation();
  // `currentDock` is derived from the *committed* URL, so it lags during an
  // in-flight navigation; `routerInFlight` is what tells us one is underway.
  // `routerNav.state` only re-runs the effect when the router settles.
  const routerNav = useNavigation();
  const routerInFlight = useRouterInFlight();
  const autoApplyAttemptedRef = useRef<Set<string>>(new Set());
  const jumpAttemptedRef = useRef<Set<string>>(new Set());

  const subjectKey = task?.id || conversation?.id || '';
  const remoteProjectId = conversation?.remote_project_id ?? undefined;

  // Local project this view is filed under, from whichever side carries it
  // (same precedence the page loader uses for ctx.project).
  const existingLocalProjectId = task?.project_id ?? conversation?.project_id ?? null;
  const mappedLocalId = remoteProjectId ? mapping[remoteProjectId] : undefined;

  // Auto-apply: mapping table → silent stamp. Once per subject.
  useEffect(() => {
    if (existingLocalProjectId) return;
    if (!mappingLoaded || !remoteProjectId || !mappedLocalId || !subjectKey) return;
    if (autoApplyAttemptedRef.current.has(subjectKey)) return;
    autoApplyAttemptedRef.current.add(subjectKey);

    void (async () => {
      const project = await loadProjectById(mappedLocalId);
      if (project) await stampProject({ task, conversation }, project);
    })();
  }, [existingLocalProjectId, mappingLoaded, remoteProjectId, mappedLocalId, subjectKey]);

  // The app's project changed while this subject is in view: go to it. Only a *change* from the value first seen
  // counts, never the project that was already active.
  const activeProjectId = ctx.project?.id ?? null;
  const initialActiveRef = useRef<{ subjectKey: string; activeProjectId: string | null } | null>(null);
  useEffect(() => {
    if (!mappingLoaded || !subjectKey) return;
    if (initialActiveRef.current?.subjectKey !== subjectKey) {
      initialActiveRef.current = { subjectKey, activeProjectId };
      return;
    }
    if (initialActiveRef.current.activeProjectId === activeProjectId) return;
    if (!activeProjectId || !existingLocalProjectId || existingLocalProjectId === activeProjectId) return;

    const change = `${subjectKey}:${activeProjectId}`;
    if (jumpAttemptedRef.current.has(change)) return;
    jumpAttemptedRef.current.add(change);

    // Only a person's own switch. When we just navigated into a SHELL (Open Claude Code →
    // /dock/shell/agentic_process-…), the route loader sets ctx.project from process.project_id as a
    // side-effect; bouncing to the project home would override the navigation they just took.
    //
    // The SHELL check alone races: the loader sets ctx.project *during* the transition, while
    // `currentDock` still reflects the OLD (conversation) view. A project change observed while a
    // navigation is in flight is never a user pick — bail until the router settles. React's copy of the
    // router state lags as well (a warm loader on Back), so ask the router itself.
    if (routerInFlight()) return;
    if (DockPointer.isSessionView(currentDock?.viewType)) return;
    navigation.openDock(DockPointer.forProject(activeProjectId));
  }, [mappingLoaded, subjectKey, activeProjectId, existingLocalProjectId, currentDock?.viewType, routerNav.state]);
}
