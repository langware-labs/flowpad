/**
 * What has to be true before an agent can be deployed to the cloud, as data.
 *
 * The membership of this list is not a UI choice — it mirrors the gates the
 * backend actually runs, so a green checklist means the deploy will get past
 * them:
 *
 *   `cloud_deploy.py`     a live hub login                 → "Cloud login required"
 *   `_publish_service.py` project.remote is True           → PROJECT_NOT_PUBLISHED
 *
 * Work not committed or not pushed in a git checkout is no gate: the deploy
 * commits and pushes it as its first step (`commitChanges`).
 *
 * Pure and React-free on purpose: the mapping is the part worth pinning in a
 * test, and it stays pinnable only while it takes plain values in.
 */

/** Gate order. `deployBlocker` walks this, so it defines "the next thing to do". */
export const DEPLOY_STEP_IDS = ['cloud-login', 'project'] as const;
export type DeployStepId = (typeof DEPLOY_STEP_IDS)[number];

/**
 * `done`     — satisfied.
 * `todo`     — unsatisfied, and the user can fix it here.
 * `checking` — no answer has come back.
 */
export type DeployStepState = 'done' | 'todo' | 'checking';

export type DeployReadiness = Record<DeployStepId, DeployStepState>;

export interface DeployReadinessInput {
  /** `useCloudAuthed()` — already a settled boolean, never pending. */
  cloudAuthed: boolean;
  /** `project.remote === true`; `null` = the project hasn't loaded. */
  projectPublished: boolean | null;
}

function fromAnswer(value: boolean | null): DeployStepState {
  if (value === null) return 'checking';
  return value ? 'done' : 'todo';
}

export function deployReadiness(input: DeployReadinessInput): DeployReadiness {
  return {
    'cloud-login': input.cloudAuthed ? 'done' : 'todo',
    project: fromAnswer(input.projectPublished),
  };
}

/**
 * The one step that gets a button: the first that isn't `done`, in gate order.
 *
 * One actionable fix at a time — linking a project before signing in to the
 * cloud is a button that cannot work. `null` when everything is done.
 */
export function deployBlocker(states: DeployReadiness): DeployStepId | null {
  return DEPLOY_STEP_IDS.find((id) => states[id] !== 'done') ?? null;
}

/**
 * Tri-state readiness for the host's Deploy button.
 *
 * `null` — still checking — is NOT `false`: a slow or unanswerable probe must
 * never take away a button that works today. Only a step we positively know is
 * unmet disables Deploy; the backend's refusal stays the backstop.
 */
export function deployReadyState(states: DeployReadiness): boolean | null {
  if (DEPLOY_STEP_IDS.every((id) => states[id] === 'done')) return true;
  if (DEPLOY_STEP_IDS.some((id) => states[id] === 'todo')) return false;
  return null;
}
