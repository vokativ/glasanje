import type { PointGroup } from 'signature_pad';

/**
 * Sizing helpers for the signature canvas. The canvas has a CSS (layout) size and a backing store
 * of that size times the device pixel ratio; the backing store must be re-derived whenever the
 * layout size or ratio changes, or the browser stretches it and the ink drifts from the finger.
 */

export interface CssSize {
  width: number;
  height: number;
}

export interface CanvasBacking {
  /** Backing-store size, i.e. the canvas `width`/`height` attributes. */
  width: number;
  height: number;
  /** Context scale mapping CSS px to backing px. Derived from the rounded backing size, so ink
   * lands exactly under the finger even when CSS size × ratio is fractional. */
  scaleX: number;
  scaleY: number;
}

/** Backing store for a canvas displayed at `css` size; null while it has no layout size. */
export function computeCanvasBacking(css: CssSize, devicePixelRatio: number): CanvasBacking | null {
  if (!(css.width > 0) || !(css.height > 0)) return null;
  const ratio = Math.max(devicePixelRatio || 1, 1);
  const width = Math.max(1, Math.round(css.width * ratio));
  const height = Math.max(1, Math.round(css.height * ratio));
  return { width, height, scaleX: width / css.width, scaleY: height / css.height };
}

/**
 * Re-fits recorded strokes from a canvas of size `from` to one of size `to`. The scale is uniform
 * (the smaller of the two axis ratios) and the result is centred, so a changed aspect ratio never
 * squashes or stretches the signature and it never leaves the canvas. Stroke widths scale with it.
 */
export function fitStrokes(groups: PointGroup[], from: CssSize, to: CssSize): PointGroup[] {
  if (!(from.width > 0) || !(from.height > 0) || !(to.width > 0) || !(to.height > 0)) return groups;
  const scale = Math.min(to.width / from.width, to.height / from.height);
  const offsetX = (to.width - from.width * scale) / 2;
  const offsetY = (to.height - from.height * scale) / 2;
  return groups.map((group) => ({
    ...group,
    dotSize: group.dotSize * scale,
    minWidth: group.minWidth * scale,
    maxWidth: group.maxWidth * scale,
    points: group.points.map((point) => ({
      ...point,
      x: point.x * scale + offsetX,
      y: point.y * scale + offsetY,
    })),
  }));
}
