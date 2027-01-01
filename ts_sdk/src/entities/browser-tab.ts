import { APIEntity, registerEntity } from '../APIEntity';
import { IEntity, EntityMerge } from '../IEntity';

/** Where a tab is in its life: open (it exists) → init (going to its site) → ready (usable) →
 *  terminating (let go or dead; the row is then removed). */
export type BrowserTabState = 'open' | 'init' | 'ready' | 'terminating';

export interface IBrowserTab extends IEntity {
  /** The browser's id, `<app>:<profile>`. */
  browser?: string;
  driver?: string;
  /** The TypeId of what uses the tab: a data source, a session, an agent. */
  owner?: string;
  /** The host the tab stays on (`web.whatsapp.com`); a session's: where its page was last read. */
  site?: string;
  url?: string;
  /** The tab's id in the browser; "" when not known. */
  target?: string;
  state?: BrowserTabState;
  /** Why it is not ready, in a few words. */
  detail?: string;
}

// eslint-disable-next-line @typescript-eslint/no-empty-object-type
export interface BrowserTab extends EntityMerge<IBrowserTab> {}

/** One real tab in a browser, used by ONE owner (`flow_sdk/builtin/browser_tab.py`). */
@registerEntity
export class BrowserTab extends APIEntity<BrowserTab> implements IBrowserTab {
  static type: string = 'browser_tab';

  browser?: string;
  driver?: string;
  owner?: string;
  site?: string;
  url?: string;
  target?: string;
  state?: BrowserTabState;
  detail?: string;

  constructor(entity: Partial<IBrowserTab> = {}) {
    super(entity);
    this.browser = entity.browser;
    this.driver = entity.driver;
    this.owner = entity.owner;
    this.site = entity.site;
    this.url = entity.url;
    this.target = entity.target;
    this.state = entity.state;
    this.detail = entity.detail;
  }
}
