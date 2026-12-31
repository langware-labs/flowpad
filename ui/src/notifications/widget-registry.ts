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

export interface NotificationTitleProps {
  about: NotificationAbout;
  /** The notification's own title: what is drawn until there is something better to say. */
  title: string;
}

const registry = new Map<string, ComponentType<NotificationWidgetProps>>();

export function registerWidget(kind: string, widget: ComponentType<NotificationWidgetProps>): void {
  registry.set(kind, widget);
}

export function widgetFor(kind: string | undefined): ComponentType<NotificationWidgetProps> | undefined {
  return kind === undefined ? undefined : registry.get(kind);
}

const titles = new Map<string, ComponentType<NotificationTitleProps>>();

export function registerTitle(kind: string, title: ComponentType<NotificationTitleProps>): void {
  titles.set(kind, title);
}

export function titleFor(kind: string | undefined): ComponentType<NotificationTitleProps> | undefined {
  return kind === undefined ? undefined : titles.get(kind);
}
