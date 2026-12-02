"""Offline contracts for the daily recipient verification job (no network)."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPOSITORY_ROOT / "scripts" / "verify_election_recipients.py"
sys.path.insert(0, str(REPOSITORY_ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("verify_election_recipients_for_tests", SCRIPT)
assert spec is not None and spec.loader is not None
VERIFY = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = VERIFY
spec.loader.exec_module(VERIFY)
Response = VERIFY.Response
CURRENT = VERIFY.CURRENT_ELECTION_ID

FILLER = "Obavestenje o prijavi za glasanje u inostranstvu. " * 6


def page(body: str, title: str = "Predsednicki izbori") -> bytes:
    return f"<html><body><nav>menu</nav><main><h1>{title}</h1><p>{FILLER}</p>{body}</main></body></html>".encode()


def html(url: str, body: str) -> Response:
    return Response(url, "text/html", page(body))


def notice(url: str, emails: list[str] | None, election_id: str = CURRENT) -> dict:
    return {
        "url": url,
        "title": "t",
        "electionId": election_id,
        "electionYear": "2026",
        "observedAt": "2026-11-01T00:00:00Z",
        "emailStatus": "email-extracted" if emails else "no-email-extracted",
        "emails": emails or [],
    }


def station(sid: str, email: str, notice_doc: dict | None, *, approval: str = "operator-approved",
            resident: bool = True, covering: str | None = None, website: str = "https://a.mfa.gov.rs") -> dict:
    record = {
        "id": sid, "embassy": f"Mission {sid}", "email": email, "electionContactApproval": approval,
        "website": website, "isResident": resident,
    }
    if notice_doc is not None:
        record["electionNotice"] = notice_doc
    if covering:
        record["coveringStationId"] = covering
    return record


class FakeFetcher:
    def __init__(self, responses: dict[str, Response | Exception]):
        self.responses = responses
        self.calls: list[str] = []

    def __call__(self, url: str, hosts: frozenset[str]) -> Response:
        self.calls.append(url)
        result = self.responses[url]
        if isinstance(result, Exception):
            raise result
        return result


def run(stations: list[dict], responses: dict[str, Response | Exception], **options):
    fetcher = FakeFetcher(responses)
    throttle = VERIFY.Throttle(0, 0, sleep=lambda _: None)
    report = VERIFY.verify(stations, VERIFY.PageCache(fetcher, throttle), **options)
    return report, fetcher


def only(report: dict) -> dict:
    assert len(report["results"]) == 1, report["results"]
    return report["results"][0]


URL = "https://a.mfa.gov.rs/izbori"


class ClassificationTests(unittest.TestCase):
    def test_present_is_case_insensitive_and_uses_current_notice(self):
        s = station("st-a", "Izbori@Mfa.rs", notice(URL, ["izbori@mfa.rs"]))
        report, _ = run([s], {URL: html(URL, "<p>Posaljite na IZBORI@MFA.RS</p>")})
        result = only(report)
        self.assertEqual(result["classification"], "present")
        self.assertEqual(result["foundIn"], "notice-content")
        self.assertFalse(report["drift"])

    def test_recipient_only_in_site_chrome_is_still_present_but_labelled(self):
        s = station("st-a", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]))
        body = page("").replace(b"</body>", b"<footer>izbori@mfa.rs</footer></body>")
        report, _ = run([s], {URL: Response(URL, "text/html", body)})
        # the notice's own scope drops footers, the full page does not
        self.assertEqual(only(report)["foundIn"], "page-chrome")

    def test_mailto_mismatch_is_a_discrepancy_not_a_failure(self):
        s = station("st-a", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]))
        body = '<p><a href="mailto:skopje@mfa.rs?subject=x">izbori@mfa.rs</a></p>'
        report, _ = run([s], {URL: html(URL, body)})
        result = only(report)
        self.assertEqual(result["classification"], "present")
        self.assertEqual([d["kind"] for d in result["discrepancies"]], ["mailto-mismatch"])
        self.assertFalse(report["drift"])

    def test_mailto_only_recipient_is_reported_separately(self):
        s = station("st-a", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]))
        report, _ = run([s], {URL: html(URL, '<a href="mailto:izbori@mfa.rs">posaljite ovde</a>')})
        result = only(report)
        self.assertEqual(result["classification"], "present")
        self.assertEqual(result["foundIn"], "mailto-only")
        self.assertEqual([d["kind"] for d in result["discrepancies"]], ["mailto-only"])

    def test_address_split_by_inline_markup_is_visible_text(self):
        # Buenos Aires notice: the underline wraps only the "@mfa.rs" part of the link text.
        s = station("st-a", "consulado.argentina@mfa.rs", notice(URL, ["consulado.argentina@mfa.rs"]))
        body = (
            "<p>- електронским путем на имејл:&nbsp;"
            '<a href="mailto:consulado.argentina@mfa.rs">consulado.argentina<u>@mfa.rs</u></a>&nbsp;(захтев)</p>'
        )
        result = only(run([s], {URL: html(URL, body)})[0])
        self.assertEqual(result["classification"], "present")
        self.assertEqual(result["foundIn"], "notice-content")
        self.assertEqual(result["discrepancies"], [])

    def test_cloudflare_protected_address_is_decoded(self):
        key = 0x42
        encoded = bytes([key]) + bytes(byte ^ key for byte in b"izbori@mfa.rs")
        body = f'<p><span data-cfemail="{encoded.hex()}">[email&#160;protected]</span></p>'
        s = station("st-a", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]))
        report, _ = run([s], {URL: html(URL, body)})
        self.assertEqual(only(report)["classification"], "present")

    def test_missing_from_notice_requires_previous_extraction_and_reports_new_addresses(self):
        s = station("st-a", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]))
        report, _ = run([s], {URL: html(URL, "<p>Nova adresa: novo@mfa.rs</p>")})
        result = only(report)
        self.assertEqual(result["classification"], "missing-from-notice")
        self.assertEqual(result["newAddresses"], ["novo@mfa.rs"])
        self.assertTrue(report["drift"])

    def test_substring_of_another_mailbox_is_not_a_match(self):
        s = station("st-a", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]))
        report, _ = run([s], {URL: html(URL, "<p>xizbori@mfa.rs</p>")})
        self.assertEqual(only(report)["classification"], "missing-from-notice")

    def test_no_email_extracted_notice_is_text_unverifiable(self):
        s = station("st-a", "izbori@mfa.rs", notice(URL, None))
        report, _ = run([s], {URL: html(URL, "<img src='x.png'>")})
        result = only(report)
        self.assertEqual(result["classification"], "text-unverifiable")
        self.assertFalse(report["drift"])

    def test_recipient_never_in_extracted_emails_is_text_unverifiable(self):
        s = station("st-a", "izbori@mfa.rs", notice(URL, ["drugi@mfa.rs"]))
        report, _ = run([s], {URL: html(URL, "<p>drugi@mfa.rs</p>")})
        self.assertEqual(only(report)["classification"], "text-unverifiable")

    def test_page_with_almost_no_text_is_unverifiable_not_missing(self):
        s = station("st-a", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]))
        report, _ = run([s], {URL: Response(URL, "text/html", b"<html><body><div id=app></div></body></html>")})
        self.assertEqual(only(report)["classification"], "text-unverifiable")

    def test_fetch_failures_are_limitations_without_drift(self):
        cases = {
            "http-503": Response(URL, "", b"", "HTTP 503"),
            "timeout": Response(URL, "", b"", "transport failure: timed out"),
            "image": Response(URL, "image/png", b"\x89PNG"),
            "crash": RuntimeError("boom"),
        }
        for name, response in cases.items():
            with self.subTest(name):
                s = station("st-a", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]))
                report, _ = run([s], {URL: response})
                self.assertEqual(only(report)["classification"], "fetch-failed")
                self.assertFalse(report["drift"])

    def test_pdf_notice_text_is_checked(self):
        s = station("st-a", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]))
        text = FILLER + " izbori@mfa.rs"
        with mock.patch.object(VERIFY, "extract_pdf_evidence", return_value=("", text, [])):
            report, _ = run([s], {URL: Response(URL, "application/pdf", b"%PDF")})
        self.assertEqual(only(report)["classification"], "present")
        with mock.patch.object(VERIFY, "extract_pdf_evidence", side_effect=VERIFY.PdfExtractionError("bad")):
            report, _ = run([s], {URL: Response(URL, "application/pdf", b"%PDF")})
        self.assertEqual(only(report)["classification"], "fetch-failed")

    def test_gone_notice_and_homepage_redirect_are_drift_warnings(self):
        s = station("st-a", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]))
        for name, response in {
            "404": Response(URL, "", b"", "HTTP 404"),
            "410": Response(URL, "", b"", "HTTP 410"),
            "homepage": html("https://a.mfa.gov.rs/lat", "<p>izbori@mfa.rs</p>"),
            "root": html("https://a.mfa.gov.rs/", "<p>izbori@mfa.rs</p>"),
        }.items():
            with self.subTest(name):
                report, _ = run([s], {URL: response})
                self.assertEqual(only(report)["classification"], "notice-gone")
                self.assertTrue(report["drift"])

    def test_no_notice_url_is_reported_without_fetching(self):
        s = station("st-a", "izbori@mfa.rs", None)
        report, fetcher = run([s], {})
        self.assertEqual(only(report)["classification"], "no-notice-url")
        self.assertEqual(fetcher.calls, [])
        self.assertFalse(report["drift"])

    def test_prior_election_notice_checks_reachability_only(self):
        s = station("st-a", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"], "2026-parliamentary"))
        report, _ = run([s], {URL: html(URL, "<p>nista drugo</p>")})
        result = only(report)
        self.assertEqual(result["classification"], "prior-election-notice")
        self.assertTrue(result["reachable"])
        self.assertFalse(report["drift"])
        report, _ = run([s], {URL: Response(URL, "", b"", "HTTP 404")})
        result = only(report)
        self.assertEqual(result["classification"], "prior-election-notice")
        self.assertFalse(result["reachable"])
        self.assertFalse(report["drift"])

    def test_unconfirmed_stations_are_not_checked(self):
        s = station("st-a", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]), approval="unconfirmed")
        report, fetcher = run([s], {})
        self.assertEqual(report["results"], [])
        self.assertEqual(fetcher.calls, [])

    def test_source_confirmed_is_checked(self):
        s = station("st-a", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]), approval="source-confirmed")
        report, _ = run([s], {URL: html(URL, "<p>izbori@mfa.rs</p>")})
        self.assertEqual(only(report)["classification"], "present")


class FingerprintTests(unittest.TestCase):
    def test_fingerprint_is_stable_and_tracks_the_drift_set(self):
        a = station("st-a", "a@mfa.rs", notice(URL, ["a@mfa.rs"]))
        ok = station("st-ok", "ok@mfa.rs", notice("https://ok.mfa.gov.rs/n", ["ok@mfa.rs"]))
        gone = {URL: Response(URL, "", b"", "HTTP 404"), "https://ok.mfa.gov.rs/n": html("https://ok.mfa.gov.rs/n", "<p>ok@mfa.rs</p>")}
        first, _ = run([a, ok], gone)
        second, _ = run([a, ok], gone)
        self.assertEqual(first["driftFingerprint"], second["driftFingerprint"])
        self.assertEqual(len(first["driftFingerprint"]), 16)
        # non-drift changes do not alter it
        flaky = {**gone, "https://ok.mfa.gov.rs/n": Response("", "", b"", "HTTP 503")}
        self.assertEqual(run([a, ok], flaky)[0]["driftFingerprint"], first["driftFingerprint"])
        # a different drift set (or new addresses) does
        both = {**gone, "https://ok.mfa.gov.rs/n": html("https://ok.mfa.gov.rs/n", "<p>other@mfa.rs</p>")}
        self.assertNotEqual(run([a, ok], both)[0]["driftFingerprint"], first["driftFingerprint"])
        missing = {URL: html(URL, "<p>x@mfa.rs</p>")}
        missing2 = {URL: html(URL, "<p>y@mfa.rs</p>")}
        self.assertNotEqual(run([a], missing)[0]["driftFingerprint"], run([a], missing2)[0]["driftFingerprint"])


class GroupingTests(unittest.TestCase):
    def test_dependents_inherit_parent_result_with_single_fetch(self):
        parent = station("st-p", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]))
        deps = [
            station(f"st-d{n}", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]), resident=False, covering="st-p")
            for n in range(3)
        ]
        report, fetcher = run([*deps, parent], {URL: html(URL, "<p>izbori@mfa.rs</p>")})
        result = only(report)
        self.assertEqual(result["stationId"], "st-p")
        self.assertEqual(result["dependentCount"], 3)
        self.assertEqual(fetcher.calls, [URL])
        self.assertEqual(report["approvedStationRecords"], 4)
        self.assertEqual(report["stationCounts"]["present"], 4)
        self.assertEqual(report["counts"]["present"], 1)

    def test_dependent_selection_checks_its_parent_group(self):
        parent = station("st-p", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]))
        dep = station("st-d", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]), resident=False, covering="st-p")
        other = station("st-o", "o@mfa.rs", notice("https://o.mfa.gov.rs/n", ["o@mfa.rs"]))
        report, fetcher = run([parent, dep, other], {URL: html(URL, "<p>izbori@mfa.rs</p>")}, only={"st-d"})
        self.assertEqual(only(report)["stationId"], "st-p")
        self.assertEqual(fetcher.calls, [URL])

    def test_drift_on_parent_counts_all_dependents(self):
        parent = station("st-p", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]))
        dep = station("st-d", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]), resident=False, covering="st-p")
        report, _ = run([parent, dep], {URL: Response(URL, "", b"", "HTTP 404")})
        self.assertEqual(report["stationCounts"]["notice-gone"], 2)
        self.assertEqual(report["counts"]["notice-gone"], 1)

    def test_dependent_with_own_recipient_is_checked_individually_from_cached_page(self):
        parent = station("st-p", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs", "malta@mfa.rs"]))
        own = station("st-m", "malta@mfa.rs", notice(URL, ["izbori@mfa.rs", "malta@mfa.rs"]), resident=False, covering="st-p")
        report, fetcher = run([parent, own], {URL: html(URL, "<p>izbori@mfa.rs</p>")})
        classes = {r["stationId"]: r["classification"] for r in report["results"]}
        self.assertEqual(classes, {"st-p": "present", "st-m": "missing-from-notice"})
        self.assertEqual(fetcher.calls, [URL])  # one request per URL

    def test_dependent_of_unapproved_parent_is_checked_on_its_own(self):
        parent = station("st-p", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]), approval="unconfirmed")
        dep = station("st-d", "izbori@mfa.rs", notice(URL, ["izbori@mfa.rs"]), resident=False, covering="st-p")
        report, _ = run([parent, dep], {URL: html(URL, "<p>izbori@mfa.rs</p>")})
        self.assertEqual(only(report)["stationId"], "st-d")

    def test_independent_consulates_sharing_a_notice_are_individual_with_one_fetch(self):
        a = station("st-a", "a@mfa.rs", notice(URL, ["a@mfa.rs", "b@mfa.rs"]))
        b = station("st-b", "b@mfa.rs", notice(URL, ["a@mfa.rs", "b@mfa.rs"]))
        report, fetcher = run([a, b], {URL: html(URL, "<p>a@mfa.rs b@mfa.rs</p>")})
        self.assertEqual([r["stationId"] for r in report["results"]], ["st-a", "st-b"])
        self.assertEqual(fetcher.calls, [URL])
        self.assertEqual(report["distinctNoticeUrls"], 1)

    def test_limit_applies_to_checked_recipients(self):
        stations = [station(f"st-{n}", f"{n}@mfa.rs", None) for n in range(4)]
        report, _ = run(stations, {}, limit=2)
        self.assertEqual(report["checkedRecipients"], 2)


class ThrottleTests(unittest.TestCase):
    def test_same_host_requests_are_spaced_and_other_hosts_are_not(self):
        now = [0.0]
        sleeps: list[float] = []
        throttle = VERIFY.Throttle(2.0, 1.0, sleep=sleeps.append, clock=lambda: now[0], rng=random.Random(1))
        throttle.wait("https://a.mfa.gov.rs/x")
        throttle.wait("https://other.example.org/x")
        self.assertEqual(sleeps, [])
        throttle.wait("https://b.mfa.gov.rs/y")  # all mfa.gov.rs hosts share one budget
        self.assertEqual(len(sleeps), 1)
        self.assertTrue(2.0 <= sleeps[0] <= 3.0)


class CommandTests(unittest.TestCase):
    def run_main(self, document: dict, responses: dict, extra: list[str] | None = None):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "missions.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            out_json, out_md = Path(tmp) / "r" / "report.json", Path(tmp) / "r" / "summary.md"
            fetcher = FakeFetcher(responses)
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                try:
                    code = VERIFY.main(
                        ["--input", str(path), "--json", str(out_json), "--summary", str(out_md), *(extra or [])],
                        fetcher=fetcher, sleep=lambda _: None,
                    )
                except SystemExit as exit_request:  # argparse usage errors
                    code = exit_request.code
            report = json.loads(out_json.read_text()) if out_json.exists() else None
            return code, report, out_md.read_text() if out_md.exists() else "", stderr.getvalue()

    @staticmethod
    def document(*stations: dict) -> dict:
        return {"schemaVersion": 1, "totalCountries": 1, "countries": [{"countryCode": "XX", "stations": list(stations)}]}

    def test_exit_zero_when_all_present_or_only_fetch_failures(self):
        doc = self.document(station("st-a", "a@mfa.rs", notice(URL, ["a@mfa.rs"])))
        code, report, markdown, _ = self.run_main(doc, {URL: html(URL, "<p>a@mfa.rs</p>")})
        self.assertEqual(code, 0)
        self.assertEqual(report["counts"]["present"], 1)
        self.assertIn("Every checked recipient is `present`", markdown)
        code, report, _, _ = self.run_main(doc, {URL: Response(URL, "", b"", "HTTP 500")})
        self.assertEqual(code, 0)
        self.assertEqual(report["counts"]["fetch-failed"], 1)

    def test_exit_two_on_drift_and_report_lists_it(self):
        doc = self.document(station("st-a", "a@mfa.rs", notice(URL, ["a@mfa.rs"])))
        code, report, markdown, _ = self.run_main(doc, {URL: html(URL, "<p>b@mfa.rs</p>")})
        self.assertEqual(code, 2)
        self.assertTrue(report["drift"])
        self.assertIn("`missing-from-notice`", markdown)
        code, _, _, _ = self.run_main(doc, {URL: Response(URL, "", b"", "HTTP 404")})
        self.assertEqual(code, 2)

    def test_exit_one_for_bad_input_unknown_station_and_bad_arguments(self):
        doc = self.document(station("st-a", "a@mfa.rs", None))
        code, _, _, err = self.run_main(doc, {}, ["--station", "st-nope"])
        self.assertEqual(code, 1)
        self.assertIn("st-nope", err)
        code, _, _, _ = self.run_main({"not": "missions"}, {})
        self.assertEqual(code, 1)
        code, _, _, _ = self.run_main(doc, {}, ["--limit", "0"])
        self.assertEqual(code, 1)
        code, _, _, err = self.run_main(self.document(station("st-u", "u@mfa.rs", None, approval="unconfirmed")), {})
        self.assertEqual(code, 1)

    def test_station_filter_and_mx_lookup_are_applied(self):
        doc = self.document(
            station("st-a", "a@mfa.rs", notice(URL, ["a@mfa.rs"])),
            station("st-b", "b@other.example", None),
        )
        seen: list[str] = []
        lookup = lambda domain: seen.append(domain) or {"status": "none", "detail": "NXDOMAIN"}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.json"
            path.write_text(json.dumps(doc))
            out = Path(tmp) / "r.json"
            with contextlib.redirect_stdout(io.StringIO()):
                code = VERIFY.main(
                    ["--input", str(path), "--json", str(out), "--station", "st-b", "--mx"],
                    fetcher=FakeFetcher({}), mx_lookup=lookup, sleep=lambda _: None,
                )
            report = json.loads(out.read_text())
        self.assertEqual(code, 0)  # an MX finding is informational, never drift
        self.assertEqual(seen, ["other.example"])
        self.assertEqual([r["stationId"] for r in report["results"]], ["st-b"])
        self.assertEqual(report["results"][0]["mx"]["status"], "none")


if __name__ == "__main__":
    unittest.main()
