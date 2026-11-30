#!/usr/bin/env python3
"""Check that published election recipients are still on their official notices.

Read-only: reads the generated ``data/missions_canonical.json``, fetches each
distinct official notice URL once and reports drift for a human to decide.  It
never edits data, approvals or overrides, and a fetch/extraction limitation is
never evidence that a published recipient is invalid.

Exit codes: 0 no drift, 2 drift (``missing-from-notice`` or ``notice-gone``),
1 invalid input/usage.  Fetch failures alone do not change the exit code.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import socket
import struct
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bs4 import BeautifulSoup  # noqa: E402

from discover_election_contacts import (  # noqa: E402
    PdfExtractionError,
    Response,
    evidence_soup,
    extract_pdf_evidence,
    extract_visible_emails,
    fetch,
    host_variants,
    is_hidden,
    visible_text,
)
from election_contact_common import (  # noqa: E402
    CURRENT_ELECTION_ID,
    MAILBOX_RE,
    extract_mailboxes,
    is_mfa_host,
    utc_now,
)

USABLE_APPROVALS = frozenset({"source-confirmed", "operator-approved"})
CLASSES = (
    "present",
    "missing-from-notice",
    "text-unverifiable",
    "fetch-failed",
    "notice-gone",
    "no-notice-url",
    "prior-election-notice",
)
DRIFT_CLASSES = frozenset({"missing-from-notice", "notice-gone"})
EXIT_OK, EXIT_ERROR, EXIT_DRIFT = 0, 1, 2
MIN_TEXT_CHARS = 100  # shorter text is treated as an extraction limitation
INVISIBLE_RE = re.compile("[\u00ad\u200b\u200c\u200d\u2060\ufeff]")
HOMEPAGE_SEGMENT_RE = re.compile(r"^(?:lat|cir|sr|en|ru|[a-z]{2}-[a-z]{2,4})$", re.IGNORECASE)

Fetcher = Callable[[str, frozenset[str]], Response]
MxLookup = Callable[[str], Mapping[str, Any]]


# --------------------------------------------------------------------------- page facts


class PageFacts:
    """What one fetched notice shows: text, visible mailboxes and mailto targets."""

    def __init__(self, response: Response, requested_url: str):
        self.requested_url = requested_url
        self.final_url = response.url
        self.error = response.error
        self.content_type = response.content_type
        self.kind = ""
        self.content_text = ""
        self.page_text = ""
        self.anchors: list[tuple[set[str], set[str]]] = []  # (visible mailboxes, mailto targets)
        self.extraction_error = ""
        if response.error:
            return
        is_pdf = "pdf" in response.content_type or urlsplit(response.url).path.lower().endswith(".pdf")
        if is_pdf:
            self.kind = "pdf"
            try:
                _, text, _ = extract_pdf_evidence(response.body, "")
            except PdfExtractionError as error:
                self.extraction_error = f"PDF text extraction failed: {error}"
                return
            self.content_text = self.page_text = _clean(text)
        elif "html" in response.content_type:
            self.kind = "html"
            try:
                self._read_html(response.body)
            except Exception as error:  # parser limitation, not evidence about the notice
                self.extraction_error = f"HTML text extraction failed: {type(error).__name__}: {error}"
        else:
            self.extraction_error = f"unsupported media type: {response.content_type or 'unknown'}"

    def _read_html(self, body: bytes) -> None:
        full = BeautifulSoup(body, "html.parser")
        for ignored in reversed(full.find_all(["script", "style", "noscript", "template", "svg", "form"])):
            ignored.decompose()
        for hidden in reversed(full.find_all(is_hidden)):
            hidden.decompose()
        _decode_protected_emails(full)
        self.page_text = _clean(visible_text(full))
        scoped = evidence_soup(str(full))
        content = scoped.find("main") or scoped.find("article") or scoped.body or scoped
        self.content_text = _clean(visible_text(content))
        for anchor in full.find_all("a", href=True):
            target = urlsplit(str(anchor["href"]).strip())
            if target.scheme.casefold() != "mailto":
                continue
            targets = {
                part.strip().lower()
                for part in re.split(r"[,;]", unquote(target.path))
                if part.strip()
            }
            self.anchors.append((set(extract_visible_emails(visible_text(anchor))), targets))

    @property
    def text_available(self) -> bool:
        return not self.error and not self.extraction_error

    def mailto_targets(self) -> set[str]:
        return set().union(*(targets for _, targets in self.anchors)) if self.anchors else set()

    def where(self, mailbox: str) -> str:
        """Return where the visible mailbox appears: notice-content, page-chrome or ''."""
        if mailbox in extract_mailboxes(self.content_text):
            return "notice-content"
        if mailbox in extract_mailboxes(self.page_text):
            return "page-chrome"
        return ""


def _clean(text: str) -> str:
    return " ".join(INVISIBLE_RE.sub("", text).split())


def _decode_protected_emails(soup) -> None:
    """Replace Cloudflare email-protection placeholders with their address."""
    for node in soup.select("[data-cfemail]"):
        try:
            raw = bytes.fromhex(str(node["data-cfemail"]))
            decoded = bytes(byte ^ raw[0] for byte in raw[1:]).decode("utf-8")
        except (ValueError, IndexError):
            continue
        node.string = decoded
        parent = node.find_parent("a", href=True)
        if parent is not None and "email-protection" in str(parent["href"]):
            parent["href"] = f"mailto:{decoded}"


def is_homepage_path(path: str) -> bool:
    segments = [part for part in path.split("/") if part]
    return not segments or (len(segments) == 1 and bool(HOMEPAGE_SEGMENT_RE.match(segments[0])))


def http_status(error: str) -> int | None:
    match = re.fullmatch(r"HTTP (\d{3})", error)
    return int(match.group(1)) if match else None


# --------------------------------------------------------------------------- DNS (stdlib)


def _dns_servers() -> list[str]:
    servers: list[str] = []
    try:
        for line in Path("/etc/resolv.conf").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == "nameserver" and ":" not in parts[1]:
                servers.append(parts[1])
    except OSError:
        pass
    return servers + ["1.1.1.1", "8.8.8.8"]


def _read_name(message: bytes, offset: int) -> tuple[str, int]:
    labels: list[str] = []
    end = -1
    for _ in range(128):
        length = message[offset]
        if length & 0xC0 == 0xC0:
            if end < 0:
                end = offset + 2
            offset = ((length & 0x3F) << 8) | message[offset + 1]
        elif length == 0:
            return ".".join(labels), (end if end >= 0 else offset + 1)
        else:
            labels.append(message[offset + 1:offset + 1 + length].decode("ascii", "replace"))
            offset += 1 + length
    raise ValueError("DNS name compression loop")


def dns_query(name: str, qtype: int, timeout: float = 5.0) -> tuple[int, list[tuple[int, int, str]]]:
    """Return (rcode, [(type, preference, exchange)]) for an MX/A query using the stdlib."""
    query_id = random.randrange(65536)
    question = b"".join(
        bytes([len(label)]) + label.encode("idna") for label in name.rstrip(".").split(".")
    ) + b"\x00" + struct.pack("!HH", qtype, 1)
    packet = struct.pack("!HHHHHH", query_id, 0x0100, 1, 0, 0, 0) + question
    last_error: Exception | None = None
    for server in _dns_servers():
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                udp.settimeout(timeout)
                udp.sendto(packet, (server, 53))
                reply = udp.recv(4096)
            if struct.unpack("!H", reply[:2])[0] != query_id:
                continue
            if reply[2] & 0x02:  # truncated: retry over TCP
                with socket.create_connection((server, 53), timeout=timeout) as tcp:
                    tcp.sendall(struct.pack("!H", len(packet)) + packet)
                    size = struct.unpack("!H", tcp.recv(2))[0]
                    reply = b""
                    while len(reply) < size:
                        chunk = tcp.recv(size - len(reply))
                        if not chunk:
                            break
                        reply += chunk
            return _parse_reply(reply)
        except (OSError, ValueError, struct.error, IndexError) as error:
            last_error = error
    raise OSError(f"DNS lookup failed: {last_error}")


def _parse_reply(reply: bytes) -> tuple[int, list[tuple[int, int, str]]]:
    _, flags, qdcount, ancount, _, _ = struct.unpack("!HHHHHH", reply[:12])
    offset = 12
    for _ in range(qdcount):
        _, offset = _read_name(reply, offset)
        offset += 4
    answers: list[tuple[int, int, str]] = []
    for _ in range(ancount):
        _, offset = _read_name(reply, offset)
        rtype, _, _, rdlength = struct.unpack("!HHIH", reply[offset:offset + 10])
        offset += 10
        if rtype == 15:
            preference = struct.unpack("!H", reply[offset:offset + 2])[0]
            exchange, _ = _read_name(reply, offset + 2)
            answers.append((rtype, preference, exchange))
        else:
            answers.append((rtype, 0, ""))
        offset += rdlength
    return flags & 0x0F, answers


def lookup_mx(domain: str) -> dict[str, Any]:
    """Report whether the domain can receive mail; informational only."""
    try:
        rcode, answers = dns_query(domain, 15)
        mx = sorted((pref, host) for rtype, pref, host in answers if rtype == 15)
        if mx:
            if mx == [(0, "")]:
                return {"status": "null-mx", "hosts": []}
            return {"status": "mx", "hosts": [host for _, host in mx]}
        if rcode == 3:
            return {"status": "none", "detail": "NXDOMAIN"}
        _, a_answers = dns_query(domain, 1)
        if any(rtype == 1 for rtype, _, _ in a_answers):
            return {"status": "implicit-a", "hosts": []}
        return {"status": "none", "detail": "no MX or A record"}
    except OSError as error:
        return {"status": "error", "detail": str(error)}


# --------------------------------------------------------------------------- fetching


class Throttle:
    """Space requests to one host (all mfa.gov.rs hosts count as one) with jitter."""

    def __init__(
        self,
        delay: float,
        jitter: float,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
    ):
        self.delay, self.jitter = delay, jitter
        self.sleep, self.clock = sleep, clock
        self.rng = rng or random.Random()
        self.last: dict[str, float] = {}

    def wait(self, url: str) -> None:
        host = (urlsplit(url).hostname or "").lower()
        key = "mfa.gov.rs" if is_mfa_host(host) else host
        if key in self.last:
            remaining = self.delay + self.rng.uniform(0, self.jitter) - (self.clock() - self.last[key])
            if remaining > 0:
                self.sleep(remaining)
        self.last[key] = self.clock()


class PageCache:
    """Fetch each URL at most once per run."""

    def __init__(self, fetcher: Fetcher, throttle: Throttle):
        self.fetcher, self.throttle = fetcher, throttle
        self.pages: dict[str, PageFacts] = {}
        self.fetch_count = 0

    def get(self, url: str, hosts: frozenset[str]) -> PageFacts:
        if url not in self.pages:
            self.throttle.wait(url)
            self.fetch_count += 1
            try:
                response = self.fetcher(url, hosts)
            except Exception as error:  # a fetcher bug is a limitation, never evidence
                response = Response(url, "", b"", f"fetcher error: {type(error).__name__}: {error}")
            self.pages[url] = PageFacts(response, url)
        return self.pages[url]


def make_fetcher(timeout: float, max_bytes: int) -> Fetcher:
    # retries=0: one request per URL.
    return lambda url, hosts: fetch(url, hosts, timeout, max_bytes, retries=0)


# --------------------------------------------------------------------------- grouping


def load_stations(document: Any) -> list[dict[str, Any]]:
    if not isinstance(document, Mapping) or not isinstance(document.get("countries"), list):
        raise ValueError("input is not a canonical missions document (missing countries list)")
    stations: list[dict[str, Any]] = []
    for country in document["countries"]:
        for station in country.get("stations", []):
            stations.append({**station, "countryCode": country.get("countryCode", "")})
    return stations


def _notice_url(station: Mapping[str, Any]) -> str | None:
    notice = station.get("electionNotice")
    return notice.get("url") if isinstance(notice, Mapping) and notice.get("url") else None


def group_stations(
    stations: Iterable[Mapping[str, Any]],
    only: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Group usable-recipient stations by responsible source.

    A non-resident station whose covering mission is also checked, with the same
    recipient and notice URL, is folded under that mission as a dependent.
    """
    usable = {
        station["id"]: station
        for station in stations
        if station.get("electionContactApproval") in USABLE_APPROVALS and str(station.get("email", "")).strip()
    }
    units: dict[str, dict[str, Any]] = {}
    deferred: list[Mapping[str, Any]] = []
    for station_id in sorted(usable):
        station = usable[station_id]
        parent_id = station.get("coveringStationId")
        if parent_id and parent_id in usable and not station.get("isResident", True):
            deferred.append(station)
        else:
            units[station_id] = {"station": station, "dependents": []}
    for station in deferred:
        parent = usable[station["coveringStationId"]]
        same_recipient = str(station["email"]).lower() == str(parent["email"]).lower()
        same_notice = _notice_url(station) == _notice_url(parent)
        if parent["id"] in units and same_recipient and same_notice:
            units[parent["id"]]["dependents"].append(station)
        else:
            units[station["id"]] = {"station": station, "dependents": []}
    ordered = [units[key] for key in sorted(units)]
    if only:
        ordered = [
            unit for unit in ordered
            if unit["station"]["id"] in only or any(dep["id"] in only for dep in unit["dependents"])
        ]
    return ordered


# --------------------------------------------------------------------------- classification


def _result(unit: Mapping[str, Any], classification: str, reason: str, **extra: Any) -> dict[str, Any]:
    station = unit["station"]
    notice = station.get("electionNotice") if isinstance(station.get("electionNotice"), Mapping) else {}
    result = {
        "stationId": station["id"],
        "name": station.get("embassy", ""),
        "countryCode": station.get("countryCode", ""),
        "approval": station.get("electionContactApproval", ""),
        "recipient": str(station.get("email", "")).strip(),
        "noticeUrl": _notice_url(station) or "",
        "noticeElectionId": notice.get("electionId", "") if notice else "",
        "classification": classification,
        "reason": reason,
        "dependents": [dep["id"] for dep in unit["dependents"]],
        "dependentCount": len(unit["dependents"]),
    }
    result.update(extra)
    return result


def _mailto_discrepancies(facts: PageFacts, recipient: str) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for visible, targets in facts.anchors:
        if recipient in visible and recipient not in targets:
            found.append({
                "kind": "mailto-mismatch",
                "detail": f"{recipient} is displayed but its mailto: link targets {', '.join(sorted(targets)) or '(empty)'}",
            })
    if recipient in facts.mailto_targets() and not facts.where(recipient):
        found.append({"kind": "mailto-only", "detail": f"{recipient} appears in a mailto: link but not in the visible text"})
    return found


def classify(unit: Mapping[str, Any], cache: PageCache) -> dict[str, Any]:
    station = unit["station"]
    recipient = str(station["email"]).strip().lower()
    notice = station.get("electionNotice") if isinstance(station.get("electionNotice"), Mapping) else None
    url = _notice_url(station)
    if not notice or not url:
        return _result(unit, "no-notice-url", "approved recipient has no current notice link; no action")

    hosts: set[str] = set()
    for source in (url, station.get("website") or ""):
        host = (urlsplit(str(source)).hostname or "").lower()
        if host:
            hosts |= host_variants(host)
    facts = cache.get(url, frozenset(hosts))
    status = http_status(facts.error)
    detail: dict[str, Any] = {"httpStatus": status, "finalUrl": facts.final_url if not facts.error else ""}
    prior = notice.get("electionId") != CURRENT_ELECTION_ID

    if prior:
        reachable = not facts.error
        reason = f"notice is for {notice.get('electionId') or 'an unknown election'}, not {CURRENT_ELECTION_ID}; reachability only"
        return _result(unit, "prior-election-notice", reason, reachable=reachable, fetchError=facts.error, **detail)

    if facts.error:
        if status in (404, 410):
            return _result(unit, "notice-gone", f"notice returned HTTP {status}", fetchError=facts.error, **detail)
        return _result(unit, "fetch-failed", f"fetch limitation, not invalidation: {facts.error}", fetchError=facts.error, **detail)
    requested_path, final_path = urlsplit(url).path, urlsplit(facts.final_url).path
    if is_homepage_path(final_path) and not is_homepage_path(requested_path):
        return _result(unit, "notice-gone", f"notice redirected to the homepage ({facts.final_url})", **detail)
    if facts.extraction_error:
        return _result(unit, "fetch-failed", f"extraction limitation, not invalidation: {facts.extraction_error}", **detail)

    stored = {str(email).lower() for email in notice.get("emails") or []}
    previously_listed = notice.get("emailStatus") == "email-extracted" and recipient in stored
    known = stored | {recipient}
    new_addresses = sorted(
        email for email in set(extract_visible_emails(facts.content_text)) if email not in known
    ) if facts.kind == "html" else sorted(
        email for email in extract_mailboxes(facts.content_text) if email not in known
    )
    extra = {**detail, "foundIn": "", "newAddresses": new_addresses, "discrepancies": [],
             "mailtoTargets": sorted(facts.mailto_targets()), "previouslyListed": previously_listed}

    found_in = facts.where(recipient)
    if found_in or recipient in facts.mailto_targets():
        extra["foundIn"] = found_in or "mailto-only"
        extra["discrepancies"] = _mailto_discrepancies(facts, recipient)
        return _result(unit, "present", f"recipient found in {extra['foundIn']}", **extra)
    if len(facts.content_text) < MIN_TEXT_CHARS and len(facts.page_text) < MIN_TEXT_CHARS:
        return _result(unit, "text-unverifiable", "fetched page has too little text to judge (image/script-rendered?); reachable", **extra)
    if previously_listed:
        return _result(unit, "missing-from-notice", "recipient was extracted from this notice earlier and is no longer in its text", **extra)
    why = "stored notice had no extracted email" if notice.get("emailStatus") != "email-extracted" else "recipient was never in the extracted emails"
    return _result(unit, "text-unverifiable", f"{why}; recipient may be in an image/attachment; reachable", **extra)


# --------------------------------------------------------------------------- run + report


def verify(
    stations: list[dict[str, Any]],
    cache: PageCache,
    *,
    only: set[str] | None = None,
    limit: int | None = None,
    mx_lookup: MxLookup | None = None,
) -> dict[str, Any]:
    units = group_stations(stations, only)
    if limit is not None:
        units = units[:limit]
    results = [classify(unit, cache) for unit in units]
    if mx_lookup is not None:
        domains: dict[str, Mapping[str, Any]] = {}
        for result in results:
            domain = result["recipient"].rpartition("@")[2].lower()
            if MAILBOX_RE.fullmatch(result["recipient"]) and domain not in domains:
                domains[domain] = mx_lookup(domain)
            result["mx"] = {"domain": domain, **domains.get(domain, {"status": "skipped"})}
    unit_counts = Counter(result["classification"] for result in results)
    station_counts: Counter[str] = Counter()
    for result in results:
        station_counts[result["classification"]] += 1 + result["dependentCount"]
    drift = [r for r in results if r["classification"] in DRIFT_CLASSES]
    return {
        "schemaVersion": 1,
        "generatedAt": utc_now(),
        "electionId": CURRENT_ELECTION_ID,
        "approvedStationRecords": sum(1 + r["dependentCount"] for r in results),
        "checkedRecipients": len(results),
        "dependentStations": sum(r["dependentCount"] for r in results),
        "distinctNoticeUrls": len({r["noticeUrl"] for r in results if r["noticeUrl"]}),
        "urlsFetched": cache.fetch_count,
        "counts": {name: unit_counts.get(name, 0) for name in CLASSES},
        "stationCounts": {name: station_counts.get(name, 0) for name in CLASSES},
        "drift": bool(drift),
        "driftFingerprint": drift_fingerprint(results),
        "results": results,
    }


def drift_fingerprint(results: Iterable[Mapping[str, Any]]) -> str:
    """Stable id of the current drift set (empty set included); ignores timestamps and other noise."""
    rows = sorted(
        [r["stationId"], r["classification"], r["recipient"], r["noticeUrl"], sorted(r.get("newAddresses", []))]
        for r in results if r["classification"] in DRIFT_CLASSES
    )
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()[:16]


def _cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(report: Mapping[str, Any]) -> str:
    lines = [
        "# Election recipient verification",
        "",
        f"Generated {report['generatedAt']} for `{report['electionId']}`. Read-only: no recipient, approval or data file was changed.",
        "",
        f"- Approved station records in scope: **{report['approvedStationRecords']}** "
        f"({report['checkedRecipients']} checked recipients + {report['dependentStations']} non-resident dependents)",
        f"- Distinct notice URLs: **{report['distinctNoticeUrls']}**, fetched this run: **{report['urlsFetched']}**",
        f"- Drift: **{'YES - operator review needed' if report['drift'] else 'none'}**",
        "",
        "| Class | Checked recipients | Station records |",
        "| --- | ---: | ---: |",
    ]
    for name in CLASSES:
        lines.append(f"| `{name}` | {report['counts'][name]} | {report['stationCounts'][name]} |")
    results = report["results"]
    not_present = [r for r in results if r["classification"] != "present"]
    lines += ["", "## Not `present`", ""]
    if not_present:
        lines += ["| Station | Recipient | Class | Detail | Notice | Dependents |", "| --- | --- | --- | --- | --- | ---: |"]
        order = {name: index for index, name in enumerate(("missing-from-notice", "notice-gone", "fetch-failed", "text-unverifiable", "no-notice-url", "prior-election-notice"))}
        for r in sorted(not_present, key=lambda r: (order.get(r["classification"], 9), r["stationId"])):
            extra = f" New addresses: {', '.join(r['newAddresses'])}." if r.get("newAddresses") else ""
            lines.append(
                f"| `{r['stationId']}` {_cell(r['name'])} | `{_cell(r['recipient'])}` | `{r['classification']}` "
                f"| {_cell(r['reason'] + '.' + extra)} | {_cell(r['noticeUrl'] or '-')} | {r['dependentCount']} |"
            )
    else:
        lines.append("Every checked recipient is `present`.")
    notes = [(r, d) for r in results for d in r.get("discrepancies", [])]
    lines += ["", "## Discrepancies (informational)", ""]
    if notes:
        lines += ["| Station | Kind | Detail |", "| --- | --- | --- |"]
        lines += [f"| `{r['stationId']}` | `{d['kind']}` | {_cell(d['detail'])} |" for r, d in notes]
    else:
        lines.append("None.")
    new = [r for r in results if r["classification"] == "present" and r.get("newAddresses")]
    if new:
        lines += ["", "## New addresses in notices still showing the recipient", "", "| Station | New addresses |", "| --- | --- |"]
        lines += [f"| `{r['stationId']}` | {_cell(', '.join(r['newAddresses']))} |" for r in new]
    mx_bad = [r for r in results if r.get("mx", {}).get("status") in {"none", "null-mx", "error"}]
    if any("mx" in r for r in results):
        lines += ["", "## Recipient domain mail records (informational)", ""]
        if mx_bad:
            lines += ["| Station | Domain | MX status |", "| --- | --- | --- |"]
            lines += [f"| `{r['stationId']}` | {r['mx']['domain']} | `{r['mx']['status']}` {_cell(r['mx'].get('detail', ''))} |" for r in mx_bad]
        else:
            lines.append("Every recipient domain has MX (or implicit A) records.")
    lines += [
        "",
        "`fetch-failed`, `text-unverifiable`, `no-notice-url` and `prior-election-notice` are tool or data limitations, not evidence that a recipient is invalid. "
        "Only `missing-from-notice` and `notice-gone` count as drift, and a human decides what to do with them.",
        "",
    ]
    return "\n".join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # exit 2 is reserved for drift
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, f"{self.prog}: error: {message}\n")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    root = Path(__file__).resolve().parents[1]
    parser = _Parser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--input", type=Path, default=root / "data" / "missions_canonical.json")
    parser.add_argument("--json", type=Path, dest="json_path", help="Write the JSON report here.")
    parser.add_argument("--summary", type=Path, help="Write the Markdown summary here.")
    parser.add_argument("--station", action="append", default=[], help="Limit to this station ID (repeatable).")
    parser.add_argument("--limit", type=int, help="Check at most this many recipients (smoke runs).")
    parser.add_argument("--timeout", type=float, default=20.0, help="Per-request timeout in seconds.")
    parser.add_argument("--max-bytes", type=int, default=5_000_000)
    parser.add_argument("--delay", type=float, default=2.0, help="Minimum seconds between requests to one host.")
    parser.add_argument("--jitter", type=float, default=1.0, help="Random extra seconds added to the delay.")
    parser.add_argument("--mx", action="store_true", help="Also look up MX records of recipient domains.")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.timeout <= 0 or args.max_bytes < 1 or args.delay < 0 or args.jitter < 0:
        parser.error("--timeout/--max-bytes must be positive and --delay/--jitter non-negative")
    return args


def main(argv: list[str] | None = None, *, fetcher: Fetcher | None = None, mx_lookup: MxLookup | None = None,
         sleep: Callable[[float], None] = time.sleep) -> int:
    args = parse_args(argv)
    try:
        stations = load_stations(json.loads(args.input.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        print(f"cannot read {args.input}: {error}", file=sys.stderr)
        return EXIT_ERROR
    only = set(args.station) or None
    if only and not only <= {station.get("id") for station in stations}:
        print(f"unknown station ID(s): {', '.join(sorted(only - {s.get('id') for s in stations}))}", file=sys.stderr)
        return EXIT_ERROR
    cache = PageCache(
        fetcher or make_fetcher(args.timeout, args.max_bytes),
        Throttle(args.delay, args.jitter, sleep=sleep),
    )
    report = verify(stations, cache, only=only, limit=args.limit, mx_lookup=mx_lookup or (lookup_mx if args.mx else None))
    if not report["results"]:
        print("no stations with a usable election recipient matched", file=sys.stderr)
        return EXIT_ERROR
    markdown = render_markdown(report)
    for path, content in ((args.json_path, json.dumps(report, ensure_ascii=False, indent=2) + "\n"), (args.summary, markdown)):
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
    print(markdown if args.summary is None else f"{report['counts']}")
    return EXIT_DRIFT if report["drift"] else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
