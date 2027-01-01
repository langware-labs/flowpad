/**
 * Once per long run: answer first-run setup, the bypass warning and the auto-mode suggestion, and trust the OS temp
 * folder, where most tests make their workdir (`fs.mkdtempSync(os.tmpdir())`) — a trusted folder covers its plain
 * subfolders. A test that opens a PTY in another folder seeds that folder itself. Restored when the run ends.
 */
import os from 'node:os';
import { seedClaudeLaunchAnswers } from './_claude_launch_seed';

export default function setup(): () => void {
  return seedClaudeLaunchAnswers({
    trustFolders: [os.tmpdir()],
    onboarding: true,
    bypass: true,
    dismissAutoModeSuggestions: true,
  });
}
