import { describe, expect, test } from 'bun:test';
import fs from 'fs';
import { PDFDocument } from 'pdf-lib';
import { fitText, neededHeight, wrapEmail, BASELINE_OFFSET } from '../src/lib/pdfFit';
import { generateApplicationPdf } from '../src/lib/pdf';
import { FORM_LIMITS } from '../src/lib/formLimits';

// Deterministic fake metrics: every character is 0.5 em wide.
const measure = (text: string, size: number) => text.length * size * 0.5;
const base = { maxWidth: 200, maxHeight: 23, maxSize: 9, minSize: 7, measure };

describe('fitText', () => {
  test('one short line keeps the maximum size and sits on the rule', () => {
    const r = fitText({ ...base, text: 'Булевар 1' });
    expect(r.fits).toBe(true);
    expect(r.size).toBe(9);
    expect(r.lines).toEqual(['Булевар 1']);
  });

  test('two lines at the maximum size when they fit the height', () => {
    const r = fitText({ ...base, text: 'aaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbb' }); // 21 chars = 94.5pt each at 9pt; wraps at 200? no
    const long = fitText({ ...base, maxWidth: 100, text: 'aaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbb' });
    expect(r.lines.length).toBe(1);
    expect(long.lines.length).toBe(2);
    expect(long.fits).toBe(true);
    expect(neededHeight(2, long.size)).toBeLessThanOrEqual(23);
  });

  test('long text shrinks in 0.5 pt steps until it fits the height', () => {
    // three lines do not fit 23 pt at 9 pt, but the text fits as two lines at 7 pt.
    const text = 'a'.repeat(20) + ' ' + 'b'.repeat(20) + ' ' + 'c'.repeat(6);
    const r = fitText({ ...base, maxWidth: 100, text });
    expect(r.fits).toBe(true);
    expect(r.size).toBeLessThan(9);
    expect((r.size * 2) % 1).toBe(0); // 0.5 pt steps
    for (const line of r.lines) expect(measure(line, r.size)).toBeLessThanOrEqual(100);
    expect(neededHeight(r.lines.length, r.size)).toBeLessThanOrEqual(23);
  });

  test('never exceeds the box: reports no fit at the floor instead of truncating', () => {
    const text = 'word '.repeat(60);
    const r = fitText({ ...base, text });
    expect(r.fits).toBe(false);
    expect(r.size).toBe(7);
    expect(r.lines.join(' ').replace(/\s+/g, '')).toBe(text.replace(/\s+/g, '')); // all text kept
  });

  test('an unbroken word wider than the field is split by character', () => {
    const r = fitText({ ...base, maxHeight: 40, text: 'x'.repeat(100) });
    for (const line of r.lines) expect(measure(line, r.size)).toBeLessThanOrEqual(200);
    expect(r.lines.join('')).toBe('x'.repeat(100));
  });

  test('single-line mode shrinks and never wraps', () => {
    const r = fitText({ text: 'a'.repeat(60), maxWidth: 182, maxHeight: 40, maxSize: 10, minSize: 6, singleLine: true, measure });
    expect(r.lines.length).toBe(1);
    expect(measure(r.lines[0], r.size)).toBeLessThanOrEqual(182);
    expect(r.size).toBeGreaterThanOrEqual(6);
    expect(BASELINE_OFFSET).toBeGreaterThan(0);
  });
});

describe('e-mail fitting', () => {
  const email = (text: string) => fitText({ text, maxWidth: 182, maxHeight: 34.4, maxSize: 10, minSize: 6, email: true, measure });
  // fake metrics: 5 pt per character at 10 pt, so a 182 pt rule holds 36 characters at 10 pt

  test('a typical address stays on one line at 10 pt', () => {
    const r = email('milica.djordjevic@example.org');
    expect(r.lines).toEqual(['milica.djordjevic@example.org']);
    expect(r.size).toBe(10);
  });

  test('a long address breaks after "@" at 10 pt instead of shrinking', () => {
    const r = email('aleksandar.jovanovic.petrovic@example-mail.com');
    expect(r.size).toBe(10);
    expect(r.lines).toEqual(['aleksandar.jovanovic.petrovic@', 'example-mail.com']);
    expect(r.fits).toBe(true);
  });

  test('a local part wider than the rule breaks before a dot', () => {
    const lines = wrapEmail('aleksandar.jovanovic.petrovic.milosevic.stamenkovic@example.com', 182, 10, measure);
    expect(lines.length).toBeGreaterThanOrEqual(2);
    for (const line of lines) expect(measure(line, 10)).toBeLessThanOrEqual(182);
    expect(lines.join('')).toBe('aleksandar.jovanovic.petrovic.milosevic.stamenkovic@example.com');
    expect(lines.slice(1).filter((l) => !l.startsWith('.') && !lines[lines.indexOf(l) - 1].endsWith('@'))).toEqual([]);
  });

  test('the 50-character worst case fits within two lines at 10 pt', () => {
    const r = email('aleksandar.jovanovic.petrovic.milosevic@example-mail.com'.slice(0, 50));
    expect(r.fits).toBe(true);
    expect(r.lines.length).toBeLessThanOrEqual(2);
    expect(r.size).toBe(10);
  });

  test('nothing exceeds its box: width, two lines, and the height above the rule', () => {
    for (const text of ['a@b.co', 'x'.repeat(30) + '@' + 'y'.repeat(40) + '.com', 'p.'.repeat(40) + '@example-mail.com', 'z'.repeat(120) + '@m.rs']) {
      const r = email(text);
      expect(r.lines.length).toBeLessThanOrEqual(2);
      if (r.fits) {
        for (const line of r.lines) expect(measure(line, r.size)).toBeLessThanOrEqual(182);
        expect(neededHeight(r.lines.length, r.size)).toBeLessThanOrEqual(34.4);
        expect(r.size).toBeGreaterThanOrEqual(6);
      }
    }
    // two lines at 10 pt leave clearance under the label: 23 pt needed of 34.4 available
    expect(neededHeight(2, 10)).toBeLessThan(34.4 - 2);
  });

  test('an address that cannot fit in two lines at the floor is reported, not truncated', () => {
    const r = email('z'.repeat(200) + '@m.rs');
    expect(r.fits).toBe(false);
  });
});

describe('generated PDF', () => {
  const stubFetch = () => {
    const original = globalThis.fetch;
    globalThis.fetch = (async (url: string | URL | Request) => {
      const buf = fs.readFileSync(`public${new URL(String(url), 'http://x').pathname}`);
      return { ok: true, statusText: '', arrayBuffer: async () => buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength) } as unknown as Response;
    }) as typeof fetch;
    return () => { globalThis.fetch = original; };
  };
  const worst = {
    fullName: 'Ш'.repeat(FORM_LIMITS.fullName), parentName: 'Ш'.repeat(FORM_LIMITS.parentName), jmbg: '0101990710008',
    serbianAddress: 'Ш'.repeat(FORM_LIMITS.serbianAddress), stationName: 'Амбасада Републике Србије (Демократска Република Конго) (покрива Централноафричка Република)',
    desiredLocation: 'Ш'.repeat(FORM_LIMITS.desiredLocation), signingDate: '29.11.2026.', phone: '+'.padEnd(FORM_LIMITS.phone, '9'),
    email: 'aleksandar.jovanovic.petrovic@example-mail.com'.slice(0, FORM_LIMITS.email), signaturePngDataUrl: '',
  };

  test('maximum permitted input lengths fit every field', async () => {
    const restore = stubFetch();
    try {
      // Word-like text (spaces every few letters) at the limits must not throw.
      const spaced = (n: number) => 'Шабцд '.repeat(Math.ceil(n / 6)).slice(0, n).trim();
      const bytes = await generateApplicationPdf({
        ...worst, fullName: spaced(FORM_LIMITS.fullName), parentName: spaced(FORM_LIMITS.parentName),
        serbianAddress: spaced(FORM_LIMITS.serbianAddress), desiredLocation: spaced(FORM_LIMITS.desiredLocation),
      });
      expect(new TextDecoder().decode(bytes.slice(0, 5))).toBe('%PDF-');
    } finally { restore(); }
  });

  test('an unbroken over-long value fails visibly instead of being truncated', async () => {
    const restore = stubFetch();
    try {
      await expect(generateApplicationPdf({ ...worst, serbianAddress: 'Ш'.repeat(400) })).rejects.toThrow('предугачко');
    } finally { restore(); }
  });

  test('the output keeps the form page size and adds no producer, creator, author or dates', async () => {
    const restore = stubFetch();
    try {
      const bytes = await generateApplicationPdf({ ...worst, fullName: 'Петар Петровић', parentName: 'Милош', serbianAddress: 'Београд', desiredLocation: '', email: 'p@example.com', phone: '+381601234567' });
      const doc = await PDFDocument.load(bytes, { updateMetadata: false });
      expect(doc.getProducer()).toBeUndefined();
      expect(doc.getCreator()).toBeUndefined();
      expect(doc.getAuthor()).toBeUndefined();
      expect(doc.getCreationDate()).toBeUndefined();
      expect(doc.getModificationDate()).toBeUndefined();
      expect(doc.getTitle()).toBe('Захтев за упис у бирачки списак податка да ће бирач гласати у иностранству');
      const { width, height } = doc.getPage(0).getSize();
      expect(width).toBeCloseTo(595.25, 1);
      expect(height).toBeCloseTo(842, 1);
    } finally { restore(); }
  });
});
