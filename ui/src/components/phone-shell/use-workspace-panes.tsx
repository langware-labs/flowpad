import { useLingui } from '@lingui/react/macro';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { useMobileLayout } from '@src/hooks/use-mobile';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

/** Keep both live panels in place. Only their visibility follows the phone's URL. */
export function useWorkspacePanes(hasChat: boolean, onProcessUrl: boolean) {
  const { t } = useLingui();
  const { currentDock, navigation, windowMode } = useDockNavigation();
  const mobile = useMobileLayout();
  if (!mobile || !hasChat || !currentDock || windowMode) return null;

  const pane = currentDock.options?.mobilePane ?? (onProcessUrl ? 'chat' : 'display');
  const showDisplay = pane === 'display';
  return {
    style: { height: 'calc(100% - 3.5rem)' },
    chat: showDisplay ? 'hidden' : '!flex-1',
    display: showDisplay ? '!flex-1' : 'hidden',
    control: (
      <div className="h-14 shrink-0 px-4 py-1">
        <SegmentedControl
          className="mobile-segments w-full"
          ariaLabel={t`Session`}
          testId="mobile-workspace"
          options={[
            ['chat', t`Chat`],
            ['display', t`Display`],
          ]}
          value={showDisplay ? 'display' : 'chat'}
          onChange={(next) => navigation.openDock(currentDock.withOption('mobilePane', next))}
        />
      </div>
    ),
  };
}
