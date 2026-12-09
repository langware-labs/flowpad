import { describe, expect, it } from 'vitest';

import {
  changedNothing,
  compositeThroughMask,
  editsFolder,
  featherWeights,
  maskCoverage,
  maskToBlackWhite,
  maskedMeanDiff,
  priceText,
  versionLabel,
} from '@src/components/image-editor/image-edit-math';

/** A w×h RGBA buffer filled with one colour. */
function solid(w: number, h: number, rgba: [number, number, number, number]): Uint8ClampedArray {
  const out = new Uint8ClampedArray(w * h * 4);
  for (let i = 0; i < out.length; i += 4) out.set(rgba, i);
  return out;
}

/** A mask painted (alpha 255) only on the pixels listed. */
function painted(w: number, h: number, on: number[]): Uint8ClampedArray {
  const out = new Uint8ClampedArray(w * h * 4);
  for (const p of on) out[p * 4 + 3] = 255;
  return out;
}

describe('mask export', () => {
  it('is white where painted and black elsewhere, opaque, same size', () => {
    const mask = maskToBlackWhite(painted(2, 1, [1]));
    expect(Array.from(mask)).toEqual([0, 0, 0, 255, 255, 255, 255, 255]);
  });

  it('reports the share of the image painted', () => {
    expect(maskCoverage(painted(4, 1, [0]))).toBe(0.25);
  });
});

describe('paste-back', () => {
  it('keeps every base pixel where the mask weight is zero', () => {
    const w = 20;
    const base = solid(w, 1, [10, 20, 30, 255]);
    const option = solid(w, 1, [200, 200, 200, 255]);
    const mask = painted(w, 1, [0]);
    const out = compositeThroughMask(base, option, featherWeights(mask, w, 1, 2));
    // Far from the painted pixel (beyond the feather) the base is untouched.
    for (let p = 6; p < w; p++) expect(Array.from(out.slice(p * 4, p * 4 + 4))).toEqual([10, 20, 30, 255]);
    // At the painted pixel the option shows through.
    expect(out[0]).toBeGreaterThan(10);
  });

  it('takes the option fully inside a solid selection, blends at the edge', () => {
    const base = solid(3, 1, [0, 0, 0, 255]);
    const option = solid(3, 1, [100, 100, 100, 255]);
    const weights = new Float32Array([1, 0.5, 0]);
    expect(Array.from(compositeThroughMask(base, option, weights).filter((_, i) => i % 4 === 0))).toEqual([100, 50, 0]);
  });

  it('feather keeps weights in 0..1 and zero with no mask', () => {
    const none = featherWeights(painted(5, 5, []), 5, 5, 4);
    expect(Math.max(...none)).toBe(0);
    const some = featherWeights(painted(5, 5, [12]), 5, 5, 1);
    expect(Math.max(...some)).toBeLessThanOrEqual(1);
    expect(some[12]).toBeGreaterThan(0);
  });
});

describe('no-change detection', () => {
  it('measures the difference only inside the selection', () => {
    const base = solid(2, 1, [0, 0, 0, 255]);
    const option = new Uint8ClampedArray([0, 0, 0, 255, 255, 255, 255, 255]);
    expect(maskedMeanDiff(base, option, painted(2, 1, [0]))).toBe(0);
    expect(maskedMeanDiff(base, option, painted(2, 1, [1]))).toBe(1);
  });

  it('flags an option under 2/255 mean difference as changed nothing', () => {
    const base = solid(2, 2, [100, 100, 100, 255]);
    const tiny = solid(2, 2, [101, 101, 101, 255]);
    const real = solid(2, 2, [140, 100, 100, 255]);
    const mask = painted(2, 2, [0, 1, 2, 3]);
    expect(changedNothing(base, tiny, mask)).toBe(true);
    expect(changedNothing(base, real, mask)).toBe(false);
  });
});

describe('texts', () => {
  it('prices one option or several', () => {
    expect(priceText(0.03, 1)).toBe('≈ $0.03');
    expect(priceText(0.1, 3)).toBe('3 options · ≈ $0.10');
    expect(priceText(null, 3)).toBe('');
  });

  it('labels kept versions', () => {
    expect(versionLabel('remove_background', '')).toBe('no background');
    expect(versionLabel('edit', '  sunset sky ')).toBe('sunset sky');
    expect(versionLabel('edit', 'make the whole sky a warm sunset please').length).toBeLessThanOrEqual(24);
  });

  it('names the edits folder', () => {
    expect(editsFolder('/a/b/photo.jpg')).toBe('/a/b/.flowpad-edits/photo.jpg');
  });
});
