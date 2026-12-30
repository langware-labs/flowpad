/**
 * What draws in a notification that says what it is `about`, by its kind. The app registers it (`App.tsx`); this folder
 * draws what is registered and knows none of it. Imports nothing that runs, like `command-registry.ts`.
 */
import type { ComponentType, ReactNode } from 'react';
import type { NotificationAbout } from './types';

/** What a widget does to the notification it is in. */
export interface WidgetState {
  /** It draws something. Until then the notification is a plain one. */
  shows: boolean;
  /** It has something to press: the notification stays longer. */
  asks: boolean;
  /** The person is in the middle of it (a press runs, a question is open): the notification waits. */
  held: boolean;
}

export interface NotificationWidgetProps {
  about: NotificationAbout;
  /** The notification's own actions, quiet. A widget that asks draws them beside its buttons. */
  actions: ReactNode;
  onState: (state: WidgetState) => void;
}

const registry = new Map<string, ComponentType<NotificationWidgetProps>>();

export function registerWidget(kind: string, widget: ComponentType<NotificationWidgetProps>): void {
  registry.set(kind, widget);
}

export function widgetFor(kind: string | undefined): ComponentType<NotificationWidgetProps> | undefined {
  return kind === undefined ? undefined : registry.get(kind);
}
