/**
 * The icons an Icon Builder chat drew, and saving one of them (docs/icons.md, "An icon somebody makes"). The shapes are
 * the backend's `IconDraftsSpec` family (`flow_sdk/schema/data_spec/icon_draft_spec.py`), kept on the chat.
 */
import { dataManager } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';
import type { TypeId } from '../models/TypeId';
import type { AgenticProcess } from '../process/agentic-process';

/** One choice: a drawing (`svg`), or an icon Flowpad has (`icon`, its tag). */
export interface IconDraft {
  name: string;
  svg: string;
  icon: string;
  /** The drawing takes the text's colour. */
  tintable: boolean;
}

/** Whose pack: the person's own, or the project's. */
export type IconOwner = 'mine' | 'project';

export interface IconSaved {
  icon: string;
  /** Empty when the icon existed and nothing was written. */
  to: IconOwner | '';
  place: string;
  file: string;
}

export interface IconDrafts {
  /** What the icons are for, a TypeId string; empty = nothing in particular. */
  target: string;
  /** For its tab, not for the thing itself. */
  tab: boolean;
  drafts: IconDraft[];
  /** The number of the choice that was saved; the first is 1. */
  chosen: number | null;
  saved: IconSaved | null;
}

/** A pack an icon can be saved in. */
export interface IconPlace {
  to: IconOwner;
  name: string;
  /** The file an icon would become there, and how a person reads that path. */
  file: string;
  shown: string;
}

const NO_DRAFTS: IconDrafts = { target: '', tab: false, drafts: [], chosen: null, saved: null };

export const iconDraftsOf = (chat: AgenticProcess | null | undefined): IconDrafts => ({
  ...NO_DRAFTS,
  ...(chat?.context_data?.icon_drafts as Partial<IconDrafts> | undefined),
});

async function post<T>(target: TypeId, action: string, body: Record<string, unknown> = {}): Promise<T> {
  const info = new ActionInfo(action, target.type, target.id, 'POST');
  info.bodyParameters = body;
  return dataManager.callAction<unknown, T>(info);
}

/** What `target` is called, and where an icon called `name` made for it can be saved, the default first. */
export const iconPlaces = (target: TypeId, name: string, tab: boolean): Promise<{ for: string; places: IconPlace[] }> =>
  post(target, 'icon-places', { name, tab });

/** Save choice `number` of the chat's page, and put it on what it was made for. */
export const saveIconDraft = (chat: TypeId, number: number, to?: IconOwner): Promise<IconSaved> =>
  post(chat, 'icon-save', { number, to });

/** Take the saved icon back: the old one is there again, and its file is gone. */
export const undoIconDraft = (chat: TypeId): Promise<void> => post(chat, 'icon-undo');
