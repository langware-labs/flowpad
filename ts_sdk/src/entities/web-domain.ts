import { APIEntity, registerEntity } from '../APIEntity';
import { EntityMerge } from '../IEntity';
import { IWebDomain } from './web-domain-types';
export type * from './web-domain-types';

// `implements IWebDomain` only checks the class; it contributes no members, so every
// field declared solely on IWebDomain read as "does not exist". deepAssign populates
// them from the wire — this merge makes them part of the class type.
// eslint-disable-next-line @typescript-eslint/no-empty-object-type
export interface WebDomain extends EntityMerge<IWebDomain> {}

@registerEntity
export class WebDomain extends APIEntity<WebDomain> implements IWebDomain {
  static type: string = 'web_domain';
  domain!: string;
  verified?: boolean;
  service_endpoint_id?: string | null;

  constructor(entity: Partial<IWebDomain> = {}) {
    super(entity);
    this.domain = entity.domain || '';
    this.verified = entity.verified;
    this.service_endpoint_id = entity.service_endpoint_id ?? null;
  }
}
