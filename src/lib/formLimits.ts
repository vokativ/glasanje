/**
 * Input limits that guarantee the value fits its field on the official form at the
 * smallest permitted font (see pdf.ts), even for wide upper-case Cyrillic text (pattern ШАБЦДЋЉ with spaces, the widest letters).
 * The widest dataset station name (92 characters) is combined with the desired
 * location in the "city, country" field, so that limit leaves room for both.
 */
export const FORM_LIMITS = {
  fullName: 100,
  parentName: 60,
  serbianAddress: 80,
  desiredLocation: 80,
  email: 50,
  phone: 30,
} as const;
