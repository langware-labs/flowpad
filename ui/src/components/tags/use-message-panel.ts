import { useDockNavigation } from '@src/navigation/useDockNavigation';

type MessagePanel = 'picker' | 'queue';

/** The message's open panel lives in the URL (`message_tags=<id>:picker|queue`), and so does the picker's
 *  Advanced part (`<id>:picker:advanced`): opening the picker starts with it closed. */
export function useMessagePanel(messageId: string | null | undefined) {
  const { navigation, currentDock } = useDockNavigation();
  const [id, kind, sub] = currentDock?.options?.message_tags?.split(':') ?? [];
  const write = (value: string | null) =>
    currentDock && navigation.openDock(currentDock.withOption('message_tags', value));
  const isOpen = (panel: MessagePanel) => !!messageId && id === messageId && kind === panel;
  const setOpen = (panel: MessagePanel, open: boolean) => {
    if (open || isOpen(panel)) write(open ? `${messageId}:${panel}` : null);
  };
  const advancedOpen = isOpen('picker') && sub === 'advanced';
  const setAdvancedOpen = (open: boolean) => write(`${messageId}:picker${open ? ':advanced' : ''}`);
  return { navigation, currentDock, isOpen, setOpen, advancedOpen, setAdvancedOpen };
}
