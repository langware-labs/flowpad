import { APIEntity, dataManager, registerEntity } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';
import { IEntity, EntityMerge } from '../IEntity';

export interface INeedsYouMark extends IEntity {
  /** What is hidden: a row's TypeId; for a repeating event `<its data source's TypeId>/<series>`. */
  target?: string;
  /** What the target was when it was hidden; the mark holds only for that. */
  basis?: string;
  /** The id of the reminder (a `Trigger`) that brings it back. */
  reminder?: string | null;
  /** Its reminder fired: back until opened or dismissed. */
  due?: boolean;
  /** Back at this time: only on what was put off before a reminder was a trigger. */
  until?: string | null;
}

/** "Remind me": `target` (as `NeedsYouMark` names it) is off its list now, and back on top of it at `at`. */
export interface RemindMe {
  target: string;
  /** As `NeedsYouMark.basis`; a session has none. */
  basis?: string;
  /** The thing's own TypeId, where `target` is not one (a repeating event). */
  about?: string;
  name: string;
  at: Date;
  /** Sent into a session then, as the person's words. */
  prompt?: string;
}

// eslint-disable-next-line @typescript-eslint/no-empty-object-type
export interface NeedsYouMark extends EntityMerge<INeedsYouMark> {}

async function post(name: string, body: Record<string, unknown>): Promise<void> {
  const action = new ActionInfo(name, null, null, 'POST');
  action.bodyParameters = body;
  await dataManager.callAction(action);
}

/** One thing the user put off their "needs you" list (`flow_sdk/builtin/needs_you_mark.py`). */
@registerEntity
export class NeedsYouMark extends APIEntity<NeedsYouMark> implements INeedsYouMark {
  static type: string = 'needs_you_mark';

  target?: string;
  basis?: string;
  reminder?: string | null;
  due?: boolean;
  until?: string | null;

  constructor(entity: Partial<INeedsYouMark> = {}) {
    super(entity);
    this.target = entity.target;
    this.basis = entity.basis;
    this.reminder = entity.reminder ?? null;
    this.due = entity.due ?? false;
    this.until = entity.until ?? null;
  }

  /** Whether it still hides its target, which is `basis` now. */
  hides(basis: string, now: Date): boolean {
    return this.basis === basis && !this.due && (!this.until || new Date(this.until) > now);
  }

  /** Dismiss `target` as it is now. */
  static async hide(target: string, basis: string): Promise<void> {
    await post('needs-you-hide', { target, basis });
  }

  /** "Remind me", in place of the reminder it already has. */
  static async remind({ at, ...what }: RemindMe): Promise<void> {
    await post('needs-you-remind', { ...what, at: at.toISOString() });
  }
}
