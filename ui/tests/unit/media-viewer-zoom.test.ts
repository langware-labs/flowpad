import { describe, expect, it } from 'vitest';
import { clampView, FIT, zoomAt, type Frame } from '@src/components/media-viewer/ZoomableImage';

// A tall image fitted into a wide area.
const FRAME: Frame = { width: 100, height: 600, areaWidth: 800, areaHeight: 600 };

describe('zooming and panning an image', () => {
  it('keeps the point under the pointer in place while zooming', () => {
    const view = zoomAt(FIT, 4, 20, 100, FRAME, 16);
    // The image point that was at (20, 100) is still there: 20 = x + 5 * 4, 100 = y + 25 * 4.
    expect(view.scale).toBe(4);
    expect(view.x).toBeCloseTo(0); // the width still fits, so it stays centred
    expect(view.y).toBe(-300);
  });

  it('centres an axis that still fits and stops a drag at the image edge', () => {
    const view = clampView({ scale: 4, x: 500, y: 5000 }, FRAME, 16);
    expect(view).toEqual({ scale: 4, x: 0, y: 900 });
  });

  it('never goes below fitted or above the limit', () => {
    expect(clampView({ scale: 0.2, x: 30, y: 30 }, FRAME, 16)).toEqual(FIT);
    expect(clampView({ scale: 99, x: 0, y: 0 }, FRAME, 16).scale).toBe(16);
  });
});
