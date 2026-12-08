/**
 * The smart image editor's pure parts: the mask it sends, the paste-back that keeps every pixel outside
 * the selection, the "changed nothing" check, and the texts derived from the editor state.
 *
 * **Pure — no React, no DOM.** Pixel buffers are RGBA, row-major, like `ImageData.data`.
 */

/** Pixels whose mask alpha reaches this are "painted". */
const PAINTED = 1;

/** Feather radius of the paste-back edge, in natural pixels. */
const FEATHER_PX = 4;

/** Below this mean difference (0..1) inside the selection, an option changed nothing. */
const NO_CHANGE_THRESHOLD = 2 / 255;

/** Options drawn per Generate when a selection is painted or an instruction is given (decision D2). */
export const OPTION_COUNT = 3;

/**
 * The mask the backend receives: white where the brush painted, black elsewhere, opaque, same size.
 * `painted` is the overlay's RGBA; any alpha counts as painted.
 */
export function maskToBlackWhite(painted: Uint8ClampedArray): Uint8ClampedArray {
  const out = new Uint8ClampedArray(painted.length);
  for (let i = 0; i < painted.length; i += 4) {
    const v = painted[i + 3] >= PAINTED ? 255 : 0;
    out[i] = v;
    out[i + 1] = v;
    out[i + 2] = v;
    out[i + 3] = 255;
  }
  return out;
}

/** The share of the image the mask covers, 0..1. */
export function maskCoverage(painted: Uint8ClampedArray): number {
  const total = painted.length / 4;
  if (!total) return 0;
  let on = 0;
  for (let i = 3; i < painted.length; i += 4) if (painted[i] >= PAINTED) on += 1;
  return on / total;
}

/** The mask as weights 0..1 per pixel, softened by a box blur of `radius` (two passes ≈ a soft edge). */
export function featherWeights(
  painted: Uint8ClampedArray,
  width: number,
  height: number,
  radius: number = FEATHER_PX,
): Float32Array {
  let weights = new Float32Array(width * height);
  for (let p = 0; p < weights.length; p++) weights[p] = painted[p * 4 + 3] >= PAINTED ? 1 : 0;
  if (radius <= 0) return weights;
  const blur = (src: Float32Array, horizontal: boolean): Float32Array<ArrayBuffer> => {
    const dst = new Float32Array(src.length);
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        let sum = 0;
        let count = 0;
        for (let k = -radius; k <= radius; k++) {
          const xx = horizontal ? x + k : x;
          const yy = horizontal ? y : y + k;
          if (xx < 0 || yy < 0 || xx >= width || yy >= height) continue;
          sum += src[yy * width + xx];
          count += 1;
        }
        dst[y * width + x] = sum / count;
      }
    }
    return dst;
  };
  weights = blur(blur(weights, true), false);
  return weights;
}

/**
 * Paste-back: the option over the base THROUGH the feathered mask. Where the weight is 0 the base pixel
 * is returned unchanged, so nothing outside the selection (and its feather) can change.
 */
export function compositeThroughMask(
  base: Uint8ClampedArray,
  option: Uint8ClampedArray,
  weights: Float32Array,
): Uint8ClampedArray {
  const out = new Uint8ClampedArray(base.length);
  for (let p = 0; p < weights.length; p++) {
    const w = weights[p];
    for (let c = 0; c < 4; c++) {
      const i = p * 4 + c;
      out[i] = w <= 0 ? base[i] : w >= 1 ? option[i] : Math.round(base[i] * (1 - w) + option[i] * w);
    }
  }
  return out;
}

/** Mean absolute RGB difference (0..1) between `a` and `b` over the painted pixels only. */
export function maskedMeanDiff(a: Uint8ClampedArray, b: Uint8ClampedArray, painted: Uint8ClampedArray): number {
  let sum = 0;
  let count = 0;
  for (let i = 0; i < a.length; i += 4) {
    if (painted[i + 3] < PAINTED) continue;
    sum += Math.abs(a[i] - b[i]) + Math.abs(a[i + 1] - b[i + 1]) + Math.abs(a[i + 2] - b[i + 2]);
    count += 3;
  }
  return count ? sum / count / 255 : 0;
}

/** True when an option left the selection as it was. */
export function changedNothing(
  base: Uint8ClampedArray,
  option: Uint8ClampedArray,
  painted: Uint8ClampedArray,
): boolean {
  return maskedMeanDiff(base, option, painted) < NO_CHANGE_THRESHOLD;
}

/** `$0.10` — two decimals, at least one cent shown. */
export function usd(amount: number): string {
  return `$${(Math.max(0, amount) || 0).toFixed(2)}`;
}

/** The prompt bar's price: `≈ $0.03`, or `3 options · ≈ $0.10` when several are drawn. */
export function priceText(amount: number | null, options: number): string {
  if (amount === null) return '';
  return options > 1 ? `${options} options · ≈ ${usd(amount)}` : `≈ ${usd(amount)}`;
}

/** The label a kept version gets: "no background", or the instruction trimmed to 24 characters. */
export function versionLabel(operation: string, instruction: string): string {
  if (operation === 'remove_background') return 'no background';
  const text = instruction.trim().replace(/\s+/g, ' ');
  if (!text) return operation === 'erase' ? 'erased' : 'edit';
  return text.length > 24 ? `${text.slice(0, 23).trimEnd()}…` : text;
}

/** The folder the editor keeps an image's history in: `<dir>/.flowpad-edits/<name>`. */
export function editsFolder(imagePath: string): string {
  const slash = imagePath.lastIndexOf('/');
  return `${imagePath.slice(0, slash)}/.flowpad-edits/${imagePath.slice(slash + 1)}`;
}
