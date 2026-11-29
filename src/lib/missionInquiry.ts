import type { PollingStation } from '../data/missions';
import { CURRENT_ELECTION_ID, MDULS_NOTICE_URL } from './deadline';
import { translateStaticText, type Script } from './script';
import { getWebmailLinks } from './share';
import { validateEmail } from './validators';

// Current election instructions, including Article 16 and the request deadline:
// https://mduls.gov.rs/obavestenja/obavestavaju-se-biraci-koji-imaju-boraviste-u-inostranstvu-o-ostvarivanju-birackog-prava-na-izborima-koji-ce-biti-odrzani-27-12-2026-godine/
// Use the already-resolved mission contact. This inquiry neither establishes
// election-recipient approval nor includes the applicant's personal form data.
//
// Notice Adaptation & Script Purity Contract:
// - When an official notice for the current election exists (yellow state), the inquiry acknowledges
//   that an announcement is already published on the mission website and asks whether the
//   general contact accepts requests or if another submission method is designated.
// - When no notice exists (red state), the inquiry asks when instructions will be published.
// - The body contains the MDULS notice URL (the only Latin text in the Cyrillic variant) and no
//   mission or applicant addresses.
export function buildMissionInquiryUrl(
  station: Pick<PollingStation, 'email' | 'electionContactApproval' | 'electionNotice'>,
  countryName: string,
  script: Script,
): string | null {
  const email = station.email.trim();
  if (station.electionContactApproval !== 'unconfirmed' || !validateEmail(email) || !countryName.trim()) {
    return null;
  }
  const t = (text: string) => translateStaticText(script, text);
  const subject = `${t('Upit o prijavi za glasanje — predsednički izbori 27.12.2026.')} — ${countryName}`;
  const body = [
    t('Poštovani,'),
    `${t('Državljanin/državljanka sam Republike Srbije. Država u kojoj boravim:')} ${countryName}.`,
    ...(station.electionNotice?.electionId === CURRENT_ELECTION_ID && station.electionNotice.url
      && station.electionNotice.emailStatus === 'email-extracted'
      ? [
          t('Upoznat/a sam sa zvaničnim obaveštenjem za predsedničke izbore 2026. godine na vašem sajtu. Molim vas da potvrdite na koju i-mejl adresu da pošaljem potpisan zahtev i priloge i da li je to adresa navedena u obaveštenju.'),
          t('Prema obaveštenju MDULS, na osnovu člana 16. Zakona o jedinstvenom biračkom spisku, rok za podnošenje zahteva je 5. decembar 2026. u ponoć po vremenu u Srbiji. Molim vas za uputstvo kako da podnesem zahtev u tom roku.'),
        ]
      : station.electionNotice?.electionId === CURRENT_ELECTION_ID && station.electionNotice.url
      ? [
          t('Upoznat/a sam sa zvaničnim obaveštenjem za predsedničke izbore 2026. godine na vašem sajtu. Kako u tekstu obaveštenja nije navedena posebna i-mejl adresa za prijem zahteva, molim vas za informaciju da li potpisan zahtev i priloge mogu poslati na ovu adresu ili postoji druga adresa/način za dostavljanje?'),
          t('Prema obaveštenju MDULS, na osnovu člana 16. Zakona o jedinstvenom biračkom spisku, rok za podnošenje zahteva je 5. decembar 2026. u ponoć po vremenu u Srbiji. Molim vas za uputstvo kako da podnesem zahtev u tom roku.'),
        ]
      : [
          t('Kada i gde će biti objavljeno uputstvo za prijavu za glasanje na predsedničkim izborima 27. decembra 2026. godine? Na koju i-mejl adresu mogu da pošaljem potpisan zahtev i priloge? Ako je uputstvo već objavljeno, molim vas za link.'),
          t('Prema obaveštenju MDULS, na osnovu člana 16. Zakona o jedinstvenom biračkom spisku, rok za podnošenje zahteva je 5. decembar 2026. u ponoć po vremenu u Srbiji. Molim vas za uputstvo kako da podnesem zahtev u tom roku.'),
        ]),
    // The official MDULS notice, so the mission can see the rule the voter relies on. The URL is
    // the only Latin text allowed inside the Cyrillic variant.
    `${t('Obaveštenje MDULS:')} ${MDULS_NOTICE_URL}`,
    t('Hvala i srdačan pozdrav.'),
  ].join('\r\n\r\n');
  return getWebmailLinks({ toEmail: email, subject, body }).mailto;
}
