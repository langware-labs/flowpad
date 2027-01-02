import { useEffect } from 'react';
import { useNavigate } from 'react-router';
import { useResumeInTerminal } from '@src/hooks/use-resume-in-terminal';
import { tryParseDock } from '@src/navigation/try-parse-dock';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { openAgenticProcess } from '@src/navigation/agentic-process-open';
import { registerCommand, registerNavigate } from './commands';

/**
 * Registers the hook-bound notification commands (and the URL-first navigation
 * handle) into the command registry. Mount once, inside the router subtree
 * (e.g. in App). Hook-free commands are registered statically in `commands.ts`.
 */
export function NotificationCommandBridge() {
  const navigate = useNavigate();
  const { resumeInTerminal } = useResumeInTerminal();
  const { navigation } = useDockNavigation();

  useEffect(() => {
    // A toast's link opens as any other click does; only an address that is no dock goes to the router as it is.
    registerNavigate((href) => {
      const dock = tryParseDock(href);
      if (dock) navigation.openDock(dock, undefined, { topLevel: true, cause: { trigger: 'toast' } });
      else void navigate(href);
    });
    registerCommand('terminal.resume', (args) => {
      if (args.sessionId) resumeInTerminal(String(args.sessionId), args.cwd ? String(args.cwd) : undefined);
    });
    // Open a process from a notification the same way the footer's process list
    // does (live terminal for visible workers, transcript lens for headless).
    registerCommand('process.open', (args) => {
      if (args.processId) void openAgenticProcess(String(args.processId), navigation);
    });
  }, [navigate, resumeInTerminal, navigation]);

  return null;
}
