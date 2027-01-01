/**
 * The Vibe button: "do this with a chat". One click opens Vibe with a chat that knows where it was opened and what its
 * task is, and the screen to work in beside it (docs/modes/vibe_mode.md, "The Vibe button").
 */
import { useState, type ReactNode } from 'react';
import { useLingui } from '@lingui/react/macro';
import { CapabilityKinds, dataContext } from '@sdk';
import { Loader2 } from 'lucide-react';
import { useHarnessInstallPrompt } from '@src/components/terminal/openers/use-harness-install-prompt';
import { MODE_ICONS } from '@src/components/view-mode/mode-vocabulary';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';
import { openVibeTask, type VibeTask } from './open-vibe-task';

const VibeIcon = MODE_ICONS.vibe;

interface VibeTaskOpener {
  /** False where no session can run (the hub): offer nothing. */
  available: boolean;
  /** `request`: what the user wants to achieve, when they already said it. */
  open: (request?: string) => void;
  opening: boolean;
  /** Offers to install a coding agent when none is here. Render it. */
  dialog: ReactNode;
}

/** The click of a Vibe button, for a control that is not one (a menu row). */
export function useVibeTask(task: VibeTask | null | undefined): VibeTaskOpener {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const { confirmMissingThen, dialog } = useHarnessInstallPrompt();
  const [opening, setOpening] = useState(false);

  const open = (request?: string) => {
    if (!task || opening) return;
    setOpening(true);
    const start = () => openVibeTask(request ? { ...task, request } : task, currentDock, navigation);
    start()
      .catch((error: unknown) => {
        console.error('[VibeButton] could not open', error);
        const say = () =>
          notify.error({ title: t`Could not start the session`, message: errorMessage(error, t`Try again`), forceToast: true });
        confirmMissingThen(CapabilityKinds.Harness, error, say, start);
      })
      .finally(() => setOpening(false));
  };
  return { available: !!task && !!dataContext.caps.terminals, open, opening, dialog };
}

/** How the button looks: the wand, with its title beside it when `showTitle`. */
export function VibeButtonFace({
  vibe,
  title,
  showTitle = false,
  blocked,
  className,
  testId,
}: {
  vibe: VibeTaskOpener;
  title: string;
  showTitle?: boolean;
  /** Why it cannot be used right now: it is disabled, and says this on hover. */
  blocked?: string;
  className?: string;
  testId?: string;
}) {
  const Icon = vibe.opening ? Loader2 : VibeIcon;
  return (
    <button
      type="button"
      data-testid={testId}
      aria-label={title}
      title={blocked ?? title}
      disabled={!!blocked}
      aria-busy={vibe.opening}
      onClick={() => vibe.open()}
      className={cn(
        'inline-flex shrink-0 items-center justify-center gap-1.5 rounded hover:bg-violet-500/15 disabled:opacity-40',
        className,
      )}
    >
      <Icon className={cn('size-3.5 text-violet-500', vibe.opening && 'animate-spin')} aria-hidden />
      {showTitle && title}
    </button>
  );
}

export function VibeButton({
  showTitle,
  blocked,
  className,
  testId,
  ...task
}: VibeTask & { showTitle?: boolean; blocked?: string; className?: string; testId?: string }) {
  const vibe = useVibeTask(task);
  if (!vibe.available) return null;
  return (
    <>
      <VibeButtonFace {...{ vibe, showTitle, blocked, className, testId }} title={task.title} />
      {vibe.dialog}
    </>
  );
}
