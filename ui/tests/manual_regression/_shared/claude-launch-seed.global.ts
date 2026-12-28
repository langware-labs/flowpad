/**
 * Playwright `globalSetup` for areas that launch a real Claude: answer the launch prompts Flowpad leaves to the person
 * (first-run setup, the bypass warning, the auto-mode suggestion, trust of the default project's folder) and put the
 * Claude config back when the run ends. Unanswered, a fresh Claude home stops at the first one and the session never
 * reaches its composer.
 */
import { seedClaudeLaunchAnswers } from '../../long_tests/_claude_launch_seed';
import { apiContext } from './api';

async function defaultProjectFolder(): Promise<string> {
  const rq = await apiContext();
  try {
    const bootstrap = (await (await rq.get('/api/v1/graph/bootstrap')).json()).data;
    const project = bootstrap?.default_project;
    const id = typeof project === 'string' ? project : project?.id;
    const folder = (await (await rq.get(`/api/v1/graph/project/${id}`)).json()).data?.fs_storage_mount_path;
    if (!folder) throw new Error(`No folder for the default project ${id}: cannot trust it for Claude`);
    return folder;
  } finally {
    await rq.dispose();
  }
}

export default async function setup(): Promise<() => void> {
  return seedClaudeLaunchAnswers({
    trustFolders: [await defaultProjectFolder()],
    onboarding: true,
    bypass: true,
    dismissAutoModeSuggestions: true,
  });
}
