import { expect, test, describe } from 'bun:test';
import { COUNTRY_BY_CODE } from '../src/data/missions';
import {
  getStationElectionStatus,
  isElectionRecipientApproved,
  getApprovedRecipientBasis,
} from '../src/lib/stationElectionStatus';
import { buildRecipientPayloads } from '../src/lib/share';
import { buildMissionInquiryUrl } from '../src/lib/missionInquiry';
import { CURRENT_ELECTION_ID, MDULS_NOTICE_URL } from '../src/lib/deadline';

describe('Station Election Status (Yellow State)', () => {
  test('isElectionRecipientApproved returns true only for source-confirmed and operator-approved', () => {
    expect(isElectionRecipientApproved('source-confirmed')).toBe(true);
    expect(isElectionRecipientApproved('operator-approved')).toBe(true);
    expect(isElectionRecipientApproved('unconfirmed')).toBe(false);
    // @ts-expect-error testing arbitrary input
    expect(isElectionRecipientApproved('other')).toBe(false);
  });

  test('getStationElectionStatus returns approved for approved recipients regardless of notice', () => {
    expect(getStationElectionStatus({ electionContactApproval: 'source-confirmed' })).toBe('approved');
    expect(getStationElectionStatus({ electionContactApproval: 'operator-approved' })).toBe('approved');
    expect(getStationElectionStatus({
      electionContactApproval: 'operator-approved',
      electionNotice: {
        url: 'https://example.com',
        title: 'Notice',
        electionId: CURRENT_ELECTION_ID,
        electionYear: '2026',
        observedAt: '2026-09-16T01:00:00Z',
        emailStatus: 'no-email-extracted',
        emails: [],
      },
    })).toBe('approved');
  });

  test('getStationElectionStatus returns notice-no-email only when unconfirmed, current-election notice, and no-email-extracted', () => {
    const yellowStation = {
      electionContactApproval: 'unconfirmed' as const,
      electionNotice: {
        url: 'https://example.com/notice',
        title: 'Izbori 2026',
        electionId: CURRENT_ELECTION_ID,
        electionYear: '2026',
        observedAt: '2026-09-16T01:00:00Z',
        emailStatus: 'no-email-extracted' as const,
        emails: [],
      },
    };
    expect(getStationElectionStatus(yellowStation)).toBe('notice-no-email');

    // Past election year does not trigger yellow state
    expect(getStationElectionStatus({
      ...yellowStation,
      electionNotice: { ...yellowStation.electionNotice, electionId: '2022-parliamentary', electionYear: '2022' },
    })).toBe('unconfirmed');

    // Same-year notice of the earlier parliamentary election does not trigger yellow state
    expect(getStationElectionStatus({
      ...yellowStation,
      electionNotice: { ...yellowStation.electionNotice, electionId: '2026-parliamentary' },
    })).toBe('unconfirmed');

    // email-extracted without approval does not trigger yellow state
    expect(getStationElectionStatus({
      ...yellowStation,
      electionNotice: { ...yellowStation.electionNotice, emailStatus: 'email-extracted', emails: ['x@example.com'] },
    })).toBe('unconfirmed');

    // No notice remains unconfirmed
    expect(getStationElectionStatus({ electionContactApproval: 'unconfirmed' })).toBe('unconfirmed');
  });


  test('buildRecipientPayloads includes yellow warning for notice-no-email stations', () => {
    const payloads = buildRecipientPayloads({
      toEmail: 'general@embassy.example',
      electionContactApproval: 'unconfirmed',
      electionNotice: {
        url: 'https://example.com/notice',
        title: 'Izbori 2026',
        electionId: CURRENT_ELECTION_ID,
        electionYear: '2026',
        observedAt: '2026-09-16T01:00:00Z',
        emailStatus: 'no-email-extracted',
        emails: [],
      },
      isIdDocumentEmbedded: true,
      isWetInkSignature: false,
      subject: 'Prijava',
      body: 'Tekst',
      fullName: 'Petar Petrovic',
      script: 'latin',
    });

    expect(payloads.webShareInfo.text).toContain('nije navedena posebna i-mejl adresa');
    expect(payloads.webShareInfo.text).toContain('Preporučujemo da u poruci zatražite potvrdu prijema');
    expect(payloads.manualText).toContain('nije navedena posebna i-mejl adresa');
    expect(payloads.standardBody).toBe('Tekst\n\nS poštovanjem,\nPetar Petrovic');
  });

  test('buildMissionInquiryUrl adapts its question when an election notice exists', () => {
    const hercegNovi = {
      ...COUNTRY_BY_CODE.get('ME')!.stations.find((s) => s.id.includes('hercegnovi'))!,
      electionContactApproval: 'unconfirmed' as const,
      electionNotice: {
        url: 'https://example.com/notice', title: 'Predsednički izbori', electionId: CURRENT_ELECTION_ID,
        electionYear: '2026', observedAt: '2026-11-27T00:00:00Z', emailStatus: 'no-email-extracted' as const, emails: [],
      },
    };
    expect(getStationElectionStatus(hercegNovi)).toBe('notice-no-email');

    const latinInquiry = buildMissionInquiryUrl(hercegNovi, 'Crna Gora', 'latin');
    expect(latinInquiry).not.toBeNull();
    const latinBody = new URL(latinInquiry!).searchParams.get('body')!;
    expect(latinBody).toContain('Upoznat/a sam sa zvaničnim obaveštenjem za predsedničke izbore 2026.');
    expect(latinBody).toContain('da li potpisan zahtev i priloge mogu poslati na ovu adresu');
    expect(latinBody).not.toContain('Kada i gde će biti objavljeno uputstvo');

    const cyrillicInquiry = buildMissionInquiryUrl(hercegNovi, 'Црна Гора', 'cyrillic');
    expect(cyrillicInquiry).not.toBeNull();
    const cyrillicBody = new URL(cyrillicInquiry!).searchParams.get('body')!;
    expect(cyrillicBody).toContain('Упознат/а сам са званичним обавештењем за председничке изборе 2026.');
    expect(cyrillicBody).toContain('да ли потписан захтев и прилоге могу послати на ову адресу');
    expect(cyrillicBody).not.toContain('Када и где ће бити објављено упутство');

    // Cyrillic purity check: no Latin letters in body
    // Only the MDULS notice URL may be Latin.
    expect(/[A-Za-z]/u.test(cyrillicBody.replace(MDULS_NOTICE_URL, ''))).toBe(false);
    expect(cyrillicBody).toContain(MDULS_NOTICE_URL);
  });

  test('getApprovedRecipientBasis separates current-election notices from carried-over approvals', () => {
    const notice = {
      url: 'https://example.com/notice', title: 'Predsednički izbori', electionId: CURRENT_ELECTION_ID,
      electionYear: '2026', observedAt: '2026-11-27T00:00:00Z', emailStatus: 'email-extracted' as const,
      emails: ['izbori@mission.example'],
    };
    const email = 'Izbori@Mission.example';
    for (const electionContactApproval of ['source-confirmed', 'operator-approved'] as const) {
      expect(getApprovedRecipientBasis({ email, electionContactApproval })).toBe('previous-election');
      expect(getApprovedRecipientBasis({ email, electionContactApproval, electionNotice: notice })).toBe('current-notice');
      expect(getApprovedRecipientBasis({
        email, electionContactApproval, electionNotice: { ...notice, electionId: '2026-parliamentary' },
      })).toBe('previous-election');
      // A current notice naming a different address, or none, does not endorse this recipient.
      expect(getApprovedRecipientBasis({
        email, electionContactApproval, electionNotice: { ...notice, emails: ['izbori.other@mfa.rs'] },
      })).toBe('previous-election');
      expect(getApprovedRecipientBasis({
        email, electionContactApproval,
        electionNotice: { ...notice, emailStatus: 'no-email-extracted', emails: [] },
      })).toBe('previous-election');
    }
    expect(getApprovedRecipientBasis({ email, electionContactApproval: 'unconfirmed', electionNotice: notice })).toBeNull();
  });
});
