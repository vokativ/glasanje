import { describe, expect, test } from 'bun:test';
import type { PointGroup } from 'signature_pad';
import { computeCanvasBacking, fitStrokes } from '../src/lib/signatureCanvas';

describe('computeCanvasBacking', () => {
  test('backing store is the layout size times the pixel ratio', () => {
    expect(computeCanvasBacking({ width: 480, height: 200 }, 3)).toEqual({
      width: 1440,
      height: 600,
      scaleX: 3,
      scaleY: 3,
    });
  });

  test('scale maps the fractional layout size exactly onto the rounded backing store', () => {
    // 328.8125 × 3 = 986.4375 → 986; scaling by the plain ratio would leave ink 0.4 px per
    // 329 px off at the right edge, so the scale must follow the backing size instead.
    const backing = computeCanvasBacking({ width: 328.8125, height: 200 }, 3)!;
    expect(backing.width).toBe(986);
    expect(backing.scaleX * 328.8125).toBeCloseTo(backing.width, 9);
    expect(backing.scaleY * 200).toBeCloseTo(backing.height, 9);
  });

  test('a missing or sub-1 ratio is treated as 1; no layout size yields nothing to size', () => {
    expect(computeCanvasBacking({ width: 300, height: 100 }, 0)?.width).toBe(300);
    expect(computeCanvasBacking({ width: 300, height: 100 }, 0.5)?.width).toBe(300);
    expect(computeCanvasBacking({ width: 0, height: 100 }, 2)).toBeNull();
    expect(computeCanvasBacking({ width: 300, height: 0 }, 2)).toBeNull();
  });
});

describe('fitStrokes', () => {
  const group = (points: Array<[number, number]>): PointGroup => ({
    dotSize: 2,
    minWidth: 1,
    maxWidth: 4,
    penColor: '#000',
    velocityFilterWeight: 0.7,
    compositeOperation: 'source-over',
    points: points.map(([x, y], i) => ({ x, y, pressure: 0.5, time: i })),
  });

  test('a wider canvas of the same height keeps scale and centres the signature', () => {
    const [fitted] = fitStrokes([group([[0, 0], [300, 200]])], { width: 300, height: 200 }, { width: 480, height: 200 });
    expect(fitted.points.map((p) => [p.x, p.y])).toEqual([[90, 0], [390, 200]]);
    expect([fitted.dotSize, fitted.minWidth, fitted.maxWidth]).toEqual([2, 1, 4]);
  });

  test('a narrower canvas shrinks uniformly instead of squashing, and stays inside', () => {
    const from = { width: 480, height: 200 };
    const to = { width: 240, height: 200 };
    const [fitted] = fitStrokes([group([[0, 0], [480, 200]])], from, to);
    const [a, b] = fitted.points;
    // uniform 0.5 scale: the stroke keeps its 2.4 aspect ratio and is centred vertically
    expect((b.x - a.x) / (b.y - a.y)).toBeCloseTo(2.4, 9);
    expect([a.x, a.y, b.x, b.y]).toEqual([0, 50, 240, 150]);
    expect([fitted.dotSize, fitted.minWidth, fitted.maxWidth]).toEqual([1, 0.5, 2]);
  });

  test('does not mutate its input and ignores degenerate sizes', () => {
    const input = [group([[10, 10]])];
    fitStrokes(input, { width: 100, height: 100 }, { width: 200, height: 50 });
    expect(input[0].points[0]).toMatchObject({ x: 10, y: 10 });
    expect(fitStrokes(input, { width: 0, height: 100 }, { width: 200, height: 50 })).toBe(input);
  });
});
