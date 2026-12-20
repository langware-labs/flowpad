/**
 * The deploy-readiness state machine — `deploy-readiness.ts`.
 *
 * What is pinned here is the MAPPING, not the rendering: which answer makes
 * which row done, which row is the one actionable blocker, and when the host
 * may disable Deploy. A deploy publishes the agent into its project's
 * hub-hosted repository, and commits and pushes a git checkout itself, so the
 * only gates are a cloud login and a linked project.
 */
import { describe, expect, it } from 'vitest';

import {
  DEPLOY_STEP_IDS,
  deployBlocker,
  deployReadiness,
  deployReadyState,
  type DeployReadinessInput,
} from '@src/components/assets/editor/agent-profile/deploy-readiness';

/** Everything satisfied. */
const ALL_GOOD: DeployReadinessInput = {
  cloudAuthed: true,
  projectPublished: true,
};

describe('deployReadiness', () => {
  it('has exactly the cloud-login and project rows — no git or GitHub gates', () => {
    expect([...DEPLOY_STEP_IDS]).toEqual(['cloud-login', 'project']);
  });

  it('marks every step done when all gates are satisfied', () => {
    const states = deployReadiness(ALL_GOOD);

    for (const id of DEPLOY_STEP_IDS) expect(states[id]).toBe('done');
    expect(deployBlocker(states)).toBeNull();
    expect(deployReadyState(states)).toBe(true);
  });

  it('reports an unmet gate as todo, and a known unmet gate disables Deploy', () => {
    const noLogin = deployReadiness({ ...ALL_GOOD, cloudAuthed: false });
    const notLinked = deployReadiness({ ...ALL_GOOD, projectPublished: false });

    expect(noLogin['cloud-login']).toBe('todo');
    expect(notLinked.project).toBe('todo');
    expect(deployReadyState(noLogin)).toBe(false);
    expect(deployReadyState(notLinked)).toBe(false);
  });

  it('treats a project that has not loaded as checking, and never as ready or not-ready', () => {
    const states = deployReadiness({ ...ALL_GOOD, projectPublished: null });

    expect(states.project).toBe('checking');
    expect(deployReadyState(states)).toBeNull();
  });

  it('offers only the first unmet gate, in gate order', () => {
    const states = deployReadiness({ cloudAuthed: false, projectPublished: false });

    expect(deployBlocker(states)).toBe('cloud-login');
    expect(deployBlocker(deployReadiness({ ...ALL_GOOD, projectPublished: false }))).toBe('project');
  });
});
