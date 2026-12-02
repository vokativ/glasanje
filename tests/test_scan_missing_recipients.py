"""Offline contracts for the missing-recipient scan: station selection and finding classification."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import unittest


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def load_scan_module():
    path = REPOSITORY_ROOT / "scripts" / "scan_missing_recipients.py"
    spec = importlib.util.spec_from_file_location("scan_missing_recipients_for_tests", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


SCAN = load_scan_module()
ELECTION = "2026-presidential"


def station(station_id, approval="unconfirmed", resident=True, website="https://example.mfa.gov.rs", covering=None, **extra):
    record = {
        "id": station_id,
        "embassy": station_id,
        "electionContactApproval": approval,
        "isResident": resident,
        "website": website,
        **extra,
    }
    if covering:
        record["coveringStationId"] = covering
    return record


def document(*stations):
    return {"countries": [{"countryCode": "XX", "stations": list(stations)}]}


def select(*stations, overrides=None):
    return SCAN.select_scan_targets(document(*stations), overrides or {})


def target_ids(selection):
    return [target["stationId"] for target in selection["targets"]]


class SelectionTests(unittest.TestCase):
    def test_approved_stations_are_not_missing(self):
        selection = select(
            station("st-a", "source-confirmed"),
            station("st-b", "operator-approved"),
        )
        self.assertEqual(selection["missingStationIds"], [])
        self.assertEqual(selection["usableStations"], 2)
        self.assertEqual(selection["targets"], [])

    def test_dependent_of_approved_parent_is_skipped(self):
        selection = select(
            station("st-parent", "operator-approved"),
            station("st-nonres-x", "unconfirmed", resident=False, covering="st-parent"),
        )
        self.assertEqual(selection["targets"], [])
        self.assertEqual(selection["coveredByApprovedParent"], ["st-nonres-x"])

    def test_unconfirmed_parent_is_scanned_once_for_all_dependents(self):
        selection = select(
            station("st-parent", "unconfirmed", website="https://parent.mfa.gov.rs"),
            station("st-nonres-x", resident=False, covering="st-parent", website="https://parent.mfa.gov.rs"),
            station("st-nonres-y", resident=False, covering="st-parent", website="https://parent.mfa.gov.rs"),
        )
        self.assertEqual(target_ids(selection), ["st-parent"])
        self.assertEqual(selection["targets"][0]["dependents"], ["st-nonres-x", "st-nonres-y"])
        self.assertEqual(len(selection["missingStationIds"]), 3)
        self.assertEqual(SCAN.plan_batches(selection["targets"], 5, 20), [
            {"hosts": ["parent.mfa.gov.rs"], "stationIds": ["st-parent"], "maxHosts": 1, "maxPages": 20},
        ])

    def test_approved_dependent_does_not_hide_an_unconfirmed_parent(self):
        # An approved dependent under an unconfirmed parent is not missing; the parent still is.
        selection = select(
            station("st-parent", "unconfirmed"),
            station("st-nonres-x", "operator-approved", resident=False, covering="st-parent"),
        )
        self.assertEqual(target_ids(selection), ["st-parent"])
        self.assertEqual(selection["targets"][0]["dependents"], [])

    def test_consulates_are_scanned_individually(self):
        selection = select(
            station("st-xx-emb-main", "operator-approved", website="https://emb.mfa.gov.rs"),
            station("st-xx-cons-a", "unconfirmed", website="https://cons-a.mfa.gov.rs"),
            station("st-xx-cons-b", "unconfirmed", website="https://cons-b.mfa.gov.rs"),
        )
        self.assertEqual(target_ids(selection), ["st-xx-cons-a", "st-xx-cons-b"])
        self.assertEqual({t["kind"] for t in selection["targets"]}, {"consulate"})
        self.assertEqual(selection["targets"][0]["dependents"], [])

    def test_stations_without_a_website_are_listed_not_scanned(self):
        selection = select(
            station("st-nosite", website=""),
            station("st-http", website="http://insecure.example.org"),
            station("st-nonres-g", resident=False, covering="st-nosite", website=""),
        )
        self.assertEqual(selection["targets"], [])
        listed = {entry["stationId"]: entry for entry in selection["notScannable"]}
        self.assertEqual(sorted(listed), ["st-http", "st-nosite"])
        self.assertEqual(listed["st-nosite"]["dependents"], ["st-nonres-g"])
        self.assertTrue(all(entry["reason"] == "no-site" for entry in listed.values()))

    def test_excluded_rows_are_ignored(self):
        selection = select(
            station("st-excluded", website="https://excluded.example.org"),
            station("st-kept", website="https://kept.mfa.gov.rs"),
            overrides={"missionOverrides": {"st-excluded": {"_excludeFromPublic": True}, "st-kept": {"note": "x"}}},
        )
        self.assertEqual(target_ids(selection), ["st-kept"])
        self.assertEqual(selection["totalStations"], 1)
        self.assertEqual(selection["excludedStationIds"], ["st-excluded"])
        self.assertNotIn("st-excluded", selection["missingStationIds"])

    def test_unresolved_non_resident_is_its_own_target(self):
        selection = select(station("st-nonres-z", resident=False, covering="st-gone", website="https://z.mfa.gov.rs"))
        self.assertEqual(target_ids(selection), ["st-nonres-z"])

    def test_covering_cycle_does_not_hang(self):
        selection = select(
            station("st-nonres-a", resident=False, covering="st-nonres-b"),
            station("st-nonres-b", resident=False, covering="st-nonres-a"),
        )
        self.assertEqual(sorted(target_ids(selection)), ["st-nonres-a", "st-nonres-b"])

    def test_batches_group_by_host_and_bound_hosts_and_pages(self):
        targets = [
            {"stationId": "st-1", "host": "a.example"},
            {"stationId": "st-2", "host": "a.example"},
            {"stationId": "st-3", "host": "b.example"},
            {"stationId": "st-4", "host": "c.example"},
        ]
        batches = SCAN.plan_batches(targets, 2, 10)
        self.assertEqual([b["hosts"] for b in batches], [["a.example", "b.example"], ["c.example"]])
        self.assertEqual(batches[0]["stationIds"], ["st-1", "st-2", "st-3"])
        self.assertEqual([(b["maxHosts"], b["maxPages"]) for b in batches], [(2, 20), (1, 10)])


class ClassificationTests(unittest.TestCase):
    def baseline(self, durable=None):
        canonical = document(
            station(
                "st-known",
                electionNotice={
                    "url": "https://k.mfa.gov.rs/n",
                    "electionId": ELECTION,
                    "emailStatus": "no-email-extracted",
                    "emails": [],
                },
            ),
            station(
                "st-old",
                electionNotice={
                    "url": "https://o.mfa.gov.rs/n",
                    "electionId": "2026-parliamentary",
                    "emailStatus": "no-email-extracted",
                    "emails": [],
                },
            ),
        )
        return SCAN.build_baseline(canonical, durable, ELECTION)

    def notice(self, station_id, url, status="no-email-extracted", emails=()):
        return {"stationId": station_id, "sourceUrl": url, "emailStatus": status, "emails": list(emails)}

    def test_notice_new_known_and_changed(self):
        baseline = self.baseline()
        same = self.notice("st-known", "https://k.mfa.gov.rs/n")
        self.assertEqual(SCAN.classify_notice("st-known", same, baseline), "known")
        now_with_email = self.notice("st-known", "https://k.mfa.gov.rs/n", "email-extracted", ["Vote@Example.org"])
        self.assertEqual(SCAN.classify_notice("st-known", now_with_email, baseline), "changed")
        other_url = self.notice("st-known", "https://k.mfa.gov.rs/other")
        self.assertEqual(SCAN.classify_notice("st-known", other_url, baseline), "new")
        # A notice for a different election is history, not knowledge of the current one.
        old_election = self.notice("st-old", "https://o.mfa.gov.rs/n")
        self.assertEqual(SCAN.classify_notice("st-old", old_election, baseline), "new")

    def test_email_case_and_order_do_not_make_a_notice_changed(self):
        baseline = SCAN.build_baseline(
            document(station("st-a", electionNotice={
                "url": "https://a.mfa.gov.rs/n", "electionId": ELECTION,
                "emailStatus": "email-extracted", "emails": ["b@x.org", "a@x.org"],
            })),
            None,
            ELECTION,
        )
        notice = self.notice("st-a", "https://a.mfa.gov.rs/n", "email-extracted", ["A@x.org", "b@x.org"])
        self.assertEqual(SCAN.classify_notice("st-a", notice, baseline), "known")

    def test_url_spelling_of_the_same_page_does_not_make_a_notice_new(self):
        baseline = SCAN.build_baseline(
            document(station("st-a", electionNotice={
                "url": "https://a.mfa.gov.rs/mediji/n", "electionId": ELECTION,
                "emailStatus": "email-extracted", "emails": ["a@x.org"],
            })),
            None,
            ELECTION,
        )
        for url in ("https://www.a.mfa.gov.rs/mediji/n/", "https://A.mfa.gov.rs/mediji/n#izbori"):
            with self.subTest(url):
                notice = self.notice("st-a", url, "email-extracted", ["a@x.org"])
                self.assertEqual(SCAN.classify_notice("st-a", notice, baseline), "known")
        different = self.notice("st-a", "https://a.mfa.gov.rs/mediji/n?lang=en", "email-extracted", ["a@x.org"])
        self.assertEqual(SCAN.classify_notice("st-a", different, baseline), "new")

    def test_durable_store_only_counts_for_the_same_election(self):
        durable = {
            "electionId": ELECTION,
            "notices": [{**self.notice("st-new", "https://n.mfa.gov.rs/n"), "electionId": ELECTION}],
            "candidates": [{"candidateId": "abc", "electionId": ELECTION}],
        }
        baseline = self.baseline(durable)
        self.assertEqual(SCAN.classify_notice("st-new", self.notice("st-new", "https://n.mfa.gov.rs/n"), baseline), "known")
        self.assertEqual(SCAN.classify_candidate({"candidateId": "abc"}, baseline), "known")
        self.assertEqual(SCAN.classify_candidate({"candidateId": "zzz"}, baseline), "new")
        stale = SCAN.build_baseline(document(), {**durable, "electionId": "2026-parliamentary"}, ELECTION)
        self.assertEqual(SCAN.classify_candidate({"candidateId": "abc"}, stale), "new")

    def test_limitations_are_not_reported_as_absence(self):
        for status in ("failed", "budget-limited", "depth-limited", "failed-acquisition", "not attempted"):
            outcome, limits = SCAN.station_outcome(status, [], [])
            self.assertEqual(outcome, "incomplete", status)
            self.assertTrue(limits)
        outcome, limits = SCAN.station_outcome("scanned-no-evidence", [], [])
        self.assertEqual(outcome, "nothing-observed")
        self.assertIn("not proof", limits[0])
        outcome, _ = SCAN.station_outcome("budget-limited", [{"url": "x"}], [])
        self.assertEqual(outcome, "evidence-observed")

    def test_collect_batch_reports_only_this_runs_evidence_and_flags_new(self):
        baseline = self.baseline({
            "electionId": ELECTION,
            "notices": [],
            "candidates": [{"candidateId": "old-candidate", "electionId": ELECTION}],
        })
        targets = {
            "st-known": {"stationId": "st-known", "host": "k.mfa.gov.rs", "dependents": ["st-nonres-k"]},
            "st-quiet": {"stationId": "st-quiet", "host": "q.mfa.gov.rs", "dependents": []},
            "st-fail": {"stationId": "st-fail", "host": "f.mfa.gov.rs", "dependents": []},
        }
        batch = {"stationIds": ["st-fail", "st-known", "st-quiet"], "hosts": []}
        report = {
            "runId": "r1",
            "generatedAt": "2026-11-30T12:00:00Z",
            "coverage": [
                {"stationId": "st-known", "status": "candidate"},
                {"stationId": "st-quiet", "status": "scanned-no-evidence"},
                {"stationId": "st-fail", "status": "failed"},
            ],
            "notices": [
                {"stationId": "st-known", "electionId": ELECTION, "sourceUrl": "https://k.mfa.gov.rs/n",
                 "title": "Izbori", "emailStatus": "no-email-extracted", "emails": [], "observedAt": "2026-11-30T12:00:00Z"},
                {"stationId": "st-known", "electionId": ELECTION, "sourceUrl": "https://k.mfa.gov.rs/new",
                 "title": "Izbori 2", "emailStatus": "email-extracted", "emails": ["v@k.org"], "observedAt": "2026-11-30T12:00:00Z"},
            ],
        }
        run_candidates = {"candidates": [
            {"candidateId": "old-candidate", "stationId": "st-known", "email": "o@k.org",
             "sourceUrl": "https://k.mfa.gov.rs/new", "observedAt": "2026-11-30T12:00:00Z"},
            {"candidateId": "fresh", "stationId": "st-known", "email": "v@k.org",
             "sourceUrl": "https://k.mfa.gov.rs/new", "observedAt": "2026-11-30T12:00:00Z"},
            {"candidateId": "carried", "stationId": "st-quiet", "email": "c@q.org",
             "sourceUrl": "https://q.mfa.gov.rs/n", "observedAt": "2026-09-01T00:00:00Z"},
        ]}
        results = SCAN.collect_batch(batch, report, run_candidates, targets, baseline, ELECTION)
        known = results["st-known"]
        self.assertEqual([n["classification"] for n in known["notices"]], ["known", "new"])
        self.assertEqual({c["email"]: c["classification"] for c in known["candidates"]},
                         {"o@k.org": "known", "v@k.org": "new"})
        self.assertEqual(results["st-quiet"]["outcome"], "nothing-observed")
        self.assertEqual(results["st-quiet"]["candidates"], [])  # carried-over candidate was not observed now
        self.assertEqual(results["st-fail"]["outcome"], "incomplete")

        selection = {"totalStations": 3, "usableStations": 0, "missingStationIds": list(results),
                     "coveredByApprovedParent": [], "excludedStationIds": [],
                     "targets": [dict(t) for t in targets.values()], "notScannable": []}
        built = SCAN.build_report(ELECTION, selection, [], results, [{"runId": "r1", "failures": [{"scope": "mission page", "reason": "timeout"}]}], None)
        self.assertTrue(built["hasNewFindings"])
        self.assertEqual([n["url"] for n in built["newNotices"]], ["https://k.mfa.gov.rs/new"])
        self.assertEqual([c["email"] for c in built["newCandidates"]], ["v@k.org"])
        self.assertFalse(built["scanComplete"])
        self.assertTrue(built["limitations"])
        self.assertIn("st-fail", SCAN.render_markdown(built))

    def test_no_new_findings_and_fingerprint_stability(self):
        quiet = {"stationId": "st-a", "notices": [{"classification": "known", "url": "u", "emailStatus": "x", "emails": []}], "candidates": []}
        self.assertEqual(SCAN.findings_fingerprint([quiet]), SCAN.findings_fingerprint([]))
        new = {"stationId": "st-a", "notices": [{"classification": "new", "url": "u", "emailStatus": "x", "emails": ["a@b.org"]}], "candidates": []}
        self.assertNotEqual(SCAN.findings_fingerprint([new]), SCAN.findings_fingerprint([]))
        self.assertEqual(SCAN.findings_fingerprint([new]), SCAN.findings_fingerprint([dict(new)]))


if __name__ == "__main__":
    unittest.main()
