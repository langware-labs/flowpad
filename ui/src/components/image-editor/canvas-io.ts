/** Browser pixel I/O for the smart image editor: load images as pixels, encode pixels as PNG. */
import { drawStroke } from '@src/components/image-annotator/draw';
import type { Stroke } from '@src/components/image-annotator/types';

import { withStateKey } from '@sdk/apps/page-key';

import { changedNothing, compositeThroughMask, maskToBlackWhite } from './image-edit-math';

export interface Pixels {
  width: number;
  height: number;
  data: Uint8ClampedArray;
}

function canvasOf(width: number, height: number): CanvasRenderingContext2D {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  return canvas.getContext('2d', { willReadFrequently: true })!;
}

/**
 * Load an image URL as pixels, scaled to `width`×`height` when given (an option the model drew at
 * another size is brought to the base's size). Fetched as a blob so the canvas is never tainted.
 */
export async function loadPixels(url: string, width?: number, height?: number): Promise<Pixels> {
  const response = await fetch(withStateKey(url), { credentials: 'include' });
  if (!response.ok) throw new Error(`Could not load the image (${response.status})`);
  const bitmap = await createImageBitmap(await response.blob());
  const w = width ?? bitmap.width;
  const h = height ?? bitmap.height;
  const ctx = canvasOf(w, h);
  ctx.drawImage(bitmap, 0, 0, w, h);
  bitmap.close();
  return { width: w, height: h, data: ctx.getImageData(0, 0, w, h).data };
}

function toCanvas(pixels: Pixels): HTMLCanvasElement {
  const ctx = canvasOf(pixels.width, pixels.height);
  ctx.putImageData(new ImageData(new Uint8ClampedArray(pixels.data), pixels.width, pixels.height), 0, 0);
  return ctx.canvas;
}

export function pixelsToPngBlob(pixels: Pixels): Promise<Blob> {
  return new Promise((resolve, reject) =>
    toCanvas(pixels).toBlob((blob) => (blob ? resolve(blob) : reject(new Error('PNG encode failed'))), 'image/png'),
  );
}

/** The painted strokes as an RGBA buffer at natural size (alpha > 0 where painted). */
export function paintStrokes(strokes: readonly Stroke[], width: number, height: number): Uint8ClampedArray {
  const ctx = canvasOf(width, height);
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  for (const stroke of strokes) drawStroke(ctx, { ...stroke, color: '#ffffff' });
  return ctx.getImageData(0, 0, width, height).data;
}

/** The mask PNG the backend takes, as a data URL: white where painted, black elsewhere. */
export function maskDataUrl(painted: Uint8ClampedArray, width: number, height: number): string {
  return toCanvas({ width, height, data: maskToBlackWhite(painted) }).toDataURL('image/png');
}

export interface PastedOption {
  blob: Blob;
  url: string;
  noChange: boolean;
}

/** Paste one drawn option back onto the base through the feathered mask (`weights`, computed once per edit). */
export async function pasteBack(
  base: Pixels,
  optionUrl: string,
  painted: Uint8ClampedArray,
  weights: Float32Array,
): Promise<PastedOption> {
  const option = await loadPixels(optionUrl, base.width, base.height);
  const data = compositeThroughMask(base.data, option.data, weights);
  const blob = await pixelsToPngBlob({ width: base.width, height: base.height, data });
  return { blob, url: URL.createObjectURL(blob), noChange: changedNothing(base.data, data, painted) };
}
