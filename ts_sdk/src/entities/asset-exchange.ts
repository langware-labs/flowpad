import { dataManager } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';
import { targetOf } from '../tags/EventBus';
import { onNews } from '../tags/on-news';

/** What a conversation's asset lines show changed without a new message (`flow_sdk/asset_exchange/status.py`). */
const CHANGED_TAG = 'asset_exchange.changed';

/** The values a message carries about an asset (`flow_sdk/schema/data_spec/asset_exchange_spec.py`). */
export const ASSET_NEED_TYPE = 'asset_need';
export const ASSET_REQUEST_TYPE = 'asset_request';
export const ASSET_SHARE_TYPE = 'asset_share';

/** What a message says about an asset. `said`: its text is the sender's own words, so it is shown as a message too. */
export interface AssetValue {
  asset: ExchangedAsset;
  said?: boolean;
}

/** An asset as everyone in the conversation speaks of it (`ExchangedAsset`). */
export interface ExchangedAsset {
  typeid: string;
  name: string;
  title: string;
}

export interface ExchangePerson {
  id: string;
  name: string;
  /** The person looking at it. */
  me: boolean;
}

/** One asset a conversation names, and where it stands here (`AssetExchangeLine`). */
export interface AssetExchangeLine {
  asset: ExchangedAsset;
  /** The conversation needs it; otherwise somebody only asked for it or gave it. */
  needed: boolean;
  /** The first message that named or brought it: the line stands right after it, always. */
  message_id: string;
  state: 'checking' | 'not_found' | 'requested' | 'install' | 'installing' | 'failed' | 'available';
  /** Its typeid on this machine; "" when it is not here. */
  local: string;
  /** Where Install takes it from, or took it from, and who gave it there. */
  source: '' | 'hub' | 'conversation';
  source_name: string;
  /** It was installed from this conversation. */
  removable: boolean;
  /** Who asked and still waits. */
  requesters: ExchangePerson[];
  /** Everyone this person's request went to. */
  sent_to: string[];
  /** Who this person gave it to. */
  shared_with: string[];
  /** Why the install failed. */
  reason: string;
}

/** The assets people in a Flowpad conversation give each other: `conversation.assets`. Mirrors the Python
 *  `Conversation.assets` (`flow_sdk/asset_exchange`). An asset is named by its typeid: this machine's, or the one a
 *  line names. A refusal throws with the words for the person. */
export class AssetExchange {
  constructor(private readonly conversationId: string) {}

  /** One line per asset the conversation names. Without `wait`, one the hub was not asked about yet is `checking`,
   *  and `onChanged` says when it answered. */
  async list(options: { wait?: boolean } = {}): Promise<AssetExchangeLine[]> {
    const info = new ActionInfo('assets', 'conversation', this.conversationId, 'GET');
    if (options.wait) info.queryParameters = { wait: 'true' };
    return (await dataManager.callAction<unknown, AssetExchangeLine[]>(info)) ?? [];
  }

  /** Say this conversation needs the asset. `text`, here and below: the person's own words, shown as their message;
   *  without it the asset's line says it all. */
  need(asset: string, options: { text?: string } = {}): Promise<{ flow_message_id: string }> {
    return this.do('need', asset, { ...options });
  }

  /** Ask everyone in the conversation for it. It installs by itself once somebody shares it. */
  request(asset: string, options: { text?: string } = {}): Promise<{ flow_message_id: string }> {
    return this.do('request', asset, { ...options });
  }

  /** Give it to everyone in the conversation, with what it needs to work. */
  share(
    asset: string,
    options: { text?: string; includeGitignored?: boolean } = {},
  ): Promise<{ flow_message_id: string }> {
    return this.do('share', asset, { text: options.text, include_gitignored: options.includeGitignored === true });
  }

  /** Put it on this machine; answers its typeid here. Nothing in it is started. */
  install(asset: string): Promise<{ typeid: string }> {
    return this.do('install', asset);
  }

  /** Take back what `install` put on this machine. */
  async remove(asset: string): Promise<void> {
    await this.do('remove', asset);
  }

  /** Call `handler` whenever `list` must be read again though no message came: an install moved on, the hub answered. */
  onChanged(handler: () => void): () => void {
    return onNews(CHANGED_TAG, handler, targetOf('conversation', this.conversationId));
  }

  private async do<T>(verb: string, asset: string, more: Record<string, unknown> = {}): Promise<T> {
    const info = new ActionInfo('asset-exchange', 'conversation', this.conversationId, 'POST');
    info.bodyParameters = { verb, asset, ...more };
    return dataManager.callAction<unknown, T>(info);
  }
}
