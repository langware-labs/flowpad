import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@src/components/ui/tooltip';
import { SEGMENTED_BUTTON, SEGMENTED_GROUP, SEGMENTED_IDLE } from '@src/components/ui/segmented';
import { ViewMode } from '@src/contexts/view-mode-context';
import { tagAttrs } from '@src/tags/tag-attrs';
import { MODE_TAGS } from './mode-vocabulary';
import { useVibeSwitch, type VibeSwitchTarget } from './use-vibe-switch';

/**
 * The one control that enters and leaves Vibe: an icon, the same on a session tab
 * and on a file tab. Out of Vibe it is the mode's own icon ("Enter Vibe mode");
 * in Vibe, in the same place, an exit icon ("Exit Vibe mode"). `count`: the chats
 * about the doc on screen.
 */
export function VibeSwitch({
  target,
  workspace = false,
  count = 0,
}: {
  target: VibeSwitchTarget;
  workspace?: boolean;
  count?: number;
}) {
  const { inVibe, busy, toggle, mode, label, Icon } = useVibeSwitch(target, { workspace });
  return (
    <TooltipProvider delayDuration={300}>
      <div className={SEGMENTED_GROUP}>
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              aria-pressed={inVibe}
              aria-label={label}
              disabled={busy}
              data-testid="vibe-switch"
              data-state={inVibe ? 'in' : 'out'}
              data-vibe-mode={mode}
              {...tagAttrs(MODE_TAGS[ViewMode.Vibe], 'button')}
              onClick={toggle}
              className={`${SEGMENTED_BUTTON} ${count > 0 ? 'w-auto gap-1 px-1.5' : ''} ${SEGMENTED_IDLE}`}
            >
              <Icon className={`h-3 w-3 ${inVibe ? 'rtl:-scale-x-100' : ''}`} />
              {count > 0 && (
                <span className="text-[10px] tabular-nums" data-testid="viewer-chat-count">
                  {count}
                </span>
              )}
            </button>
          </TooltipTrigger>
          <TooltipContent>{label}</TooltipContent>
        </Tooltip>
      </div>
    </TooltipProvider>
  );
}
