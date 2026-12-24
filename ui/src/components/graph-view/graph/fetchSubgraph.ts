import { apiClient } from '@sdk';
import type { GraphPayload } from './loadDepGraph';

// Keep consumers of the raw projection independent of Graphology and its layout engines.
export function fetchSubgraph(projection: string, params: Record<string, string> = {}) {
  const qs = new URLSearchParams(params).toString();
  return apiClient.get<GraphPayload>(`/api/v1/subgraph/${projection}${qs ? `?${qs}` : ''}`);
}
