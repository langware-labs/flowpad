import { APIEntity, dataManager, registerEntity } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';
import { IEntity, EntityMerge } from '../IEntity';

export interface INeedsYouMark extends IEntity {
  /** What is hidden: a row's TypeId; for a repeating event `<its data source's TypeId>/<series>`. */
  target?: string;
  /** What the target was when it was hidden; the mark holds only for that. */
  basis?: string;
  /** Back at this time (Later); null: dismissed. */
  until?: string | null;
}

// eslint-disable-next-line @typescript-eslint/no-empty-object-type
export interface NeedsYouMark extends EntityMerge<INeedsYouMark> {}

/** One thing the user put off their "needs you" list (`flow_sdk/builtin/needs_you_mark.py`). */
@registerEntity
export class NeedsYouMark extends APIEntity<NeedsYouMark> implements INeedsYouMark {
  static type: string = 'needs_you_mark';

  target?: string;
  basis?: string;
  until?: string | null;

  constructor(entity: Partial<INeedsYouMark> = {}) {
    super(entity);
    this.target = entity.target;
    this.basis = entity.basis;
    this.until = entity.until ?? null;
  }

  /** Whether it still hides its target, which is `basis` now. */
  hides(basis: string, now: Date): boolean {
    return this.basis === basis && (!this.until || new Date(this.until) > now);
  }

  /** Hide `target` as it is now, for good or until a time. */
  static async hide(target: string, basis: string, until?: Date): Promise<void> {
    const action = new ActionInfo('needs-you-hide', null, null, 'POST');
    action.bodyParameters = { target, basis, ...(until ? { until: until.toISOString() } : {}) };
    await dataManager.callAction<unknown, INeedsYouMark>(action);
  }
}
