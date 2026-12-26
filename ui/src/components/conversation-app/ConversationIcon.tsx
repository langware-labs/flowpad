/** A conversation's icon: the one of the web app it is shown through, so it is told apart at a glance. */
import { Conversation, TypeId, WebApp } from '@sdk';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { useEntity } from '@src/hooks/entity-hooks';
import { isCustomIconName, lucideByName } from '@src/lib/lucide-by-name';
import { activeAppOf } from './active-app';

/** The icon of the app a conversation is shown through, a plain app's until the one it needs is here. Null for a
 *  conversation with no app of its own, one Flowpad draws itself included. */
export function useAppIcon(conversation: Conversation | null | undefined): ReturnType<typeof iconForType> | null {
  const app = activeAppOf(conversation);
  const { data: here } = useEntity<WebApp>(app?.webApp ?? null, { watch: true });
  if (here?.icon && isCustomIconName(here.icon)) return lucideByName(here.icon);
  return app?.webApp || (!app && conversation?.required_app) ? iconForType(WebApp.type) : null;
}

/** The conversation `id`, drawn as its app or as a conversation. */
export function ConversationIcon({ id, className }: { id: string; className?: string }) {
  const { data } = useEntity<Conversation>(new TypeId(Conversation.type, id), { watch: true });
  const Icon = useAppIcon(data) ?? iconForType(Conversation.type);
  return <Icon className={className} aria-hidden />;
}
