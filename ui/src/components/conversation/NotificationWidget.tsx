import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Conversation, FlowMessage, TypeId } from '@sdk';
import { ActionButtons } from '@src/components/action-buttons/ActionButtons';
import { AutomationPrefix } from '@src/components/automations/AutomationPrefix';
import type { Viewer } from '@src/components/conversation-app/feed';
import { useReadLongEnough } from '@src/lib/focused-for';
import { useRunningApp } from '@src/components/conversation-app/useRunningApp';
import { useEntity } from '@src/hooks/entity-hooks';
import { DockPointer } from '@src/navigation/DockPointer';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import type { NotificationTitleProps, NotificationWidgetProps } from '@src/notifications/widget-registry';
import { attachedEntities } from './useAttachments';

/** A message that arrived is somebody else's, and its notice names them already. */
const VIEWER: Viewer = { selfIds: [], nameOf: (message) => message.sender_name ?? '', entitiesOf: attachedEntities };
const SLOTS = 'notification,block';

/** The title of a message's arrival: of one an automation wrote, what the automation is and then its name. */
export function NotificationTitle({ about, title }: NotificationTitleProps) {
  const { data: message } = useEntity<FlowMessage>(new TypeId(FlowMessage.type, about.message), { watch: true });
  const automation = message?.writtenByAutomation;
  if (!automation) return <>{title}</>;
  return (
    <>
      <div className="mb-1">
        <AutomationPrefix mark={automation} closed />
      </div>
      <span dir="auto">{automation.name}</span>
    </>
  );
}

/**
 * What the conversation's app puts in the notice of a message's arrival (`show({ notification })`): a line, buttons
 * Flowpad draws, and a view of the app. The app runs on that message alone. A plain conversation adds nothing.
 */
export function NotificationWidget({ about, actions, onState }: NotificationWidgetProps) {
  const { data: conversation } = useEntity<Conversation>(new TypeId(Conversation.type, about.conversation), { watch: true });
  const { data: message } = useEntity<FlowMessage>(new TypeId(FlowMessage.type, about.message), { watch: true });
  const navigation = useNavigationActions();
  const open = (to: { messageId?: string; app?: 'page' }) =>
    void navigation.openDock(DockPointer.forConversation(about.conversation, to));
  const app = useRunningApp({
    conversation,
    messages: message ? [message] : [],
    selected: about.message,
    viewer: VIEWER,
    showMessage: (messageId) => open({ messageId }),
    onOpenPage: () => open({ app: 'page' }),
    movesAfterPress: true,
  });
  const said = app.shown?.notification;
  const { text = '', buttons = [], view = false } = said ?? {};
  const { reply } = app;
  const shows = !!said;
  const asks = !!reply || buttons.some((button) => !button.done);
  const [pressing, setPressing] = useState(false);
  const held = pressing || !!reply;
  useEffect(() => onState({ shows, asks, held }), [onState, shows, asks, held]);

  return (
    <div data-testid="notification-widget" className="text-xs">
      {text && <p className="mt-0.5 text-muted-foreground [overflow-wrap:anywhere]">{text}</p>}
      {/* The app runs in this frame, also when it draws nothing here. */}
      <div className={view ? 'mt-2 max-h-60 overflow-y-auto' : 'hidden'}>
        {app.frame(SLOTS, { speaks: true, fit: 'content' })}
      </div>
      {(asks || !!buttons.length) && (
        <div className="mt-2 flex flex-wrap items-start gap-1">
          <OnceRead what={JSON.stringify([text, buttons, !!reply])}>
            {reply}
            {!!buttons.length && (
              <ActionButtons
                actions={buttons}
                run={app.press}
                failure={app.failure}
                onHeld={setPressing}
                testId="notification-app"
                className="w-auto max-w-full"
              />
            )}
          </OnceRead>
          {asks && actions}
        </div>
      )}
    </div>
  );
}

/** Buttons that take a press once they lay still in view for a moment: a notice slides in under a press meant for
 *  something else. */
function OnceRead({ what, children }: { what: string; children: ReactNode }) {
  const place = useRef<HTMLFieldSetElement>(null);
  const ready = useReadLongEnough(what, place);
  return (
    <fieldset ref={place} disabled={!ready} className="flex min-w-0 max-w-full flex-col gap-1">
      {children}
    </fieldset>
  );
}
