
/**
 * Fills the bundled application-template PDF entirely in the browser. Form
 * values and document images are embedded only in the returned bytes; this
 * module does not submit or otherwise transmit them.
 */

import { BASELINE_OFFSET, fitText } from './pdfFit';

export interface ApplicationFormData {
  fullName: string;
  parentName: string;
  jmbg: string;
  serbianAddress: string;
  stationName: string;
  desiredLocation?: string;
  signingDate: string;
  phone: string;
  email: string;
  signaturePngDataUrl: string;
  idDocumentDataUrl?: string; // Optional Page 2 passport/ID copy
}

// These static assets must remain compatible with the fixed field coordinates
// below: the first template page is the application form and Roboto supplies
// the Serbian glyphs that the generated entries require.

const TEMPLATE_URL = '/assets/Zahtev-za-glasanje-u-inostranstvu-2026-11-26-word.pdf';
const FONT_URL = '/assets/Roboto-Regular.ttf';

// Cache immutable asset bytes only. Never cache ApplicationFormData, which can
// contain identity and contact information.

type PdfAssets = { template: ArrayBuffer; font: ArrayBuffer };
let assetPromise: Promise<PdfAssets> | null = null;

/**
 * Share one in-flight request between startup preloading and an early export.
 * Keep successful bytes in this module's memory, not just the HTTP cache: a
 * later offline export must not need another fetch. Publish the pair only after
 * both bodies finish reading. Clear a rejection so reconnect/export can retry.
 * No application fields, signatures or ID images belong in this shared cache.
 */
function loadAssets(): Promise<PdfAssets> {
  if (!assetPromise) {
    assetPromise = (async () => {
      const [tplRes, fontRes] = await Promise.all([fetch(TEMPLATE_URL), fetch(FONT_URL)]);
      if (!tplRes.ok) throw new Error(`Неуспешно учитавање PDF шаблона: ${tplRes.statusText}`);
      if (!fontRes.ok) throw new Error(`Неуспешно учитавање фонта: ${fontRes.statusText}`);
      const [template, font] = await Promise.all([tplRes.arrayBuffer(), fontRes.arrayBuffer()]);
      return { template, font };
    })().catch(error => {
      assetPromise = null;
      throw error;
    });
  }
  return assetPromise;
}

/**
 * Loading a screen alone does not load its nested dynamic imports. Warm the
 * actual PDF engines as well as the form/font, without generating any personal
 * document. The browser's module cache reuses these exact imports in export.
 */
export async function preloadPdfResources(): Promise<void> {
  await Promise.all([loadAssets(), import('pdf-lib'), import('@pdf-lib/fontkit')]);
}


/**
 * Overlays supplied values onto the first page of the fixed template and
 * returns a standalone PDF. Coordinates are PDF points measured from the
 * lower-left; changing the template layout requires reviewing every placement.
 * Missing page/font/template compatibility therefore fails generation rather
 * than creating a plausibly incorrect official-looking form.
 */

export async function generateApplicationPdf(data: ApplicationFormData): Promise<Uint8Array> {
  const [{ template, font }, { PDFDocument, rgb }, { default: fontkit }] = await Promise.all([
    loadAssets(),
    import('pdf-lib'),
    import('@pdf-lib/fontkit'),
  ]);

  // updateMetadata:false keeps pdf-lib from adding Producer/Creator and dates; the
  // template carries only its title and no personal data.
  const pdfDoc = await PDFDocument.load(template, { updateMetadata: false });
  pdfDoc.registerFontkit(fontkit);
  const robotoFont = await pdfDoc.embedFont(font);

  const page1 = pdfDoc.getPages()[0];
  const black = rgb(0, 0, 0);

  // Every value is fitted to its field, never truncated: wrapped to the rule width
  // with the last line on the rule, the font shrinking in 0.5 pt steps to a floor
  // until the block fits the space up to the element above. A value that still does
  // not fit fails the export visibly (input limits in formLimits.ts prevent this).
  const measure = (text: string, size: number) => robotoFont.widthOfTextAtSize(text, size);
  const drawFitted = (
    label: string,
    text: string,
    x: number,
    ruleY: number,
    maxWidth: number,
    maxHeight: number,
    maxSize: number,
    minSize: number,
    mode: 'wrap' | 'single' | 'email' = 'wrap',
  ) => {
    if (!text.trim()) return;
    const fit = fitText({ text, maxWidth, maxHeight, maxSize, minSize, singleLine: mode === 'single', email: mode === 'email', measure });
    if (!fit.fits) {
      throw new Error(`Поље „${label}“ је предугачко да стане у образац. Скратите унос.`);
    }
    let y = ruleY + BASELINE_OFFSET + (fit.lines.length - 1) * fit.lineHeight;
    for (const line of fit.lines) {
      page1.drawText(line, { x, y, size: fit.size, font: robotoFont, color: black });
      y -= fit.lineHeight;
    }
  };

  // Placement mirrors the official MFA form (Word export, A4, 595.25 x 842 pt) in
  // PDF points from the lower-left; ruleY is the field's underline. A replacement
  // template needs every number below re-measured.
  const FIELD_X = 295; // 3 pt inside the rules, which span x = 292..533
  const FIELD_WIDTH = 235;
  const GAP = 2; // clearance below the element above a field
  const TITLE_BOTTOM = 673.4; // bottom of the last heading line
  const NAME_RULE = 607.5;
  const PARENT_RULE = 582.2;
  const JMBG_BOX = { x0: 291.62, pitch: 18.5, bottom: 529.8, height: 27.4 };
  const ADDRESS_RULE = 504.8;
  const CITY_RULE = 465.8;

  // 1. Име и презиме (room up to the heading, capped to stay beside its label)
  drawFitted('Име и презиме', data.fullName, FIELD_X, NAME_RULE, FIELD_WIDTH, Math.min(TITLE_BOTTOM - GAP - NAME_RULE, 38), 10, 7);

  // 2. Име једног родитеља (up to the name rule)
  drawFitted('Име једног родитеља', data.parentName, FIELD_X, PARENT_RULE, FIELD_WIDTH, NAME_RULE - GAP - PARENT_RULE, 10, 7);

  // 3. ЈМБГ: 13 cells, one digit per cell
  const jmbgY = JMBG_BOX.bottom + (JMBG_BOX.height - 7) / 2;
  data.jmbg.replace(/\D/g, '').split('').forEach((digit, index) => {
    page1.drawText(digit, { x: JMBG_BOX.x0 + 6.4 + index * JMBG_BOX.pitch, y: jmbgY, size: 10, font: robotoFont, color: black });
  });

  // 4. Адреса пребивалишта у Р. Србији (up to the bottom of the JMBG boxes)
  drawFitted('Адреса пребивалишта', data.serbianAddress, FIELD_X, ADDRESS_RULE, FIELD_WIDTH, JMBG_BOX.bottom - GAP - ADDRESS_RULE, 9, 7);

  // 5. Град, држава - где желим да гласам у иностранству (up to the address rule)
  const votingTarget = data.desiredLocation
    ? `${data.desiredLocation} (${data.stationName})`
    : data.stationName;
  drawFitted('Град, држава', votingTarget, FIELD_X, CITY_RULE, FIELD_WIDTH, ADDRESS_RULE - GAP - CITY_RULE, 9, 7);

  // Датум
  page1.drawText(data.signingDate, { x: 136, y: 341.3, size: 10, font: robotoFont, color: black });

  // Only a PNG data URL can occupy the signature box. An unreadable signature is
  // omitted after the embedding failure so one image does not prevent PDF export.

  // Потпис (PNG са потписом)
  if (data.signaturePngDataUrl && data.signaturePngDataUrl.startsWith('data:image/png;base64,')) {
    try {
      const signatureImage = await pdfDoc.embedPng(data.signaturePngDataUrl);
      const scaled = signatureImage.scale(0.24);
      // Ограничи максималну ширину/висину потписа
      const maxW = 150;
      const maxH = 50;
      let w = scaled.width;
      let h = scaled.height;
      if (w > maxW) {
        h = h * (maxW / w);
        w = maxW;
      }
      if (h > maxH) {
        w = w * (maxH / h);
        h = maxH;
      }
      page1.drawImage(signatureImage, { x: 347, y: 316.7, width: w, height: h });
    } catch (err) {
      console.warn('Грешка при уметању потписа у PDF:', err);
    }
  }

  // Контакт телефон: one line on the rule above its label.
  drawFitted('Контакт телефон', data.phone, 347, 257.0, 182, 40, 10, 6, 'single');
  // И-мејл: up to two lines at the normal size (after "@" first), shrinking only when they
  // do not fit; the block must stay 2 pt clear of the "(контакт телефон)" label above
  // (label bottom at y = 240.9).
  drawFitted('И-мејл', data.email, 347, 204.5, 182, 240.9 - GAP - 204.5, 10, 6, 'email');

  // A supplied ID image becomes a new PDF page, keeping it separate from the
  // application template rather than attempting to place it in a form field.

  // Опциона страна 2: Копија пасоша / личне карте
  if (data.idDocumentDataUrl) {
    const isPng = data.idDocumentDataUrl.startsWith('data:image/png;base64,');
    const isJpeg = data.idDocumentDataUrl.startsWith('data:image/jpeg;base64,');
    if (!isPng && !isJpeg) {
      // MIME prefixes are an input-format boundary. Reject unsupported images
      // before creating a document that merely appears to contain the attachment.

      throw new Error('Прилог личног документа мора бити JPG или PNG слика.');
    }

    let embeddedImage;
    try {
      embeddedImage = isPng
        ? await pdfDoc.embedPng(data.idDocumentDataUrl)
        : await pdfDoc.embedJpg(data.idDocumentDataUrl);
    } catch {
      throw new Error('Приложена слика документа не може да се угради у PDF. Изаберите другу JPG или PNG слику.');
    }

    const page2 = pdfDoc.addPage([595.3, 841.9]); // Standard A4
    // A4 points and margins are explicit so the copied document remains fully
    // visible; the image is never enlarged beyond its source dimensions.

    // Заглавље стране 2
    page2.drawText('КОПИЈА ИДЕНТИФИКАЦИОНОГ ДОКУМЕНТА (ПАСОШ / ЛИЧНА КАРТА)', {
      x: 50,
      y: 800,
      size: 11,
      font: robotoFont,
      color: rgb(0.2, 0.2, 0.2),
    });
    page2.drawText('Прилог уз Захтев за упис у бирачки списак податка да ће бирач гласати у иностранству', {
      x: 50,
      y: 785,
      size: 9,
      font: robotoFont,
      color: rgb(0.4, 0.4, 0.4),
    });

    // Скалирај слику да уредно стане на А4 (макс ширина 500, макс висина 700)
    const maxImgW = 500;
    const maxImgH = 700;
    let imgW = embeddedImage.width;
    let imgH = embeddedImage.height;

    const scale = Math.min(maxImgW / imgW, maxImgH / imgH, 1);
    imgW = imgW * scale;
    imgH = imgH * scale;

    const imgX = (595.3 - imgW) / 2;
    const imgY = 760 - imgH;

    page2.drawImage(embeddedImage, {
      x: imgX,
      y: imgY,
      width: imgW,
      height: imgH,
    });
  }

  return await pdfDoc.save();
}
