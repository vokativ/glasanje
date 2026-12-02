"""Regression contracts for evidence extraction, source attribution, and promotion safety.

These fixtures keep unverified, hidden, stale, or misattributed contact details from
crossing the discovery-to-override boundary.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DISCOVERY_SCRIPT = REPOSITORY_ROOT / "scripts" / "discover_election_contacts.py"
REVIEW_SCRIPT = REPOSITORY_ROOT / "scripts" / "review_election_candidates.py"
PROMOTION_SCRIPT = REPOSITORY_ROOT / "scripts" / "promote_election_contacts.py"


def load_script_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


DISCOVERY = load_script_module("election_contact_discovery_for_tests", DISCOVERY_SCRIPT)
COMMON = load_script_module("election_notice_common_for_tests", REPOSITORY_ROOT / "scripts/election_contact_common.py")


class ElectionContactPipelineTests(unittest.TestCase):
    def test_covering_approval_guard_blocks_new_errors_and_reports_unchanged_history(self):
        parent = {"id": "parent", "isResident": True, "email": "vote@example.org", "electionContactApproval": "unconfirmed"}
        child = {"id": "child", "isResident": False, "coveringStationId": "parent", "email": "vote@example.org", "electionContactApproval": "operator-approved"}
        def document(*stations):
            return {"countries": [{"stations": list(stations)}]}
        current = document(parent, child)
        with self.assertRaisesRegex(COMMON.ValidationError, "establish the parent's"):
            COMMON.validate_covering_recipient_approvals(current, document(parent))
        warnings = COMMON.validate_covering_recipient_approvals(current, current)
        self.assertEqual(len(warnings), 1)
        self.assertIn("unchanged historical inconsistency", warnings[0])
        with self.assertRaises(COMMON.ValidationError):
            COMMON.validate_covering_recipient_approvals(document(parent, {**child, "email": "new@example.org"}), current)
        approved_parent = {**parent, "electionContactApproval": "operator-approved"}
        self.assertEqual(COMMON.validate_covering_recipient_approvals(document(approved_parent, child), current), [])
        with self.assertRaises(COMMON.ValidationError):
            COMMON.validate_covering_recipient_approvals(current, document(approved_parent, child))
        # Separate offices/consulates can have their own evidence and mailbox.
        office = {"id": "office", "isResident": True, "email": "office@example.org", "electionContactApproval": "operator-approved"}
        self.assertEqual(COMMON.validate_covering_recipient_approvals(document(parent, office), {}), [])

    def test_build_blocks_changed_dependent_under_unconfirmed_parent_before_writing(self) -> None:
        # Reproduce the maintained-relationship route that once approved a
        # dependent before its parent. Both generated artifacts must survive a
        # failed build unchanged, including the historical published recipient.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "data").mkdir()
            (root / "src/data").mkdir(parents=True)
            for name in ("mfa_representations.json", "missions_canonical.json", "overrides.json", "official_coverage_relationships.json"):
                shutil.copyfile(REPOSITORY_ROOT / "data" / name, root / "data" / name)
            public_ts = root / "src/data/missions.ts"
            public_ts.write_text("// existing public output\n")
            canonical = root / "data/missions_canonical.json"
            before = canonical.read_bytes()
            relationships_path = root / "data/official_coverage_relationships.json"
            relationships = json.loads(relationships_path.read_text())
            relationship = next(r for r in relationships["relationships"] if r["coveredStationId"] == "st-nonres-ge")
            relationship["electionEmail"] = "changed@example.org"
            relationship["approval"] = "operator-approved"
            relationships_path.write_text(json.dumps(relationships))
            result = subprocess.run(
                [sys.executable, str(REPOSITORY_ROOT / "scripts/build_canonical_dataset.py")],
                cwd=root, capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("st-nonres-ge has unconfirmed covering mission st-am-emb-main", result.stderr)
            self.assertEqual(canonical.read_bytes(), before)
            self.assertEqual(public_ts.read_text(), "// existing public output\n")

    def test_mfa_http_mission_links_are_acquired_over_https(self) -> None:
        # Actual directory structure: the visible label is HTTPS but the href
        # is HTTP. Keep acquisition and subsequent redirects HTTPS-only.
        for country, host in [("AT", "salzburg.mfa.gov.rs"), ("ME", "podgorica.mfa.gov.rs")]:
            with self.subTest(country=country):
                station = DISCOVERY.Station(country, "mission", host)
                html = (
                    f'<a href="http://www.{host}/">https://{host}</a>'
                    '<a href="http://unrelated.example/">Other mission</a>'
                    f'<a href="http://user:pass@{host}/">Credentials</a>'
                    f'<a href="http://{host}:8080/">Nonstandard port</a>'
                ).encode()
                tasks = DISCOVERY.linked_mission_tasks(html, country, (station,), "https://www.mfa.gov.rs/directory")
                self.assertEqual([task.url for task in tasks], [f"https://www.{host}/"])
                self.assertEqual(tasks[0].stations, (station,))

    def test_maintained_notice_metadata_does_not_require_archived_evidence_or_grant_approval(self) -> None:
        canonical = {"countries": [{"stations": [{"id": "sydney"}]}]}
        notice = {
            "url": "https://canberra.mfa.gov.rs/notice", "title": "Joint election notice",
            "electionId": COMMON.CURRENT_ELECTION_ID, "electionYear": "2026", "observedAt": "2026-09-01T00:00:00Z",
            "emailStatus": "email-extracted", "emails": ["izbori.sydney@mfa.rs"],
            "electionContactApproval": "source-confirmed",
        }
        result = COMMON.maintained_election_notices({"sydney": {"electionNotice": notice}}, canonical)
        self.assertEqual(result["sydney"]["url"], notice["url"])
        self.assertNotIn("electionContactApproval", result["sydney"])
        self.assertEqual(result["sydney"]["emails"], ["izbori.sydney@mfa.rs"])
        # Current-election notices need their visible submission addresses exactly when an email was extracted.
        for invalid in (
            {k: v for k, v in notice.items() if k != "emails"},
            {**notice, "emails": []},
            {**notice, "emails": ["not an address"]},
            {**notice, "emails": ["a@mfa.rs", "A@MFA.RS"]},
            {**notice, "emails": "izbori@mfa.rs"},
            {**notice, "emailStatus": "no-email-extracted"},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(COMMON.ValidationError):
                COMMON.maintained_election_notices({"sydney": {"electionNotice": invalid}}, canonical)
        no_email = {**notice, "emailStatus": "no-email-extracted", "emails": []}
        self.assertEqual(COMMON.maintained_election_notices({"sydney": {"electionNotice": no_email}}, canonical)["sydney"]["emails"], [])
        for field, value in [
            ("url", "javascript:alert(1)"), ("url", "https://user:password@example.org/notice"),
            ("title", ""), ("electionYear", "current"), ("observedAt", "2099-01-01T00:00:00Z"),
            ("observedAt", "2026-09-01"), ("emailStatus", "approved"),
        ]:
            with self.subTest(field=field, value=value), self.assertRaises(COMMON.ValidationError):
                COMMON.maintained_election_notices({"sydney": {"electionNotice": {**notice, field: value}}}, canonical)
        with self.assertRaises(COMMON.ValidationError):
            COMMON.maintained_election_notices({"unknown": {"electionNotice": notice}}, canonical)
        # Same-year notice of another election is valid history but never public;
        # a notice without an election ID, or with a year that contradicts it, is invalid.
        parliamentary = {**notice, "electionId": "2026-parliamentary"}
        self.assertEqual(COMMON.maintained_election_notices({"sydney": {"electionNotice": parliamentary}}, canonical), {})
        for invalid in ({k: v for k, v in notice.items() if k != "electionId"}, {**notice, "electionId": "2025-presidential"}):
            with self.assertRaises(COMMON.ValidationError):
                COMMON.maintained_election_notices({"sydney": {"electionNotice": invalid}}, canonical)

    def test_build_retains_maintained_notices_without_archive_and_resolves_covering_missions(self) -> None:
        # Exercise the actual build with a disposable copy, including the no-archive path.
        # This proves publication behavior, not the real-world validity of a notice.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "data").mkdir()
            for name in ("mfa_representations.json", "missions_canonical.json", "overrides.json", "official_coverage_relationships.json"):
                shutil.copyfile(REPOSITORY_ROOT / "data" / name, root / "data" / name)
            def build():
                subprocess.run([sys.executable, str(REPOSITORY_ROOT / "scripts/build_canonical_dataset.py")], cwd=root, check=True, capture_output=True)
                return {s["id"]: s for c in json.loads((root / "data/missions_canonical.json").read_text())["countries"] for s in c["stations"]}
            # Maintained notices of the earlier parliamentary election are not published; give the
            # disposable copy current-election notices for the stations this test inspects.
            path = root / "data/overrides.json"
            overrides = json.loads(path.read_text())
            current_notice = {
                "url": "https://canberra.mfa.gov.rs/notice", "title": "Predsednički izbori",
                "electionId": COMMON.CURRENT_ELECTION_ID, "electionYear": "2026",
                "observedAt": "2026-11-27T00:00:00Z", "emailStatus": "email-extracted",
                "emails": ["izbori.canberra@mfa.rs"],
            }
            for station_id in ("st-au-emb-main", "st-se-emb-main"):
                overrides["missionOverrides"].setdefault(station_id, {})["electionNotice"] = current_notice
            overrides["missionOverrides"].setdefault("st-am-emb-main", {}).update(
                electionNoticeStatus="not-published", electionNoticeElectionId="2026-parliamentary",
            )
            path.write_text(json.dumps(overrides))
            original = json.loads((root / "data/missions_canonical.json").read_text())
            built = build()
            # Luanda's published notice is the presidential one; its parliamentary notice is history only.
            self.assertEqual(built["st-ao-emb-main"]["electionNotice"]["electionId"], COMMON.CURRENT_ELECTION_ID)
            self.assertNotIn("electionNoticeStatus", built["st-am-emb-main"])
            maintained = json.loads((root / "data/overrides.json").read_text())["missionOverrides"]
            excluded = {
                station_id
                for station_id, patch in maintained.items()
                if isinstance(patch, dict) and patch.get("_excludeFromPublic") is True
            }
            for country in original["countries"]:
                for station in country["stations"]:
                    if station["id"] in excluded:
                        self.assertNotIn(station["id"], built)
                        continue
                    self.assertEqual(
                        {k: v for k, v in station.items() if k not in {"electionNotice", "electionNoticeStatus"}},
                        {k: v for k, v in built[station["id"]].items() if k not in {"electionNotice", "electionNoticeStatus"}},
                    )
            self.assertNotIn("st-fr-emb-main-info", built)
            self.assertNotIn("st-nonres-mc-info", built)
            self.assertNotIn("info@ccserbie.com", {station["email"] for station in built.values()})
            self.assertEqual(
                built["st-nonres-mc-paris-mfa-gov-rs"]["coveringStationId"],
                "st-fr-emb-main-paris-mfa-gov-rs",
            )
            self.assertEqual(
                built["st-nonres-mc-paris-mfa-gov-rs"]["email"],
                "predsednicki.izbori-pariz@mfa.rs",
            )
            self.assertEqual(built["st-nonres-nz"]["electionNotice"], built["st-au-emb-main"]["electionNotice"])
            self.assertEqual(built["st-mt-emb-main"]["email"], "srb.office.valletta@mfa.rs")
            self.assertEqual(built["st-au-cons-sidnej"]["email"], "srb.cons.sydney@mfa.rs")
            for station_id, baseline_email in [
                ("st-lv-emb-main-srb-emb-latvia", "srb.emb.latvia@mfa.rs"),
                ("st-lv-emb-main-stockholm-mfa-gov-rs", "srb.emb.sweden@mfa.rs"),
            ]:
                station = built[station_id]
                self.assertFalse(station["isResident"])
                self.assertEqual(station["coverageSourceEmail"], baseline_email)
                self.assertEqual(station["coveringStationId"], "st-se-emb-main")
                self.assertEqual(station["email"], built["st-se-emb-main"]["email"])
                self.assertEqual(station["electionNotice"], built["st-se-emb-main"]["electionNotice"])
            # A maintained station notice takes precedence over a crawled one and
            # over its covering mission, without altering the selected recipient.
            shutil.copyfile(REPOSITORY_ROOT / "data/election_candidates.json", root / "data/election_candidates.json")
            overrides = json.loads(path.read_text())
            for station_id in ("st-cy-emb-main", "st-nonres-nz"):
                overrides["missionOverrides"].setdefault(station_id, {})["electionNotice"] = {
                    **built["st-au-emb-main"]["electionNotice"], "url": "https://canberra.mfa.gov.rs/selected-notice",
                }
            path.write_text(json.dumps(overrides))
            rebuilt = build()
            for station_id in ("st-cy-emb-main", "st-nonres-nz"):
                self.assertEqual(rebuilt[station_id]["electionNotice"]["url"], "https://canberra.mfa.gov.rs/selected-notice")
                self.assertEqual(rebuilt[station_id]["email"], built[station_id]["email"])
                self.assertEqual(rebuilt[station_id]["electionContactApproval"], built[station_id]["electionContactApproval"])

    def test_long_notice_keeps_year_context_above_both_mailboxes(self) -> None:
        # Ljubljana's notice places its year well before the submission list.
        body = (
            '<html><body><main><h1>Izbori 2026 — prijavljivanje za glasanje</h1><article>'
            '<p>Za izbore 2026 zahtev se dostavlja ambasadi.</p>'
            + '<p>Uz potpisan zahtev priložite kopiju dokumenta.</p>' * 30
            + '<p>Popunjen zahtev može se dostaviti:</p>'
            '<p>putem elektronske pošte: consular@example.org i embassy@example.org</p>'
            '</article></main></body></html>'
        )
        payload = self._run_discovery_fixture("2026-parliamentary", body)
        self.assertEqual({item["email"] for item in payload["candidates"]}, {
            "consular@example.org", "embassy@example.org",
        })
        self.assertEqual(payload["notices"][0]["emailStatus"], "email-extracted")

    def test_notice_without_email_is_retained_as_public_evidence_not_a_recipient(self) -> None:
        payload = self._run_discovery_fixture("2026-presidential", '''
            <html><body><main><h1>Raspisivanje predsedničkih izbora</h1>
            <p>Za predsedničke izbore 2026 birači mogu podneti zahtev za glasanje u inostranstvu.</p>
            <footer>Kontakt: footer@example.org</footer></main></body></html>
        ''')
        self.assertEqual(payload["candidates"], [])
        notice = payload["notices"][0]
        self.assertEqual(notice["emailStatus"], "no-email-extracted")
        self.assertEqual(notice["emails"], [])
        self.assertIn(notice["sourceId"], payload["sources"])
        canonical = {"countries": [{"countryCode": "AT", "stations": [{
            "id": "embassy-vienna", "website": "https://vienna.mfa.gov.rs", "isResident": True,
        }]}]}
        public = COMMON.public_election_notices(payload, canonical)["embassy-vienna"]
        self.assertEqual(public["url"], notice["sourceUrl"])
        self.assertEqual(public["emails"], [])
        self.assertNotIn("electionContactApproval", public)
        self.assertEqual(public["electionId"], "2026-presidential")
        payload["sources"][notice["sourceId"]]["text"] += ' injected text'
        with self.assertRaises(COMMON.ValidationError):
            COMMON.public_election_notices(payload, canonical)

    def test_crawled_public_notice_carries_its_visible_submission_addresses(self) -> None:
        payload = self._run_discovery_fixture("2026-presidential", '''
            <html><body><main><h1>Prijava za glasanje na predsedničkim izborima</h1>
            <p>Za predsedničke izbore 2026 zahtev se šalje na izbori.vienna@example.org.</p>
            </main></body></html>
        ''')
        canonical = {"countries": [{"countryCode": "AT", "stations": [{
            "id": "embassy-vienna", "website": "https://vienna.mfa.gov.rs", "isResident": True,
        }]}]}
        public = COMMON.public_election_notices(payload, canonical)["embassy-vienna"]
        self.assertEqual(public["emailStatus"], "email-extracted")
        self.assertEqual(public["emails"], ["izbori.vienna@example.org"])

    def test_same_year_parliamentary_page_is_not_a_presidential_notice(self) -> None:
        body = '''
            <html><body><main><h1>Izbori za narodne poslanike</h1>
            <p>Za izbore 2026 koji će se održati 25. oktobra 2026. zahtev se šalje na izbori@example.org.</p>
            </main></body></html>
        '''
        parliamentary = self._run_discovery_fixture("2026-parliamentary", body)
        self.assertEqual(len(parliamentary["candidates"]), 1)
        presidential = self._run_discovery_fixture("2026-presidential", body)
        self.assertEqual(presidential["notices"], [])
        self.assertEqual(presidential["candidates"], [])
        # An already archived parliamentary artifact never yields current public notices.
        canonical = {"countries": [{"countryCode": "AT", "stations": [{
            "id": "embassy-vienna", "website": "https://vienna.mfa.gov.rs", "isResident": True,
        }]}]}
        self.assertEqual(COMMON.public_election_notices(parliamentary, canonical), {})

    def test_notice_detection_excludes_listing_competition_and_old_election(self) -> None:
        for body in (
            '<h1>Aktuelnosti</h1><p>Izbori 2026</p>',
            '<h1>Konkurs za dijasporu 2026</h1><p>Komisija bira projekte.</p>',
            '<h1>Izbori za predsednika Portugala 2026</h1><p>Rezultati izbora.</p>',
            '<h1>Izbori 2023</h1><p>Glasanje 2023</p><aside>Izbori 2026</aside>',
        ):
            with self.subTest(body=body):
                self.assertIsNone(DISCOVERY.extract_html_notice(
                    f'<html><body><main>{body}</main></body></html>'.encode(), '2026'
                ))

    def test_incidental_image_link_is_not_crawled_as_a_webpage(self) -> None:
        station = DISCOVERY.Station('TR', 'st-tr', 'ankara.mfa.gov.rs')
        task = DISCOVERY.PageTask('https://ankara.mfa.gov.rs/', 'TR', (station,), 0)
        links = DISCOVERY.mission_links(b'''
            <a href="/sites/tr-mfa/files/2026-03/mfa%20obavestenje%202.jpg">Obavestenje</a>
            <a href="/mediji/izbori-2026">Izbori 2026</a>
        ''', task, '2026')
        self.assertEqual([link.url for link in links], ['https://ankara.mfa.gov.rs/mediji/izbori-2026'])

    def test_joint_notice_with_postal_code_takes_its_kind_from_the_heading(self) -> None:
        # Canberra/Sydney: the kind is only in the heading, the target year is in the
        # deadline paragraph, and Sydney's postcode (NSW 2025) reads as another year.
        payload = self._run_discovery_fixture("2026-presidential", '''
            <html><body><main><h1>ПРЕДСЕДНИЧКИ ИЗБОРИ – ПРИЈАВЉИВАЊЕ ЗА ГЛАСАЊЕ У ИНОСТРАНСТВУ</h1>
            <p>Држављани Републике Србије са бирачким правом, који на дан гласања бораве у иностранству,
            могу поднети захтев за гласање у иностранству до 5. децембра 2026. године.</p>
            <p>Пријава се доставља на следећи начин:</p>
            <p>- лично у Генералном конзулату у Сиднеју (12 Trelawney St, Woollahra, Sydney, NSW 2025)</p>
            <p>- електронским путем на имејл: consular.canberra@mfa.rs, односно srb.cons.sydney@mfa.rs</p>
            </main></body></html>
        ''')
        notice = payload["notices"][0]
        self.assertEqual(notice["emailStatus"], "email-extracted")
        self.assertEqual(notice["emails"], ["consular.canberra@mfa.rs", "srb.cons.sydney@mfa.rs"])

    def test_parliamentary_notices_naming_the_president_are_not_presidential_notices(self) -> None:
        # Sydney/Lisbon (September): the President is the actor calling a parliamentary election.
        # Vukovar (September): parliamentary heading with a stray "presidential elections" sentence.
        bodies = (
            '<h1>ОБАВЕШТЕЊЕ О ПРИЈАВИ ЗА ГЛАСАЊЕ У ИНОСТРАНСТВУ</h1>'
            '<p>Председник Републике Србије Александар Вучић донео је Одлуку о расписивању избора за народне '
            'посланике Народне скупштине Републике Србије, који су заказани за 25. октобар 2026. године.</p>'
            '<p>Пријаву за гласање у иностранству послати на srb.cons.sydney@mfa.rs.</p>',
            '<h1>OБАВЕШТЕЊЕ - ИЗБОРИ ЗА НАРОДНЕ ПОСЛАНИКЕ</h1>'
            '<p>Рок за подношење захтева да се у јединствени бирачки списак упише податак да ће бирач на '
            'предстојећим председничким изборима гласати у иностранству истиче 03. октобра 2026. године.</p>',
        )
        previous_kind = DISCOVERY.target_election_kind
        DISCOVERY.target_election_kind = 'presidential'
        try:
            for body in bodies:
                with self.subTest(body=body[:40]):
                    self.assertIsNone(DISCOVERY.extract_html_notice(
                        f'<html><body><main>{body}</main></body></html>'.encode(), '2026'
                    ))
            current = DISCOVERY.extract_html_notice(
                '<html><body><main><h1>Обавештење о пријави за гласање у иностранству</h1>'
                '<p>За гласање у иностранству на изборима за председника Републике Србије, који су заказани '
                'за 27. децембар 2026. године, потребно је поднети пријаву.</p></main></body></html>'.encode(),
                '2026',
            )
            # Vienna's FAQ page: the heading has the year only; the body names the election.
            vienna = DISCOVERY.extract_html_notice(
                '<html><body><main><h1>ИЗБОРИ 2026</h1><p>Избори ће бити одржани 27. децембра 2026. године.</p>'
                '<p>Пријава за гласање у иностранству доставља се електронским путем, искључиво на наменски '
                'отворену адресу izbori.bec@mfa.rs</p></main></body></html>'.encode(),
                '2026',
            )
        finally:
            DISCOVERY.target_election_kind = previous_kind
        self.assertIsNotNone(current)
        self.assertEqual(vienna["emails"], ["izbori.bec@mfa.rs"])

    def test_card_link_and_cyrillic_label_are_followed_but_language_switcher_is_not(self) -> None:
        station = DISCOVERY.Station('AT', 'st-at', 'vienna.mfa.gov.rs')
        task = DISCOVERY.PageTask('https://vienna.mfa.gov.rs/', 'AT', (station,), 0)
        links = DISCOVERY.mission_links('''
            <a class="language-link" hreflang="sr-Latn"
               href="/lat/mediji/aktivnosti/predsednicki-izbori-prijavljivanje-za-glasanje-u-inostranstvu">Latinica</a>
            <div class="banner">
              <a class="link link--absolute" href="https://vienna.mfa.gov.rs/gradjani/najcesca-pitanja-0">https://vienna.mfa.gov.rs/gradjani/najcesca-pitanja-0 </a>
              <div class="banner__info"><h4 class="banner__title">ПРЕДСЕДНИЧКИ ИЗБОРИ 2026</h4><div>ПРИЈАВА ЗА ГЛАСАЊЕ</div></div>
            </div>
            <a href="/gradjani/usluge/prijava-boravka">Председнички избори</a>
            <a href="/gradjani/usluge/putne-isprave">Путне исправе</a>
        '''.encode(), task, '2026')
        self.assertEqual(
            [link.url for link in links],
            [
                'https://vienna.mfa.gov.rs/gradjani/najcesca-pitanja-0',
                'https://vienna.mfa.gov.rs/gradjani/usluge/prijava-boravka',
            ],
        )
        self.assertIn('ПРЕДСЕДНИЧКИ ИЗБОРИ 2026', links[0].title_hint)

    def test_depth_limit_is_reported_only_for_an_unexplored_election_link(self) -> None:
        news_only = self._run_discovery_fixture(
            "2026-presidential",
            '<html><body><main><h1>Vesti</h1><a href="/mediji/najave-i-obavestenja/poseta-delegacije">Poseta delegacije</a></main></body></html>',
            max_depth=0,
            return_report=True,
        )
        self.assertEqual(news_only["counts"].get("depth-limited", 0), 0)
        election_link = self._run_discovery_fixture(
            "2026-presidential",
            '<html><body><main><h1>Vesti</h1><a href="/mediji/aktivnosti/predsednicki-izbori-2026">Predsednički izbori</a></main></body></html>',
            max_depth=0,
            return_report=True,
        )
        self.assertEqual(election_link["counts"].get("depth-limited"), 1)

    # Only an address visibly presented as an election-registration contact is evidence;
    # hidden markup and mismatched mailto links must not create a public candidate.

    def test_generic_or_non_election_html_yields_no_candidate(self) -> None:
        title, _, evidence = DISCOVERY.extract_html_evidence(
            """
            <html><head><title>Kontakt ambasade</title></head><body>
              <main><p>Za opšta pitanja pišite na info@vienna.mfa.gov.rs.</p></main>
              <p>Radno vreme konzularnog odeljenja je od 9 do 15 časova.</p>
            </body></html>
            """.encode("utf-8")
        )

        self.assertEqual(title, "Kontakt ambasade")
        self.assertEqual(evidence, [])

    def test_discovery_keeps_only_visible_election_email_evidence(self) -> None:
        title, _, evidence = DISCOVERY.extract_html_evidence(
            """
            <html><head><title>Kontakt</title></head><body>
              <h1>Obaveštenje o parlamentarnim izborima</h1>
              <p>Za opšta pitanja pišite na info@vienna.mfa.gov.rs.</p>
              <p>Za glasanje u inostranstvu, prijavu za izbore pošaljite na
                 izbori.vienna@mfa.gov.rs.</p>
              <p>Izbori su važni.
                 <form><input value="skriveni.izbori@mfa.gov.rs"></form>
              </p>
              <script>const email = "skripta.izbori@mfa.gov.rs";</script>
            """.encode("utf-8")
        )

        self.assertEqual(title, "Obaveštenje o parlamentarnim izborima")
        self.assertEqual(
            [(item.email, item.quote) for item in evidence],
            [
                (
                    "izbori.vienna@mfa.gov.rs",
                    "Za glasanje u inostranstvu, prijavu za izbore pošaljite na izbori.vienna@mfa.gov.rs.",
                )
            ],
        )

    def test_discovery_excludes_hidden_dom_election_contacts(self) -> None:
        _, _, evidence = DISCOVERY.extract_html_evidence(
            """
            <html><body><main>
              <p hidden>Za glasanje u inostranstvu pišite na hidden@mfa.gov.rs.</p>
              <p aria-hidden="true">Za izbore pišite na aria-hidden@mfa.gov.rs.</p>
              <p style="display: none">Za prijavu za izbore pišite na css-hidden@mfa.gov.rs.</p>
              <p style="visibility: hidden">Za glasanje u inostranstvu pišite na invisible@mfa.gov.rs.</p>
            </main></body></html>
            """.encode("utf-8")
        )

        self.assertEqual(evidence, [])

    def test_discovery_rejects_visible_mailbox_linked_to_a_different_mailto_target(self) -> None:
        _, _, evidence = DISCOVERY.extract_html_evidence(
            """
            <html><body><main>
              <p>Za glasanje u inostranstvu pišite na
                <a href="mailto:izbori.bukurest@mfa.gov.rs">izbori.temisvar@mfa.gov.rs</a>.
              </p>
            </main></body></html>
            """.encode("utf-8")
        )

        self.assertEqual(evidence, [])

    def test_discovery_decodes_cloudflare_protected_address_and_ignores_invisible_characters(self) -> None:
        # Structure of Kuwait's X post: the link itself carries data-cfemail.
        _, _, evidence = DISCOVERY.extract_html_evidence(
            """
            <html><body><main>
              <p>Za glasanje u inostranstvu pišite na
                <a href="/cdn-cgi/l/email-protection" class="__cf_email__"
                   data-cfemail="14677166767f7b7a6e7f63547379757d783a777b79">[email&#160;protected]</a>.</p>
              <p>Za prijavu za izbore pišite i na izbo&shy;ri\u200b.beograd@mfa.gov.rs.</p>
            </main></body></html>
            """.encode("utf-8")
        )

        self.assertEqual([item.email for item in evidence], ["izbori.beograd@mfa.gov.rs", "serbkonzkw@gmail.com"])

    def test_discovery_never_reads_lookalike_letters_as_a_latin_mailbox(self) -> None:
        for spelling in ("izb\u043eri@mfa.gov.rs", "\u212aonsul@mfa.gov.rs", "\uff49zbori@mfa.gov.rs"):
            with self.subTest(spelling):
                self.assertEqual(DISCOVERY.extract_visible_emails(f"Za izbore pišite na {spelling}."), [])
        self.assertEqual(
            DISCOVERY.lookalike_mailboxes("Za izbore pišite na izb\u043eri@mfa.gov.rs."),
            {"izbori@mfa.gov.rs": {"izb\u043eri@mfa.gov.rs"}},
        )

    def test_discovery_accepts_a_mailto_with_subject_or_to_parameter_for_the_visible_address(self) -> None:
        for href in ("mailto:izbori@mfa.gov.rs?subject=Prijava", "mailto:?to=izbori@mfa.gov.rs"):
            with self.subTest(href):
                _, _, evidence = DISCOVERY.extract_html_evidence(
                    f'<main><p>Za glasanje u inostranstvu pišite na <a href="{href}">izbori@mfa.gov.rs</a>.</p></main>'.encode("utf-8")
                )
                self.assertEqual([item.email for item in evidence], ["izbori@mfa.gov.rs"])

    # Election context is attached to the local notice group, so an archival notice on
    # the same page cannot lend its mailbox or year to the current-election candidate.

    def test_discovery_binds_sibling_notice_context_without_crossing_notice_groups(self) -> None:
        payload = self._run_discovery_fixture(
            election_id="2026-parliamentary",
            notice_html="""
                <html><head><title>Kontakt</title></head><body><main>
                  <div class="notice">
                    <h2>Obaveštenje o parlamentarnim izborima 2026. godine</h2>
                    <p>Za prijavu pišite na
                      <a href="mailto:izbori.vienna@mfa.gov.rs">izbori.vienna@mfa.gov.rs</a>.</p>
                  </div>
                  <div class="notice">
                    <h2>Arhivsko obaveštenje o izborima 2022. godine</h2>
                    <p>Za prijavu pišite na
                      <a href="mailto:embsrbag@yahoo.com">embsrbag@yahoo.com</a>.</p>
                  </div>
                </main></body></html>
            """,
        )

        candidates = payload["candidates"]
        self.assertEqual([candidate["email"] for candidate in candidates], ["izbori.vienna@mfa.gov.rs"])
        self.assertIn("2026", candidates[0]["electionContext"])


    def test_discovery_binds_nested_div_notice_card_to_its_current_year_heading(self) -> None:
        payload = self._run_discovery_fixture(
            election_id="2026-parliamentary",
            notice_html="""
                <html><head><title>Kontakt</title></head><body><main>
                  <div class="notice-card">
                    <div class="notice-heading">
                      <h2>Obaveštenje o parlamentarnim izborima 2026. godine</h2>
                    </div>
                    <div class="notice-body">
                      <p>Za prijavu pišite na
                        <a href="mailto:izbori.vienna@mfa.gov.rs">izbori.vienna@mfa.gov.rs</a>.</p>
                    </div>
                  </div>
                  <div class="notice-card">
                    <div class="notice-heading">
                      <h2>Arhivsko obaveštenje o izborima 2022. godine</h2>
                    </div>
                    <div class="notice-body">
                      <p>Za prijavu pišite na
                        <a href="mailto:embsrbag@yahoo.com">embsrbag@yahoo.com</a>.</p>
                    </div>
                  </div>
                </main></body></html>
            """,
        )

        candidates = payload["candidates"]
        self.assertEqual([candidate["email"] for candidate in candidates], ["izbori.vienna@mfa.gov.rs"])
        self.assertIn("2026", candidates[0]["electionContext"])
        self.assertNotIn("2022", candidates[0]["electionContext"])

    def test_discovery_carries_page_year_context_when_quote_and_title_omit_it(self) -> None:
        payload = self._run_discovery_fixture(
            election_id="2026-parliamentary",
            notice_html="""
                <html><head><title>Glasanje iz Čikaga</title></head><body>
                  <h1>Glasanje iz Čikaga</h1>
                  <main>
                    <p>Obaveštenje o parlamentarnim izborima 2026. godine.</p>
                    <p>Ovo obaveštenje sadrži dodatne praktične informacije za birače.</p>
                    <p>Birači koji žive u inostranstvu mogu pripremiti dokumenta blagovremeno.</p>
                    <p>Dodatne informacije o radnom vremenu misije objavljene su na istoj
                    stranici.</p>
                    <p>Pristup prostorijama misije je opisan radi lakšeg planiranja.</p>
                    <p>Za glasanje u inostranstvu, prijavu za izbore pošaljite na
                    izbori.vienna@mfa.gov.rs.</p>
                  </main>
                </body></html>
            """,
        )

        candidate = payload["candidates"][0]
        self.assertNotIn("2026", candidate["title"])
        self.assertNotIn("2026", candidate["sourceQuote"])
        self.assertIn("2026", candidate["electionContext"])
        source = payload["sources"][candidate["sourceId"]]
        self.assertEqual(candidate["sourceChain"][-1], source["sourceUrl"])
        self.assertIn(candidate["sourceQuote"], source["text"])

    def test_discovery_rejects_generic_contact_from_current_year_main(self) -> None:
        payload = self._run_discovery_fixture(
            election_id="2026-parliamentary",
            notice_html="""
                <html><head><title>Izbori 2026</title></head><body><main>
                  <p>Obaveštenje o parlamentarnim izborima 2026. godine.</p>
                  <p>Informacije za birače nalaze se na sajtu misije.</p>
                  <p>Radno vreme misije je objavljeno na sajtu.</p>
                  <p>Pristup prostorijama je moguć uz prethodnu najavu.</p>
                  <p>Za opšta pitanja pišite na info@vienna.mfa.gov.rs.</p>
                </main></body></html>
            """,
        )

        self.assertEqual(payload["candidates"], [])

    def test_discovery_rejects_ungrouped_historic_mailbox_from_mixed_page(self) -> None:
        payload = self._run_discovery_fixture(
            election_id="2026-parliamentary",
            notice_html="""
                <html><head><title>Izbori 2026</title></head><body><main>
                  <p>Obaveštenje o parlamentarnim izborima 2026. godine.</p>
                  <p>Arhivsko obaveštenje o izborima 2022. godine.</p>
                  <p>Arhivska napomena za birače.</p>
                  <p>Informacije o radnom vremenu misije.</p>
                  <p>Informacije o pristupu prostorijama.</p>
                  <p>Za glasanje u inostranstvu prijavu pošaljite na
                     embsrbag@yahoo.com.</p>
                </main></body></html>
            """,
        )

        self.assertEqual(payload["candidates"], [])

    def test_discovery_excludes_historic_notice_from_current_election_run(self) -> None:
        payload = self._run_discovery_fixture(
            election_id="2026-parliamentary",
            notice_html="""
                <html><head><title>Izbori 2022</title></head><body>
                  <h1>Obaveštenje o izborima 3. aprila 2022. godine</h1>
                  <p>Za glasanje u inostranstvu, prijavu za izbore pošaljite na
                     embsrbag@yahoo.com.</p>
                </body></html>
            """,
        )

        self.assertEqual(payload["electionId"], "2026-parliamentary")
        self.assertEqual(payload["candidates"], [])

    def test_discovery_rejects_historic_mailbox_on_mixed_current_page(self) -> None:
        payload = self._run_discovery_fixture(
            election_id="2026-parliamentary",
            notice_html="""
                <html><head><title>Izbori 2026</title></head><body><main>
                  <article>
                    <h2>Obaveštenje o parlamentarnim izborima 2026. godine</h2>
                    <p>Za glasanje u inostranstvu prijavu pošaljite na
                       izbori.vienna@mfa.gov.rs.</p>
                  </article>
                  <article>
                    <h2>Arhivsko obaveštenje o izborima 2022. godine</h2>
                    <p>Za glasanje u inostranstvu prijavu pošaljite na
                       embsrbag@yahoo.com.</p>
                  </article>
                </main></body></html>
            """,
        )

        candidates = payload["candidates"]
        self.assertEqual([candidate["email"] for candidate in candidates], ["izbori.vienna@mfa.gov.rs"])
        self.assertIn("2026", candidates[0]["electionContext"])

    def test_discovery_records_current_year_in_election_candidate_evidence(self) -> None:
        payload = self._run_discovery_fixture(
            election_id="2026-parliamentary",
            notice_html="""
                <html><head><title>Izbori 2026</title></head><body>
                  <h1>Obaveštenje o parlamentarnim izborima 2026. godine</h1>
                  <p>Za glasanje u inostranstvu na parlamentarnim izborima 2026,
                     prijavu pošaljite na izbori.vienna@mfa.gov.rs.</p>
                </body></html>
            """,
        )

        candidates = payload["candidates"]
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate["electionYear"], "2026")
        self.assertEqual(candidate["electionId"], "2026-parliamentary")
        self.assertIn("2026", candidate["title"])
        self.assertIn("2026", candidate["electionContext"])
        self.assertIn("2026", candidate["sourceQuote"])


    # A shared mission page is fetched once, but each candidate retains the country
    # chain that attributed that source to its particular station.

    def test_discovery_attributes_shared_roma_notice_mailboxes_to_their_stations(self) -> None:
        italy_country_url = "https://www.mfa.gov.rs/spoljna-politika/bilateralna-saradnja/italija/ambasade-konzulati"
        malta_country_url = "https://www.mfa.gov.rs/spoljna-politika/bilateralna-saradnja/malta/ambasade-konzulati"
        notice_url = "https://roma.mfa.gov.rs/konzularne-usluge/izbori"
        italy = DISCOVERY.Station("IT", "st-it-emb-main", "roma.mfa.gov.rs", "izbori.rim@mfa.rs")
        malta = DISCOVERY.Station("MT", "st-mt-emb-main", "roma.mfa.gov.rs", "srb.office.valletta@mfa.rs")
        italy_task = DISCOVERY.PageTask(
            notice_url,
            "IT",
            (italy,),
            0,
            source_chain=(DISCOVERY.INDEX_URLS[0], italy_country_url, notice_url),
        )
        malta_task = DISCOVERY.PageTask(
            notice_url,
            "MT",
            (malta,),
            0,
            source_chain=(DISCOVERY.INDEX_URLS[0], malta_country_url, notice_url),
        )
        fetch_calls: list[list[str]] = []

        def fetch_many(urls, *_args):
            requested = list(urls)
            fetch_calls.append([url for url, _ in requested])
            return [
                (
                    url,
                    DISCOVERY.Response(
                        url,
                        "text/html",
                        (
                            b"""
                            <h1>Izbori 2026</h1>
                            <p>Za glasanje u Italiji 2026 prijavu posaljite na izbori.rim@mfa.rs.</p>
                            <p>Za glasanje na Malti 2026 prijavu posaljite na srb.office.valletta@mfa.rs.</p>
                            """
                            if url == notice_url
                            else b"<html></html>"
                        ),
                    ),
                )
                for url, _ in requested
            ]

        with tempfile.TemporaryDirectory() as directory:
            temporary_directory = Path(directory)
            output = temporary_directory / "candidates.json"
            missions = temporary_directory / "missions.json"
            state = temporary_directory / "crawl-state.json"
            report = temporary_directory / "crawl-report.json"
            registry = temporary_directory / "registry.json"
            overrides = temporary_directory / "overrides.json"
            self._write_json(missions, {"countries": []})
            self._write_json(
                registry,
                [
                    {"country": "Italy", "url": "/spoljna-politika/bilateralna-saradnja/italija/ambasade-konzulati"},
                    {"country": "Malta", "url": "/spoljna-politika/bilateralna-saradnja/malta/ambasade-konzulati"},
                ],
            )
            self._write_json(overrides, {"missionOverrides": {}})
            with (
                mock.patch.object(
                    DISCOVERY,
                    "load_stations",
                    return_value=(
                        {
                            DISCOVERY.normalized_name("Italy"): "IT",
                            DISCOVERY.normalized_name("Malta"): "MT",
                        },
                        {"IT": (italy,), "MT": (malta,)},
                    ),
                ),
                mock.patch.object(
                    DISCOVERY,
                    "country_links",
                    side_effect=lambda _html, index_url, *_args: (
                        {italy_country_url: {"IT"}, malta_country_url: {"MT"}}
                        if index_url == DISCOVERY.INDEX_URLS[0]
                        else {}
                    ),
                ),
                mock.patch.object(
                    DISCOVERY,
                    "linked_mission_tasks",
                    side_effect=lambda _html, country_code, *_args: [
                        italy_task if country_code == "IT" else malta_task
                    ],
                ),
                mock.patch.object(DISCOVERY, "mission_links", return_value=[]),
                mock.patch.object(DISCOVERY, "fetch_many", side_effect=fetch_many),
                mock.patch.object(
                    DISCOVERY.sys,
                    "argv",
                    [
                        str(DISCOVERY_SCRIPT),
                        "--election-id",
                        "2026-parliamentary",
                        "--election-year",
                        "2026",
                        "--mode",
                        "full",
                        "--missions",
                        str(missions),
                        "--registry",
                        str(registry),
                        "--state",
                        str(state),
                        "--report",
                        str(report),
                        "--overrides",
                        str(overrides),
                        "--output",
                        str(output),
                        "--max-hosts",
                        "0",
                        "--max-pages",
                        "20",
                    ],
                ),
            ):
                self.assertEqual(DISCOVERY.main(), 0)

            candidates = self._read_json(output)["candidates"]

        self.assertEqual(
            {(candidate["email"], candidate["countryCode"], candidate["stationId"]) for candidate in candidates},
            {
                ("izbori.rim@mfa.rs", "IT", "st-it-emb-main"),
                ("srb.office.valletta@mfa.rs", "MT", "st-mt-emb-main"),
            },
        )
        self.assertEqual(
            {candidate["stationId"]: candidate["sourceChain"] for candidate in candidates},
            {
                "st-it-emb-main": [DISCOVERY.INDEX_URLS[0], italy_country_url, notice_url],
                "st-mt-emb-main": [DISCOVERY.INDEX_URLS[0], malta_country_url, notice_url],
            },
        )
        self.assertEqual(sum(fetch_calls, []).count(notice_url), 1)

    # Discovery artifacts must not overwrite crawler inputs: a failed invocation must
    # leave the operator-owned override document intact.

    def test_discovery_refuses_overrides_as_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "overrides.json"
            baseline = {"missionOverrides": {"station": {"electionEmail": "preserve@example.test"}}}
            self._write_json(output, baseline)

            result = subprocess.run(
                [
                    sys.executable,
                    str(DISCOVERY_SCRIPT),
                    "--election-id",
                    "parliamentary-2026",
                    "--output",
                    str(output),
                    "--overrides",
                    str(output),
                ],
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 2)
            self.assertIn("must not alias a crawler input", result.stderr)
            self.assertEqual(self._read_json(output), baseline)

    # Promotion is the trust boundary. A new override needs source-checked review tied
    # to the selected evidence; historic approvals, incomplete packets, and partial
    # batches cannot authorize a changed contact.

    def test_source_checked_primary_review_promotes_a_new_station_email(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = self._write_v2_promotion_fixture(Path(directory))
            self._import_primary_accept(paths, "embassy-vienna")

            result = self._run_promotion(paths, "--station", "embassy-vienna")

            self.assertEqual(result.returncode, 0, result.stderr)
            override = self._read_json(paths["overrides"])["missionOverrides"]["embassy-vienna"]
            provenance = override["_electionContactProvenance"]
            self.assertEqual(override["electionEmail"], "izbori.vienna@mfa.gov.rs")
            self.assertEqual(provenance["schemaVersion"], 2)
            self.assertEqual(provenance["candidateId"], "embassy-vienna-2026-election-contact")
            self.assertNotIn("humanApprovals", provenance)

    def test_historical_human_ledger_does_not_authorize_changed_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = self._write_v2_promotion_fixture(Path(directory), historical_authority=True)
            baseline = self._read_json(paths["overrides"])
            report = paths["report"]

            self._write_empty_reviews(paths)
            result = self._run_promotion(paths, "--dry-run", "--report", str(report))

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self._read_json(report)["eligibleStationIds"], [])
            self.assertEqual(self._read_json(paths["overrides"]), baseline)

    def test_packet_export_holds_quote_without_exact_visible_mailbox(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = self._write_v2_promotion_fixture(Path(directory))
            baseline = self._read_json(paths["overrides"])
            candidates = self._read_json(paths["candidates"])
            candidate = candidates["candidates"][0]
            candidate["sourceQuote"] = "Obaveštenje o izborima 2026. opisuje podnošenje prijave."
            candidate["quote"] = candidate["sourceQuote"]
            self._write_json(paths["candidates"], candidates)

            self._assert_unreviewable_packet_is_held(paths, baseline)

    def test_packet_export_holds_source_from_another_mission(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = self._write_v2_promotion_fixture(Path(directory))
            baseline = self._read_json(paths["overrides"])
            candidates = self._read_json(paths["candidates"])
            candidate = candidates["candidates"][0]
            source = candidates["sources"].pop(candidate["sourceId"])
            source_url = "https://belgrade.mfa.gov.rs/konzularne-usluge/izbori"
            source["sourceUrl"] = source_url
            source["finalUrl"] = source_url
            candidate["sourceId"] = hashlib.sha256(
                json.dumps(
                    {"sourceUrl": source_url, "textSha256": source["textSha256"]},
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode("utf-8")
            ).hexdigest()
            candidate["sourceChain"][-1] = source_url
            candidates["sources"][candidate["sourceId"]] = source
            self._write_json(paths["candidates"], candidates)

            self._assert_unreviewable_packet_is_held(paths, baseline)

    def test_selected_batch_does_not_apply_when_one_group_is_held(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = self._write_v2_promotion_fixture(Path(directory), include_second_station=True)
            self._import_primary_accept(paths, "embassy-vienna")
            baseline = self._read_json(paths["overrides"])

            result = self._run_promotion(
                paths,
                "--station",
                "embassy-vienna",
                "--station",
                "consulate-salzburg",
            )

            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertEqual(self._read_json(paths["overrides"]), baseline)

    def _run_discovery_fixture(
        self,
        election_id: str,
        notice_html: str,
        *,
        max_depth: int | None = None,
        return_report: bool = False,
    ) -> dict[str, object]:
        country_url = "https://www.mfa.gov.rs/spoljna-politika/bilateralna-saradnja/austrija/ambasade-konzulati"
        notice_url = "https://vienna.mfa.gov.rs/konzularne-usluge/izbori"
        station = DISCOVERY.Station("AT", "embassy-vienna", "vienna.mfa.gov.rs")
        notice_task = DISCOVERY.PageTask(
            notice_url,
            "AT",
            (station,),
            0,
            source_chain=(DISCOVERY.INDEX_URLS[0], country_url, notice_url),
        )
        responses = iter(
            (
                lambda urls: [
                    (url, DISCOVERY.Response(url, "text/html", b"<html></html>"))
                    for url, _ in urls
                ],
                lambda urls: [
                    (country_url, DISCOVERY.Response(country_url, "text/html", b"<h1>Austria</h1>"))
                ],
                lambda urls: [
                    (notice_url, DISCOVERY.Response(notice_url, "text/html", notice_html.encode("utf-8")))
                ],
            )
        )

        def fetch_many(urls, *_args):
            return next(responses)(list(urls))

        with tempfile.TemporaryDirectory() as directory:
            temporary_directory = Path(directory)
            output = temporary_directory / "candidates.json"
            missions = temporary_directory / "missions.json"
            state = temporary_directory / "crawl-state.json"
            report = temporary_directory / "crawl-report.json"
            registry = temporary_directory / "registry.json"
            overrides = temporary_directory / "overrides.json"
            self._write_json(missions, {"countries": []})
            self._write_json(
                registry,
                [{"country": "Austria", "url": "/spoljna-politika/bilateralna-saradnja/austrija/ambasade-konzulati"}],
            )
            self._write_json(overrides, {"missionOverrides": {}})
            with (
                mock.patch.object(
                    DISCOVERY,
                    "load_stations",
                    return_value=({DISCOVERY.normalized_name("Austria"): "AT"}, {"AT": (station,)}),
                ),
                mock.patch.object(DISCOVERY, "country_links", return_value={country_url: {"AT"}}),
                mock.patch.object(DISCOVERY, "linked_mission_tasks", return_value=[notice_task]),
                (
                    mock.patch.object(DISCOVERY, "mission_links", return_value=[])
                    if max_depth is None
                    else mock.patch.object(DISCOVERY, "mission_links", wraps=DISCOVERY.mission_links)
                ),
                mock.patch.object(DISCOVERY, "fetch_many", side_effect=fetch_many),
                mock.patch.object(
                    DISCOVERY.sys,
                    "argv",
                    [
                        str(DISCOVERY_SCRIPT),
                        "--election-id",
                        election_id,
                        "--election-year",
                        "2026",
                        "--mode",
                        "full",
                        "--missions",
                        str(missions),
                        "--registry",
                        str(registry),
                        "--state",
                        str(state),
                        "--report",
                        str(report),
                        "--overrides",
                        str(overrides),
                        "--output",
                        str(output),
                        "--max-hosts",
                        "0",
                        "--max-pages",
                        "20",
                        *(["--max-depth", str(max_depth)] if max_depth is not None else []),
                    ],
                ),
            ):
                self.assertEqual(DISCOVERY.main(), 0)
            return self._read_json(report if return_report else output)
    def _write_v2_promotion_fixture(
        self,
        directory: Path,
        *,
        include_second_station: bool = False,
        historical_authority: bool = False,
    ) -> dict[str, Path]:
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        election_id = "2026-parliamentary"
        index_url = "https://www.mfa.gov.rs/diplomatsko-konzularna-predstavnistva"
        country_url = f"{index_url}/austrija"
        sources: dict[str, dict[str, str]] = {}
        candidates: list[dict[str, str]] = []

        def add_source(source_url: str, text: str) -> str:
            text_sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
            source_id = hashlib.sha256(
                json.dumps(
                    {"sourceUrl": source_url, "textSha256": text_sha256},
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode("utf-8")
            ).hexdigest()
            sources[source_id] = {
                "sourceUrl": source_url,
                "finalUrl": source_url,
                "fetchedAt": now,
                "bodySha256": text_sha256,
                "textSha256": text_sha256,
                "text": text,
                "extractorVersion": "1",
            }
            return source_id

        index_source_id = add_source(index_url, "Diplomatsko-konzularna predstavništva: Austrija.")
        country_source_id = add_source(
            country_url,
            "Austrija: Ambasada Republike Srbije u Beču.",
        )

        def add_candidate(station_id: str, host: str, email: str, city: str) -> None:
            source_url = f"https://{host}/konzularne-usluge/izbori"
            source_quote = (
                f"Za glasanje u inostranstvu na izborima 2026, prijavu pošaljite na {email}."
            )
            source_id = add_source(
                source_url,
                f"Ambasada Republike Srbije u {city}. Obaveštenje o parlamentarnim izborima 2026. "
                f"{source_quote}",
            )
            candidates.append(
                {
                    "candidateId": f"{station_id}-2026-election-contact",
                    "electionId": election_id,
                    "electionYear": "2026",
                    "countryCode": "AT",
                    "stationId": station_id,
                    "stationName": f"Embassy in {city}",
                    "email": email,
                    "title": "Obaveštenje o parlamentarnim izborima 2026.",
                    "electionContext": "Obaveštenje o parlamentarnim izborima 2026.",
                    "sourceQuote": source_quote,
                    "quote": source_quote,
                    "sourceUrl": source_url,
                    "sourceHost": host,
                    "sourceId": source_id,
                    "sourceChain": [index_url, country_url, source_url],
                    "observedAt": now,
                }
            )

        add_candidate("embassy-vienna", "vienna.mfa.gov.rs", "izbori.vienna@mfa.gov.rs", "Beču")
        if include_second_station:
            add_candidate(
                "consulate-salzburg",
                "salzburg.mfa.gov.rs",
                "izbori.salzburg@mfa.gov.rs",
                "Salcburgu",
            )

        paths = {
            "candidates": directory / "candidates.json",
            "reviews": directory / "reviews.json",
            "reviewers": directory / "reviewers.json",
            "canonical": directory / "canonical.json",
            "overrides": directory / "overrides.json",
            "packet": directory / "packet.json",
            "imported_reviews": directory / "imported-reviews.json",
            "report": directory / "promotion-report.json",
        }
        self._write_json(
            paths["candidates"],
            {
                "schemaVersion": 1,
                "electionId": election_id,
                "electionYear": "2026",
                "generatedAt": now,
                "runId": "test-run",
                "pendingStationIds": [candidate["stationId"] for candidate in candidates],
                "sources": sources,
                "candidates": candidates,
            },
        )
        self._write_json(
            paths["reviewers"],
            {
                "schemaVersion": 2,
                "mode": "source_checked_ai",
                "requiredAiApprovals": 1,
                "escalationRole": "architect",
                "humanReviewerIds": ["vokativ"],
                "maxSourceAgeHours": 24,
            },
        )
        stations = [
            {
                "id": "embassy-vienna",
                "email": "info@vienna.mfa.gov.rs",
                "website": "https://vienna.mfa.gov.rs",
                "isResident": True,
            }
        ]
        if include_second_station:
            stations.append(
                {
                    "id": "consulate-salzburg",
                    "email": "info@salzburg.mfa.gov.rs",
                    "website": "https://salzburg.mfa.gov.rs",
                }
            )
        self._write_json(
            paths["canonical"],
            {"countries": [{"countryCode": "AT", "stations": stations}]},
        )
        overrides: dict[str, object] = {"missionOverrides": {}}
        if historical_authority:
            overrides["missionOverrides"] = {
                "embassy-vienna": {
                    "electionEmail": "old-vienna-election@mfa.gov.rs",
                    "_electionContactProvenance": {
                        "electionId": election_id,
                        "humanApprovals": [{"reviewerId": "vokativ", "decision": "approve"}],
                    },
                }
            }
        self._write_json(paths["overrides"], overrides)
        return paths

    def _export_packets(self, paths: dict[str, Path]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                str(REVIEW_SCRIPT),
                "--input",
                str(paths["candidates"]),
                "--output",
                str(paths["reviews"]),
                "--canonical",
                str(paths["canonical"]),
                "--reviewers",
                str(paths["reviewers"]),
                "--overrides",
                str(paths["overrides"]),
                "--role",
                "primary",
                "--export-packet",
                str(paths["packet"]),
            ],
            check=False,
            capture_output=True,
            text=True,
        )

    def _assert_unreviewable_packet_is_held(
        self, paths: dict[str, Path], baseline: object
    ) -> None:
        export = self._export_packets(paths)
        self.assertEqual(export.returncode, 0, export.stderr)
        packet_document = self._read_json(paths["packet"])
        self.assertEqual(packet_document["packets"], [])
        self._write_json(
            paths["reviews"],
            {
                "schemaVersion": 2,
                "asOf": packet_document["asOf"],
                "policyDigest": packet_document["policyDigest"],
                "canonicalDigest": packet_document["canonicalDigest"],
                "reviews": [],
            },
        )

        dry_run = self._run_promotion(paths, "--dry-run", "--report", str(paths["report"]))
        self.assertEqual(dry_run.returncode, 0, dry_run.stderr)
        self.assertEqual(
            self._read_json(paths["report"]),
            {
                "eligibleStationIds": [],
                "held": [
                    {
                        "stationId": "embassy-vienna",
                        "reason": "selected candidate group has incomplete evidence and must be refetched",
                    }
                ],
                "unchangedStationIds": [],
            },
        )
        self.assertEqual(self._read_json(paths["overrides"]), baseline)

        promotion = self._run_promotion(paths, "--station", "embassy-vienna")
        self.assertEqual(promotion.returncode, 2, promotion.stderr)
        self.assertIn("Selected promotion batch is not eligible", promotion.stderr)
        self.assertEqual(self._read_json(paths["overrides"]), baseline)

    def _write_empty_reviews(self, paths: dict[str, Path]) -> None:
        export = self._export_packets(paths)
        self.assertEqual(export.returncode, 0, export.stderr)
        packet_document = self._read_json(paths["packet"])
        self._write_json(
            paths["reviews"],
            {
                "schemaVersion": 2,
                "asOf": packet_document["asOf"],
                "policyDigest": packet_document["policyDigest"],
                "canonicalDigest": packet_document["canonicalDigest"],
                "reviews": [],
            },
        )

    def _import_primary_accept(self, paths: dict[str, Path], station_id: str) -> None:
        export = self._export_packets(paths)
        self.assertEqual(export.returncode, 0, export.stderr)
        packet_document = self._read_json(paths["packet"])
        packet = next(item for item in packet_document["packets"] if item["stationId"] == station_id)
        candidate = packet["candidates"][0]
        source_id = candidate["sourceId"]
        source_text = packet["sources"][source_id]["text"]
        source_quote = self._read_json(paths["candidates"])["candidates"][
            next(
                index
                for index, item in enumerate(self._read_json(paths["candidates"])["candidates"])
                if item["stationId"] == station_id
            )
        ]["sourceQuote"]
        self._write_json(
            paths["imported_reviews"],
            {
                "schemaVersion": 2,
                "asOf": packet_document["asOf"],
                "policyDigest": packet_document["policyDigest"],
                "canonicalDigest": packet_document["canonicalDigest"],
                "reviews": [
                    {
                        "reviewId": f"{station_id}-genuine-test-harness-review",
                        "reviewerType": "ai",
                        "reviewRole": "primary",
                        "reviewStatus": "completed",
                        "reviewedAt": datetime.now(timezone.utc)
                        .replace(microsecond=0)
                        .isoformat()
                        .replace("+00:00", "Z"),
                        "asOf": packet_document["asOf"],
                        "validity": {"deadlineText": None, "validUntil": None},
                        "invocation": {
                            "transport": "harness_import",
                            "invocationId": "actual-harness-invocation-id",
                            "requestedModel": "slow",
                            "reportedModel": None,
                            "identitySource": "operator_attestation",
                        },
                        "stationId": station_id,
                        "candidateId": candidate["candidateId"],
                        "electionId": candidate["electionId"],
                        "electionYear": candidate["electionYear"],
                        "candidateSetDigest": packet["candidateSetDigest"],
                        "evidenceDigest": candidate["evidenceDigest"],
                        "decision": "accept",
                        "checks": {
                            "currentElection": "supported",
                            "registrationRecipient": "supported",
                            "stationScope": "supported",
                        },
                        "citations": [
                            {
                                "check": "currentElection",
                                "sourceId": source_id,
                                "quote": "Obaveštenje o parlamentarnim izborima 2026.",
                            },
                            {
                                "check": "registrationRecipient",
                                "sourceId": source_id,
                                "quote": source_quote,
                            },
                            {
                                "check": "stationScope",
                                "sourceId": source_id,
                                "quote": source_text.split(".")[0] + ".",
                            },
                        ],
                        "rationale": "The public notice identifies the current election and registration mailbox.",
                        "resolvesReviewIds": [],
                    }
                ],
            },
        )
        result = subprocess.run(
            [
                sys.executable,
                str(REVIEW_SCRIPT),
                "--input",
                str(paths["candidates"]),
                "--output",
                str(paths["reviews"]),
                "--canonical",
                str(paths["canonical"]),
                "--reviewers",
                str(paths["reviewers"]),
                "--overrides",
                str(paths["overrides"]),
                "--role",
                "primary",
                "--import-reviews",
                str(paths["imported_reviews"]),
                "--attest-import",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def _run_promotion(
        self, paths: dict[str, Path], *arguments: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                str(PROMOTION_SCRIPT),
                "--candidates",
                str(paths["candidates"]),
                "--reviews",
                str(paths["reviews"]),
                "--reviewers",
                str(paths["reviewers"]),
                "--canonical",
                str(paths["canonical"]),
                "--overrides",
                str(paths["overrides"]),
                *arguments,
            ],
            check=False,
            capture_output=True,
            text=True,
        )

    @staticmethod
    def _write_json(path: Path, payload: object) -> None:
        path.write_text(json.dumps(payload), encoding="utf-8")

    @staticmethod
    def _read_json(path: Path) -> object:
        return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
