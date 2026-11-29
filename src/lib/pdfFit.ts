/**
 * Pure text-fitting for fixed form fields. A value is wrapped to the field's
 * rule width and, if it is too tall for the space above its rule, the font is
 * reduced in steps down to a floor. When it still does not fit, `fits` is false and
 * the caller must fail visibly; text is never truncated.
 */
export interface FitRequest {
  text: string;
  maxWidth: number;
  /** Space from the field's rule up to the element above, minus the gap, in points. */
  maxHeight: number;
  maxSize: number;
  minSize: number;
  step?: number;
  /** Limit to one line (phone, e-mail). */
  singleLine?: boolean;
  /** Width of `text` at `size` points. */
  measure: (text: string, size: number) => number;
}

export interface FitResult {
  size: number;
  lineHeight: number;
  lines: string[];
  fits: boolean;
}

export const LINE_HEIGHT_FACTOR = 1.2;
/** Baseline distance above the rule, so descenders stay clear of the line. */
export const BASELINE_OFFSET = 3.5;
/** Height of tall letters above the baseline as a fraction of the font size. */
export const ASCENT_FACTOR = 0.75;

function wrap(text: string, maxWidth: number, size: number, measure: FitRequest['measure']): string[] {
  const lines: string[] = [];
  let current = '';
  const push = (piece: string) => {
    // A single word wider than the field is broken by character rather than overflowing.
    let rest = piece;
    while (measure(rest, size) > maxWidth && rest.length > 1) {
      // Binary search for the longest prefix that fits.
      let lo = 1;
      let hi = rest.length - 1;
      while (lo < hi) {
        const mid = Math.ceil((lo + hi) / 2);
        if (measure(rest.slice(0, mid), size) <= maxWidth) lo = mid;
        else hi = mid - 1;
      }
      const cut = lo;
      lines.push(rest.slice(0, cut));
      rest = rest.slice(cut);
    }
    current = rest;
  };
  for (const word of text.trim().split(/\s+/).filter(Boolean)) {
    const candidate = current ? `${current} ${word}` : word;
    if (measure(candidate, size) <= maxWidth) {
      current = candidate;
    } else {
      if (current) lines.push(current);
      current = '';
      push(word);
    }
  }
  if (current) lines.push(current);
  return lines;
}

export function neededHeight(lineCount: number, size: number): number {
  return BASELINE_OFFSET + (lineCount - 1) * size * LINE_HEIGHT_FACTOR + ASCENT_FACTOR * size;
}

export function fitText(request: FitRequest): FitResult {
  const step = request.step ?? 0.5;
  let result: FitResult = { size: request.minSize, lineHeight: request.minSize * LINE_HEIGHT_FACTOR, lines: [], fits: false };
  for (let size = request.maxSize; size >= request.minSize - 1e-9; size -= step) {
    const lines = request.singleLine ? [request.text.trim()] : wrap(request.text, request.maxWidth, size, request.measure);
    const widthOk = lines.every((line) => request.measure(line, size) <= request.maxWidth + 1e-9);
    const heightOk = neededHeight(lines.length, size) <= request.maxHeight + 1e-9;
    result = { size, lineHeight: size * LINE_HEIGHT_FACTOR, lines, fits: widthOk && heightOk };
    if (result.fits) return result;
  }
  return result;
}
