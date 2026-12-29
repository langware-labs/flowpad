import { useAgentContext } from '@src/contexts/agent-context';
import { useCloudAuthed } from '@src/hooks/use-cloud-authed';
import { isHubOnly } from '@src/navigation/hub-runtime';
import { AskForHelpButton } from './AskForHelpButton';

/**
 * Ask for help, on every screen: it belongs to none, so the session it reports is the one on screen. The top bar
 * shows its icon and the footer its words; both open the same thing. On the hub it is for whoever is signed in.
 */
export function ScreenAskForHelp({ projectId, origin }: { projectId: string | null; origin: 'top_bar' | 'footer' }) {
  const { flow } = useAgentContext();
  const signedIn = useCloudAuthed();
  if (isHubOnly() && !signedIn) return null;
  return (
    <AskForHelpButton
      projectId={projectId}
      sessionTypeId={flow?.typeId ?? null}
      origin={origin}
      asText={origin === 'footer'}
    />
  );
}
