import { useEffect, useRef } from 'react';
import { useNavigation } from 'react-router';
import type { ITask } from '@sdk/entities/task';
import type { IConversation } from '@sdk/entities/conversation';
import { useContext } from '@src/hooks/useContext';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useRouterInFlight } from '@src/navigation/useRouterInFlight';
import { loadProjectById, persistRemoteToLocalMapping, stampProject } from './apply-project-choice';
import { useProjectMapping } from './useProjectMapping';

/**
 * Keeps a conversation in view filed under the right local project WITHOUT
 * being asked — the two things that happen on their own, apart from any launch:
 *
 *   1. Auto-apply: the mapping table already maps the sender's project → stamp
 *      the conversation silently. Once per subject.
 *   2. The app's active project changes while the conversation is in view →
 *      a first-time map is saved (remote conversations only); a change away
 *      from an existing project is a jump to that project's home, never a
 *      re-filing.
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
  const autoMapAttemptedRef = useRef<Set<string>>(new Set());

  const subjectKey = task?.id || conversation?.id || '';
  const remoteProjectId = conversation?.remote_project_id ?? undefined;

  // Local project this view is filed under, from whichever side carries it
  // (same precedence the page loader uses for ctx.project).
  const existingLocalProjectId = task?.project_id ?? conversation?.project_id ?? null;
  const mappedLocalId = remoteProjectId ? mapping[remoteProjectId] : undefined;

  // Snapshot at call time — accurate even when the conv mirror isn't in sync
  // with task.project_id, because we read whichever side carries it.
  const isRemapTo = (newId: string | null | undefined) =>
    !!existingLocalProjectId && existingLocalProjectId !== (newId ?? null);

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

  // Auto-persist: ctx.project change while this subject is in view → write
  // mapping table (if remote), stamp subject, navigate on remap. We only react
  // to a *change* from the value captured at first observation — the footer's
  // pre-existing default project must not be auto-adopted as a mapping for an
  // unrelated remote conversation.
  const activeProjectId = ctx.project?.id ?? null;
  const initialActiveRef = useRef<{ subjectKey: string; activeProjectId: string | null } | null>(null);
  useEffect(() => {
    if (!mappingLoaded || !subjectKey) return;

    // Capture the initial activeProjectId before any remote/remap guards —
    // otherwise an early-return on a fresh-and-local conversation would skip
    // the capture and the *next* pick would be (incorrectly) treated as the
    // initial observation rather than a change.
    if (initialActiveRef.current?.subjectKey !== subjectKey) {
      initialActiveRef.current = { subjectKey, activeProjectId };
      return;
    }
    if (initialActiveRef.current.activeProjectId === activeProjectId) return;
    if (!activeProjectId) return;

    // Now decide whether this change matters. A change matters when the
    // subject either has remote provenance (mapping-table write) or already
    // had a local project (navigate-on-remap). Otherwise the conv is
    // fresh-and-local — leave claim-on-context-change to the explicit
    // creation flow.
    if (!remoteProjectId && !isRemapTo(activeProjectId)) return;

    const dedupeKey = `${subjectKey}:${remoteProjectId ?? ''}:${activeProjectId}`;
    if (autoMapAttemptedRef.current.has(dedupeKey)) return;
    autoMapAttemptedRef.current.add(dedupeKey);

    // Remap = navigate only. The conversation keeps its existing project; the
    // user is using the picker as a shortcut to jump to a different project,
    // not to re-file this conversation. Skip stamping + skip mapping-table
    // write for the same reason — a mapping-table edit would re-route the
    // *next* incoming message from the same remote sender, which the user
    // hasn't asked for.
    if (isRemapTo(activeProjectId)) {
      // But only treat it as a user-driven remap when the user is *actually
      // looking at a project view*. When we just navigated into a SHELL
      // (Open Claude Code → /dock/shell/agentic_process-…), the route loader
      // sets ctx.project from process.project_id as a side-effect — not a
      // user pick. Bouncing them to the project home would override the
      // navigation they just took.
      //
      // The SHELL check alone races: the loader sets ctx.project *during* the
      // transition, while `currentDock` still reflects the OLD (conversation)
      // view, so the guard misses and we wrongly bounce to the project. A
      // project change observed while a navigation is in flight is never a
      // user pick — bail until the router settles. React's copy of the router
      // state lags as well (a warm loader on Back), so ask the router itself.
      if (routerInFlight()) return;
      if (DockPointer.isSessionView(currentDock?.viewType)) return;
      navigation.openDock(DockPointer.forProject(activeProjectId));
      return;
    }

    // First-time map (subject was unmapped): stamp it + write mapping table.
    void (async () => {
      const project = await loadProjectById(activeProjectId);
      if (!project) return;
      if (!(await stampProject({ task, conversation }, project))) return;
      await persistRemoteToLocalMapping(remoteProjectId, project.id);
    })();
  }, [
    mappingLoaded,
    remoteProjectId,
    subjectKey,
    activeProjectId,
    existingLocalProjectId,
    mapping,
    currentDock?.viewType,
    routerNav.state,
  ]);
}
