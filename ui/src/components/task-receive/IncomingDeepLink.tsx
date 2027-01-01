import { canSetUpProjects, dataContext, isCompleteGitOrigin, isTypeId, Project, TypeId } from '@sdk';
import { isGitOrigin, type ProjectOrigin, projectOriginOf } from '@sdk/models/FSOrigin';
import { t } from '@lingui/core/macro';
import { useAuth } from '@sdk/react/hooks';
import { DockPointer, STATE_KEY_PARAM } from '@src/navigation/DockPointer';
import { buildDockPointer } from '@src/navigation/entity-pointer';
import { consumeInboundParams, DeepLinkAction, inboundParams } from '@src/navigation/inbound-link';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications/notify';
import { withHomePage } from '@src/project-home-page/home-page-state';
import { isSetupDeclined, useIncomingProjectStore } from '@src/store/use-incoming-project-store';
import { useIncomingTaskStore } from '@src/store/use-incoming-task-store';
import { useEffect, useRef, useState } from 'react';
import { LinkAllowDialog } from '@src/components/page-allow/LinkAllowDialog';
import { linkDoes, linkVouchedFor } from '@src/components/page-allow/link-consent';
import { IncomingProjectDialog } from './IncomingProjectDialog';
import { IncomingTaskDialog } from './IncomingTaskDialog';
import { LaunchDialog } from './LaunchDialog';
import { bringSharedAsset, useOfferSharedProjectSetUpOnOpen } from './use-shared-project-set-up';
import { LAUNCH_ACTION, LAUNCH_PARAMS, launchPlanFromParams } from '@src/pages/entry/launch-plan';
import { closeLaunch, openLaunch, useLaunchStore } from './launch-store';

/**
 * The `?action=open&…` deep-link handler — "someone sent you here to open X".
 *
 * Mounted ONCE at app level rather than inside a home page: the app has more
 * than one home (the standard landing and the vibe new-chat), a box opens on
 * whichever the user's view mode selects, and a handler that lives in only one
 * of them is dead on the other. That is exactly how a `/launch?repo=` sandbox
 * came up with no project: the box landed on the vibe home and the clone params
 * were dropped unread.
 *
 * Params (all optional except `action`): `setup_git=1` + `git_origin` → clone
 * that repo into a fresh, indexed Project — or, with `project_id` (a shared hub
 * project this box already holds as a file-less row), materialize THAT row in
 * place so both ends keep one id; `git_origin` + `task_id` → the task
 * pull/clone flow; `conversation_id` → open that conversation; `task_id` alone
 * → the tasks dock. From the desktop's `project/<id>/open` (which hydrates
 * the project first): `project_id` alone → it is installed here, open it;
 * `project_error=unavailable|unreachable` → say which, open nothing. `opens`
 * (with `project_id`) → what was shared is that asset of it, an agent: open it there.
 */
/** The whole inbound payload — read together, scrubbed together, so no key can
 *  be left behind to replay on the next refresh. */
const DEEP_LINK_PARAMS = [
  'action',
  'fm',
  'conversation_id',
  'task_id',
  'setup_git',
  'project_id',
  'project_error',
  'opens',
  'title',
  'sender_name',
  'git_origin',
  STATE_KEY_PARAM,
] as const;

/** True the first time this tab sees `projectId`'s set-up link, so the hop
 *  through `project/<id>/open` happens at most once and can never loop. */
function claimHydrateHop(projectId: string): boolean {
  const key = `flowpad:deep-link-hydrated:${projectId}`;
  try {
    if (window.sessionStorage.getItem(key)) return false;
    window.sessionStorage.setItem(key, '1');
    return true;
  } catch {
    return false;
  }
}

/** Is the project with this id already a checked-out row on this machine? */
async function checkedOutHere(projectId: string | undefined): Promise<boolean> {
  if (!projectId) return false;
  try {
    const project = await Project.getById<Project>(projectId);
    return !!project?.fs_storage_mount_path;
  } catch {
    return false;
  }
}

/**
 * A project shared while this desktop had no FlowPad (or was signed out) reaches
 * no push and no deep link. So once a session is signed in, ask the backend for
 * the hub projects it has never seen (in the background: nothing at startup waits
 * on the hub) and say so in a toast — never a dialog out of the blue. The project
 * itself shows in the project list with a "new" chip; its set-up opens from there.
 */
function useAnnounceNewCloudProjects() {
  const { cloudUser } = useAuth();
  // Never on the hub (no disk) or an agent box (nobody there).
  const canSetUp = canSetUpProjects(dataContext.caps);
  const sweptFor = useRef<string | null>(null);

  const userId = cloudUser?.id ?? null;
  useEffect(() => {
    if (!userId || !canSetUp || sweptFor.current === userId) return;
    sweptFor.current = userId;
    void Project.newFromHub()
      .then(async (links) => {
        for (const link of links) {
          if (isSetupDeclined(link.project_id) || (await checkedOutHere(link.project_id))) continue;
          const name = link.title || t`a project`;
          notify.info({
            id: `shared-project-arrived:${link.project_id}`,
            title: link.sender_name ? t`${link.sender_name} shared ${name} with you` : t`${name} was shared with you`,
            message: t`It's in your projects list, marked new.`,
          });
        }
      })
      .catch(() => {
        /* the hub is unreachable — the next sign-in or start asks again */
      });
  }, [userId, canSetUp]);
}

export function IncomingDeepLink() {
  const { navigation } = useDockNavigation();
  const { pendingTask, setPendingTask } = useIncomingTaskStore();
  const { pendingProject, setPendingProject } = useIncomingProjectStore();
  const launchPlan = useLaunchStore((state) => state.payload);
  useAnnounceNewCloudProjects();
  useOfferSharedProjectSetUpOnOpen();

  // A link that would start something, from outside Flowpad, waits here for the user's yes.
  const [asked, setAsked] = useState<{ params: URLSearchParams; does: 'launch' | 'clone' } | null>(null);

  // A navigation this link asked for: it does not get the app's page key, so a page it names still asks first.
  const openFromLink = (dock: DockPointer) => navigation.openDock(dock, undefined, { fromOutside: true });

  const handleLink = (params: URLSearchParams) => {
    // A launch link (`/launch` on the hub → this machine): its SETUP stage, one handler for
    // the desktop and a cloud box alike. A malformed one is scrubbed and dropped.
    if (params.get('action') === LAUNCH_ACTION) {
      const plan = launchPlanFromParams(params);
      consumeInboundParams(LAUNCH_PARAMS);
      if (plan) openLaunch(plan);
      else notify.error({ title: t`Couldn't launch`, message: t`That launch link is incomplete.`, forceToast: true });
      return;
    }
    if (params.get('action') !== DeepLinkAction.OPEN) return;
    const fmId = params.get('fm') || '';
    const convId = params.get('conversation_id') || '';
    const taskId = params.get('task_id') || '';
    const isGitSetup = params.get('setup_git') === '1';
    const projectId = params.get('project_id') || undefined;
    const projectError = params.get('project_error');
    const opensParam = params.get('opens');
    const opens = opensParam && isTypeId(opensParam) ? new TypeId(opensParam) : undefined;
    const title = params.get('title') || 'Shared';
    const senderName = params.get('sender_name') || undefined;
    const gitOriginParam = params.get('git_origin');
    let gitOrigin: ProjectOrigin | null = null;
    if (gitOriginParam) {
      try {
        // A project's origin is its repo root (empty rel_path) or its hub-hosted
        // copy; the task branch below still requires a git asset position.
        gitOrigin = projectOriginOf({ git_origin: JSON.parse(gitOriginParam) });
      } catch {
        gitOrigin = null;
      }
    }

    // Scrub the whole payload so refreshing cannot re-trigger the action.
    consumeInboundParams(DEEP_LINK_PARAMS);

    // Git setup: "X shared a project with you" — clone the repo into a fresh,
    // indexed Project on THIS box. Checked before the task branch because a
    // git-setup link also carries a git_origin (but no task_id).
    if (isGitSetup && gitOrigin) {
      if (isSetupDeclined(projectId)) return;
      const pending = { gitOrigin, projectName: title, senderName, projectId, opens };
      if (projectId && claimHydrateHop(projectId)) {
        // Backward compatibility (FLOWPAD-2199; remove in FLOWPAD-2200): the hub's
        // email link may name a project this box holds no row for. With no row,
        // hop through `project/<id>/open`, which mirrors it from the hub and
        // redirects back here — with the same set-up, or a `project_error`.
        void Project.getById(projectId)
          .catch(() => null)
          .then((row) =>
            row
              ? setPendingProject(pending)
              : window.location.assign(`/api/v1/graph/project/${encodeURIComponent(projectId)}/open`),
          );
      } else {
        setPendingProject(pending);
      }
      return;
    }

    // A shared project the desktop's `project/<id>/open` already resolved: it
    // either failed on the hub (say which — a refusal is final, an outage is
    // worth retrying) or is installed here, in which case there is nothing to
    // set up and the link just opens it. The failure notice is the only answer
    // to the link the person just clicked, so it shows in every view mode
    // (`forceToast`) and stays open until they dismiss it.
    if (projectId && projectError === 'unavailable') {
      notify.error({
        title: t`Couldn't open the project`,
        message: t`That project is no longer available.`,
        forceToast: true,
      });
      return;
    }
    const couldNotLoad = (error?: unknown) =>
      notify.warning({
        title: t`Couldn't open the project`,
        message: errorMessage(error, t`Couldn't reach FlowPad to load this project. Open the link again to retry.`),
        forceToast: true,
        durationMs: null,
      });
    if (projectId && projectError) {
      couldNotLoad();
      return;
    }
    if (projectId && !isGitSetup) {
      const open = () =>
        openFromLink((opens && buildDockPointer(opens, undefined)) ?? withHomePage(DockPointer.forProject(projectId)));
      if (opens) void bringSharedAsset(projectId, opens).then(open, couldNotLoad);
      else open();
      return;
    }

    if (gitOrigin && taskId && isGitOrigin(gitOrigin) && isCompleteGitOrigin(gitOrigin)) {
      setPendingTask({ taskId, taskTitle: title, senderName: senderName ?? t`Someone`, gitOrigin });
      return;
    }

    if (convId) {
      openFromLink(DockPointer.forConversation(convId));
      return;
    }

    // Last resort: no convId in the deep link. If we have a taskId, open the
    // tasks dock; otherwise stay put. `fmId` is unused here but kept in the URL
    // params for diagnostics / future fallback.
    void fmId;
    if (taskId) {
      openFromLink(DockPointer.fromUrl('tasks', taskId));
    }
  };

  useEffect(() => {
    const params = inboundParams();
    const does = linkDoes(params);
    if (!does) {
      handleLink(params);
      return;
    }
    // Something would start: only a link the local server vouches for (it carries a key it minted) runs;
    // one from outside asks first.
    let live = true;
    void linkVouchedFor(params).then((vouched) => {
      if (!live) return;
      if (vouched) handleLink(params);
      else setAsked({ params, does });
    });
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <>
      {launchPlan && <LaunchDialog plan={launchPlan} onClose={closeLaunch} />}

      {asked && (
        <LinkAllowDialog
          does={asked.does}
          onAllow={() => {
            const { params } = asked;
            setAsked(null);
            handleLink(params);
          }}
          onDeny={() => {
            setAsked(null);
            consumeInboundParams([...DEEP_LINK_PARAMS, ...LAUNCH_PARAMS]);
          }}
        />
      )}

      {/* Incoming task dialog — pull/clone flow for shared tasks */}
      {pendingTask && (
        <IncomingTaskDialog
          open={!!pendingTask}
          taskId={pendingTask.taskId}
          taskTitle={pendingTask.taskTitle}
          senderName={pendingTask.senderName}
          gitOrigin={pendingTask.gitOrigin}
          onClose={() => setPendingTask(null)}
        />
      )}

      {/* Incoming project dialog — clone a shared/linked repo into a Project */}
      {pendingProject && (
        <IncomingProjectDialog
          open={!!pendingProject}
          gitOrigin={pendingProject.gitOrigin}
          projectName={pendingProject.projectName}
          senderName={pendingProject.senderName}
          projectId={pendingProject.projectId}
          nameTaken={pendingProject.nameTaken}
          opens={pendingProject.opens}
          onClose={() => setPendingProject(null)}
        />
      )}
    </>
  );
}
