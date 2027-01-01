import { AgenticProcess, Shell } from '@sdk';

/** Wrap text so a TUI takes it as one paste, newlines included, not as typed Enters. */
export const bracketedPaste = (text: string) => `\x1b[200~${text}\x1b[201~`;

/** Type `text` into a session's shell as one paste, then submit it — what a quick prompt does. */
export async function sendPromptToShell(shell: Pick<Shell, 'sendInput'>, text: string): Promise<boolean> {
  if (!text.trim()) return false;
  await shell.sendInput(bracketedPaste(text));
  await shell.sendInput('\r');
  return true;
}

/** The same, for a session known only by its process id (a tab's note, away from its terminal). */
export async function sendPromptToProcess(processId: string, text: string): Promise<boolean> {
  const proc =
    AgenticProcess.getByIdFromCache<AgenticProcess>(processId) ??
    (await AgenticProcess.getById(processId).catch(() => null));
  const shellId = proc?.shell_id;
  const shell = shellId ? await Shell.getById(shellId) : null;
  return shell ? sendPromptToShell(shell, text) : false;
}
