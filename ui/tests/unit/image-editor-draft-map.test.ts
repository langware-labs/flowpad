import { describe, expect, it } from 'vitest';

import { API_KINDS, parseTimes, priceRules, timesText } from '@src/components/llm-endpoints/api-endpoint-draft';

describe('price-rule value map round trip', () => {
  const rule = {
    path: '/v1/edit',
    usd: 0.03,
    times: [{ field: 'image_size', default: 1, map: { '1K': 1, '2K': 1.5, '4K': 3.4 } }, { field: 'n' }],
  };

  it('writes the map as {key:value} after the field', () => {
    expect(timesText(rule)).toBe('image_size{1K:1,2K:1.5,4K:3.4}, n');
  });

  it('reads the text back without losing the map', () => {
    const [rebuilt] = priceRules([{ path: rule.path, usd: '0.03', times: timesText(rule) }]);
    expect(rebuilt.times).toEqual([{ field: 'image_size', map: { '1K': 1, '2K': 1.5, '4K': 3.4 } }, { field: 'n' }]);
  });

  it('keeps a default next to the map', () => {
    expect(parseTimes('image_size=2{1K:1,2K:1.5}')).toEqual([
      { field: 'image_size', default: 2, map: { '1K': 1, '2K': 1.5 } },
    ]);
    expect(timesText({ path: 'p', usd: 1, times: parseTimes('image_size=2{1K:1}') })).toBe('image_size=2{1K:1}');
  });

  it('offers image edits as a kind', () => {
    expect(API_KINDS.map((k) => k.id)).toContain('image.edit');
  });
});
