import { useDockNavigation } from '@src/navigation/useDockNavigation';

type MessagePanel = 'picker' | 'queue' | 'automate';
/** What of the picker is open: its Advanced part, its automations list, or the wand's prompt card. */
const SECTIONS = ['advanced', 'automations', 'automate'] as const;
type PickerSection = (typeof SECTIONS)[number];

/** The message's open panel lives in the URL (`message_tags=<id>:picker|queue|automate`), and so does the open
 *  part of the picker (`<id>:picker:advanced|automations|automate`): opening the picker starts with none. */
export function useMessagePanel(messageId: string | null | undefined) {
  const { navigation, currentDock } = useDockNavigation();
  const [id, kind, sub] = currentDock?.options?.message_tags?.split(':') ?? [];
  const write = (value: string | null) =>
    currentDock && navigation.openDock(currentDock.withOption('message_tags', value));
  const isOpen = (panel: MessagePanel) => !!messageId && id === messageId && kind === panel;
  const setOpen = (panel: MessagePanel, open: boolean) => {
    if (open || isOpen(panel)) write(open ? `${messageId}:${panel}` : null);
  };
  const section = (isOpen('picker') && SECTIONS.find((name) => name === sub)) || null;
  const setSection = (next: PickerSection | null) => write(`${messageId}:picker${next ? `:${next}` : ''}`);
  return { navigation, currentDock, isOpen, setOpen, section, setSection };
}
