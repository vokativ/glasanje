#!/usr/bin/env python3
"""Scan missions that lack a usable election recipient for new notices.

The scan is read-only with respect to maintained data.  It selects the
responsible missions without a `source-confirmed`/`operator-approved`
recipient, runs the existing bounded incremental workflow
(`run_election_contacts.py`) over them in an isolated scratch workspace, and
reports what that run observed compared with what was already known.  It never
passes `--review`, `--apply` or `--import-reviews`, never touches the
repository's `data/` files, and fails if `overrides.json` changed.

A failed fetch, a crawl limit or an unscanned station is a stated limitation,
never evidence that no notice exists.  Findings are leads for the normal
review/operator path, not approvals.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import election_contact_common  # noqa: E402  (sibling script module)

USABLE_APPROVALS = frozenset({"source-confirmed", "operator-approved"})
DEFAULT_BATCH_HOSTS = 5
DEFAULT_PAGES_PER_HOST = 20
MAX_COVERING_HOPS = 5
# Maintained inputs the runner phases read; copied into the scratch workspace.
SCRATCH_DATA_FILES = (
    "missions_canonical.json",
    "mfa_representations.json",
    "overrides.json",
    "official_coverage_relationships.json",
    "election_reviewers.json",
    "election_approvals.json",
)
# Discovery statuses that mean the station was not fully examined.
LIMITING_STATUSES = {
    "failed": "host or MFA chain could not be fetched",
    "failed-acquisition": "selected acquisition failed",
    "deferred-acquisition": "selected acquisition deferred",
    "budget-limited": "page budget was exhausted before the host was fully crawled",
    "depth-limited": "crawl depth limit reached",
    "ambiguous": "discovery found ambiguous evidence",
    "not attempted": "host was not attempted in this run",
    "suppressed": "station is suppressed for this election in maintained overrides",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def election_year(election_id: str) -> str:
    return election_id.split("-", 1)[0]


def website_host(website: object) -> str:
    """Host the crawler would use; empty when it has no usable HTTPS site."""
    if not isinstance(website, str) or not website:
        return ""
    parsed = urlsplit(website)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return ""
    return parsed.hostname.lower().rstrip(".")


def is_usable(station: Mapping[str, Any]) -> bool:
    return station.get("electionContactApproval") in USABLE_APPROVALS


# ---------------------------------------------------------------- selection


def excluded_station_ids(overrides: Mapping[str, Any]) -> set[str]:
    entries = overrides.get("missionOverrides", {}) if isinstance(overrides, Mapping) else {}
    return {
        station_id
        for station_id, patch in entries.items()
        if isinstance(patch, Mapping) and patch.get("_excludeFromPublic") is True
    }


def station_kind(station: Mapping[str, Any]) -> str:
    station_id = str(station.get("id", ""))
    if station.get("isResident") is False:
        return "non-resident"
    return "consulate" if "-cons-" in station_id else "embassy"


def resolve_covering_mission(
    station: Mapping[str, Any], stations: Mapping[str, Mapping[str, Any]]
) -> Mapping[str, Any] | None:
    """Resident mission a non-resident station resolves to, or None when unresolved."""
    seen = {station["id"]}
    current = station
    for _ in range(MAX_COVERING_HOPS):
        parent_id = current.get("coveringStationId")
        parent = stations.get(parent_id) if isinstance(parent_id, str) else None
        if parent is None or parent["id"] in seen:
            return None
        if parent.get("isResident") is not False:
            return parent
        seen.add(parent["id"])
        current = parent
    return None


def select_scan_targets(canonical: Mapping[str, Any], overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Choose responsible missions that lack a usable election recipient.

    * A station with a usable recipient is not missing.
    * A non-resident station resolved to a usable covering mission is not missing.
    * A non-resident station resolved to an unconfirmed covering mission is
      represented by that mission, scanned once with all dependents listed.
    * Embassies and consulates without a usable recipient count individually.
    * Stations without an HTTPS website are listed as not scannable.
    * `_excludeFromPublic` rows are ignored entirely.
    """
    excluded = excluded_station_ids(overrides or {})
    stations: dict[str, Mapping[str, Any]] = {}
    for country in canonical.get("countries", []):
        for station in country.get("stations", []):
            station_id = station.get("id")
            if isinstance(station_id, str) and station_id not in excluded:
                stations[station_id] = {**station, "_countryCode": country.get("countryCode", "")}

    covered_by_approved: list[str] = []
    missing_ids: list[str] = []
    # responsible station id -> dependents resolved to it
    responsible: dict[str, list[str]] = {}
    for station_id in sorted(stations):
        station = stations[station_id]
        if is_usable(station):
            continue
        missing_ids.append(station_id)
        target_id = station_id
        if station.get("isResident") is False:
            parent = resolve_covering_mission(station, stations)
            if parent is not None:
                if is_usable(parent):
                    covered_by_approved.append(station_id)
                    continue
                target_id = parent["id"]
        responsible.setdefault(target_id, [])
        if target_id != station_id:
            responsible[target_id].append(station_id)

    targets: list[dict[str, Any]] = []
    not_scannable: list[dict[str, Any]] = []
    for target_id in sorted(responsible):
        station = stations[target_id]
        entry = {
            "stationId": target_id,
            "countryCode": station["_countryCode"],
            "name": station.get("embassy", ""),
            "kind": station_kind(station),
            "approval": station.get("electionContactApproval", "unconfirmed"),
            "host": website_host(station.get("website")),
            "dependents": sorted(responsible[target_id]),
            "knownNoticeUrl": (station.get("electionNotice") or {}).get("url", ""),
        }
        (targets if entry["host"] else not_scannable).append(entry)
    for entry in not_scannable:
        entry["reason"] = "no-site"
    return {
        "totalStations": len(stations),
        "usableStations": sum(1 for station in stations.values() if is_usable(station)),
        "missingStationIds": missing_ids,
        "coveredByApprovedParent": sorted(covered_by_approved),
        "excludedStationIds": sorted(excluded),
        "targets": targets,
        "notScannable": not_scannable,
    }


def plan_batches(
    targets: Sequence[Mapping[str, Any]], batch_hosts: int, pages_per_host: int
) -> list[dict[str, Any]]:
    """Group targets by host; one runner invocation covers at most `batch_hosts` hosts."""
    by_host: dict[str, list[str]] = {}
    for target in targets:
        by_host.setdefault(target["host"], []).append(target["stationId"])
    hosts = sorted(by_host)
    batches = []
    for start in range(0, len(hosts), batch_hosts):
        chunk = hosts[start : start + batch_hosts]
        batches.append(
            {
                "hosts": chunk,
                "stationIds": sorted(station for host in chunk for station in by_host[host]),
                "maxHosts": len(chunk),
                "maxPages": pages_per_host * len(chunk),
            }
        )
    return batches


# ------------------------------------------------------------ classification


def notice_signature(notice: Mapping[str, Any]) -> tuple[str, tuple[str, ...]]:
    emails = notice.get("emails") or []
    return (
        str(notice.get("emailStatus", "")),
        tuple(sorted(str(email).lower() for email in emails)),
    )


def notice_key(station_id: str, url: str) -> tuple[str, str, str, str]:
    """Identify a notice by station and page, ignoring `www.`, a trailing slash and a fragment.

    The same page reached through a differently spelled link must not read as a new notice.
    """
    parts = urlsplit(url)
    return station_id, (parts.hostname or "").lower().removeprefix("www."), parts.path.rstrip("/"), parts.query


def build_baseline(
    canonical: Mapping[str, Any], durable: Mapping[str, Any] | None, election_id: str
) -> dict[str, Any]:
    """What was already known for this election before the scan started."""
    notices: dict[tuple[str, str, str, str], tuple[str, tuple[str, ...]]] = {}
    for country in canonical.get("countries", []):
        for station in country.get("stations", []):
            notice = station.get("electionNotice")
            if isinstance(notice, Mapping) and notice.get("electionId") == election_id and notice.get("url"):
                notices[notice_key(station["id"], notice["url"])] = notice_signature(notice)
    candidate_ids: set[str] = set()
    if durable and durable.get("electionId") == election_id:
        for notice in durable.get("notices", []):
            if notice.get("electionId") == election_id:
                notices[notice_key(notice["stationId"], notice["sourceUrl"])] = notice_signature(notice)
        for candidate in durable.get("candidates", []):
            if candidate.get("electionId") == election_id and isinstance(candidate.get("candidateId"), str):
                candidate_ids.add(candidate["candidateId"])
    return {"notices": notices, "candidateIds": candidate_ids}


def classify_notice(station_id: str, notice: Mapping[str, Any], baseline: Mapping[str, Any]) -> str:
    known = baseline["notices"].get(notice_key(station_id, notice.get("sourceUrl") or notice.get("url")))
    if known is None:
        return "new"
    return "known" if known == notice_signature(notice) else "changed"


def classify_candidate(candidate: Mapping[str, Any], baseline: Mapping[str, Any]) -> str:
    return "known" if candidate.get("candidateId") in baseline["candidateIds"] else "new"


def findings_fingerprint(stations: Iterable[Mapping[str, Any]]) -> str:
    """Stable digest of reportable findings, so repeat runs can avoid duplicate alerts."""
    items = []
    for station in stations:
        for notice in station["notices"]:
            if notice["classification"] != "known":
                items.append(["notice", station["stationId"], notice["url"], notice["emailStatus"], sorted(notice["emails"])])
        for candidate in station["candidates"]:
            if candidate["classification"] != "known":
                items.append(["candidate", station["stationId"], candidate["email"], candidate["sourceUrl"]])
    items.sort()
    return hashlib.sha256(json.dumps(items, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def station_outcome(status: str, notices: Sequence[Any], candidates: Sequence[Any]) -> tuple[str, list[str]]:
    """Describe a discovery status without turning a limitation into absence."""
    limits = []
    if status in LIMITING_STATUSES:
        limits.append(f"{status}: {LIMITING_STATUSES[status]}")
    if notices or candidates:
        outcome = "evidence-observed"
    elif limits:
        outcome = "incomplete"
    elif status == "scanned-no-evidence":
        outcome = "nothing-observed"
        limits.append("No election notice was observed within the pages fetched; this is not proof that none is published.")
    else:
        outcome = "incomplete"
        limits.append(f"Discovery status {status!r}; no election evidence was recorded.")
    return outcome, limits


def collect_batch(
    batch: Mapping[str, Any],
    report: Mapping[str, Any],
    run_candidates: Mapping[str, Any],
    targets_by_id: Mapping[str, Mapping[str, Any]],
    baseline: Mapping[str, Any],
    election_id: str,
) -> dict[str, dict[str, Any]]:
    """Per-target results for one completed runner batch."""
    batch_ids = set(batch["stationIds"])
    coverage = {item["stationId"]: item for item in report.get("coverage", [])}
    notices_by_station: dict[str, list[dict[str, Any]]] = {sid: [] for sid in batch_ids}
    for notice in report.get("notices", []):
        station_id = notice.get("stationId")
        if station_id in batch_ids and notice.get("electionId", election_id) == election_id:
            notices_by_station[station_id].append(
                {
                    "url": notice["sourceUrl"],
                    "title": notice.get("title", ""),
                    "emailStatus": notice.get("emailStatus", ""),
                    "emails": list(notice.get("emails") or []),
                    "observedAt": notice.get("observedAt", ""),
                    "classification": classify_notice(station_id, notice, baseline),
                }
            )
    candidates_by_station: dict[str, list[dict[str, Any]]] = {sid: [] for sid in batch_ids}
    generated_at = report.get("generatedAt")
    for candidate in run_candidates.get("candidates", []):
        # Candidates are cumulative; those (re)observed in this run carry its timestamp.
        if candidate.get("stationId") in batch_ids and candidate.get("observedAt") == generated_at:
            candidates_by_station[candidate["stationId"]].append(
                {
                    "email": candidate["email"],
                    "title": candidate.get("title", ""),
                    "sourceUrl": candidate["sourceUrl"],
                    "evidenceType": candidate.get("evidenceType", ""),
                    "classification": classify_candidate(candidate, baseline),
                }
            )
    results: dict[str, dict[str, Any]] = {}
    for station_id in sorted(batch_ids):
        target = targets_by_id[station_id]
        status = str(coverage.get(station_id, {}).get("status", "not attempted"))
        notices = sorted(notices_by_station[station_id], key=lambda item: item["url"])
        candidates = sorted(candidates_by_station[station_id], key=lambda item: (item["email"], item["sourceUrl"]))
        outcome, limits = station_outcome(status, notices, candidates)
        results[station_id] = {
            **target,
            "runId": report.get("runId"),
            "discoveryStatus": status,
            "outcome": outcome,
            "notices": notices,
            "candidates": candidates,
            "limitations": limits,
        }
    return results


# ------------------------------------------------------------------ reports


def build_report(
    election_id: str,
    selection: Mapping[str, Any],
    planned: Sequence[Mapping[str, Any]],
    results: Mapping[str, Mapping[str, Any]],
    batch_runs: Sequence[Mapping[str, Any]],
    partial_scan_reason: str | None,
) -> dict[str, Any]:
    stations = [results[key] for key in sorted(results)]
    new_notices = [
        {"stationId": s["stationId"], **n}
        for s in stations
        for n in s["notices"]
        if n["classification"] in {"new", "changed"}
    ]
    new_candidates = [
        {"stationId": s["stationId"], **c} for s in stations for c in s["candidates"] if c["classification"] == "new"
    ]
    limitations = []
    for run in batch_runs:
        limitations.extend({"runId": run["runId"], **item} for item in run.get("failures", []))
    if partial_scan_reason:
        limitations.append({"scope": "selection", "reason": partial_scan_reason})
    return {
        "schemaVersion": 1,
        "generatedAt": utc_now(),
        "electionId": election_id,
        "selection": {
            "totalStations": selection["totalStations"],
            "usableStations": selection["usableStations"],
            "missingStations": len(selection["missingStationIds"]),
            "coveredByApprovedParent": len(selection["coveredByApprovedParent"]),
            "scanTargets": len(selection["targets"]),
            "distinctHosts": len({t["host"] for t in selection["targets"]}),
            "notScannable": len(selection["notScannable"]),
            "excludedStationIds": selection["excludedStationIds"],
        },
        "notScannable": selection["notScannable"],
        "plannedBatches": list(planned),
        "runs": list(batch_runs),
        "stations": stations,
        "newNotices": new_notices,
        "newCandidates": new_candidates,
        "hasNewFindings": bool(new_notices or new_candidates),
        "fingerprint": findings_fingerprint(stations),
        "limitations": limitations,
        "scanComplete": all(s["outcome"] != "incomplete" for s in stations) and not partial_scan_reason and not limitations,
    }


def render_markdown(report: Mapping[str, Any]) -> str:
    sel = report["selection"]
    lines = [
        f"# Skeniranje stanica bez izbornog primaoca ({report['electionId']})",
        "",
        f"Vreme: {report['generatedAt']}",
        "",
        "Nalazi su tragovi za redovan pregled/operatera; skeniranje ne odobrava, ne primenjuje i ne menja održavane podatke.",
        "",
        "## Izbor stanica",
        "",
        f"- Stanica ukupno: {sel['totalStations']}, sa upotrebljivim primaocem: {sel['usableStations']}, bez njega: {sel['missingStations']}",
        f"- Nerezidentne stanice čija je nadležna misija već odobrena (preskočene): {sel['coveredByApprovedParent']}",
        f"- Skenirane odgovorne misije: {sel['scanTargets']} ({sel['distinctHosts']} domaćina)",
        f"- Bez sajta, nije moguće skenirati: {sel['notScannable']}",
        "",
    ]
    lines.append("## Novi nalazi")
    lines.append("")
    if report["hasNewFindings"]:
        for notice in report["newNotices"]:
            label = "izmenjeno" if notice["classification"] == "changed" else "novo"
            emails = ", ".join(notice["emails"]) or "—"
            lines.append(
                f"- **{notice['stationId']}** ({label}) obaveštenje: [{notice['title'] or notice['url']}]({notice['url']})"
                f" — `{notice['emailStatus']}` — {emails}"
            )
        for candidate in report["newCandidates"]:
            lines.append(
                f"- **{candidate['stationId']}** kandidat `{candidate['email']}` iz {candidate['sourceUrl']}"
                " (nije odobren; potreban je redovan pregled)"
            )
    else:
        lines.append("Nema novih obaveštenja ni kandidata u ovom prolazu. To nije dokaz da ih nema (vidi ograničenja).")
    lines += ["", "## Skenirane misije", ""]
    if report["stations"]:
        lines += ["| Stanica | Domaćin | Zavisne | Ishod | Obaveštenja | Kandidati |", "| --- | --- | --- | --- | --- | --- |"]
        for station in report["stations"]:
            lines.append(
                f"| {station['stationId']} | {station['host']} | {len(station['dependents'])} | "
                f"{station['outcome']} ({station['discoveryStatus']}) | {len(station['notices'])} | {len(station['candidates'])} |"
            )
        for station in report["stations"]:
            for notice in station["notices"]:
                emails = ", ".join(notice["emails"]) or "—"
                lines.append(
                    f"\n- {station['stationId']} [{notice['classification']}] [{notice['title'] or notice['url']}]({notice['url']})"
                    f" — `{notice['emailStatus']}` — {emails}"
                )
            for candidate in station["candidates"]:
                lines.append(
                    f"\n- {station['stationId']} [{candidate['classification']}] kandidat `{candidate['email']}` — {candidate['sourceUrl']}"
                )
    else:
        lines.append("Nijedna misija nije skenirana.")
    lines += ["", "## Ograničenja", ""]
    limit_lines = []
    for station in report["stations"]:
        for limit in station["limitations"]:
            limit_lines.append(f"- {station['stationId']}: {limit}")
    for item in report["limitations"]:
        detail = " — ".join(str(item[key]) for key in ("scope", "url", "reason") if item.get(key))
        limit_lines.append(f"- {detail}")
    lines += limit_lines or ["- Nema prijavljenih ograničenja."]
    if report["notScannable"]:
        lines += ["", "## Nije moguće skenirati (bez sajta)", ""]
        for entry in report["notScannable"]:
            dependents = f"; zavisne: {', '.join(entry['dependents'])}" if entry["dependents"] else ""
            lines.append(f"- {entry['stationId']} ({entry['kind']}){dependents}")
    lines += ["", f"<!-- recipient-scan-fingerprint: {report['fingerprint']} -->", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- workspace


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ""


def prepare_workspace(root: Path, workdir: Path, election_id: str) -> dict[str, Any] | None:
    """Create an isolated runner root; return durable candidates for this election, if any.

    The runner works under `<workdir>/data`.  The repository's candidate store
    and crawl state are copied only when they already belong to this election;
    scan output never flows back into them.
    """
    data_dir = workdir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    scripts_link = workdir / "scripts"
    if scripts_link.is_symlink() or scripts_link.exists():
        if scripts_link.is_symlink():
            scripts_link.unlink()
        else:
            shutil.rmtree(scripts_link)
    scripts_link.symlink_to(root / "scripts", target_is_directory=True)
    for name in SCRATCH_DATA_FILES:
        source = root / "data" / name
        if source.exists():
            shutil.copyfile(source, data_dir / name)
    for stale in ("election_candidates.json", "election_crawl_state.json"):
        (data_dir / stale).unlink(missing_ok=True)
    durable = None
    candidates_path = root / "data" / "election_candidates.json"
    if candidates_path.exists():
        payload = read_json(candidates_path)
        if payload.get("electionId") == election_id and payload.get("electionYear") == election_year(election_id):
            durable = payload
            shutil.copyfile(candidates_path, data_dir / "election_candidates.json")
    state_path = root / "data" / "election_crawl_state.json"
    if state_path.exists() and read_json(state_path).get("electionId") == election_id:
        shutil.copyfile(state_path, data_dir / "election_crawl_state.json")
    return durable


def run_batches(
    workdir: Path,
    election_id: str,
    batches: Sequence[Mapping[str, Any]],
    timeout: float,
    targets_by_id: Mapping[str, Mapping[str, Any]],
    baseline: Mapping[str, Any],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    runner = importlib.import_module("run_election_contacts")
    results: dict[str, dict[str, Any]] = {}
    runs: list[dict[str, Any]] = []
    for batch in batches:
        argv = ["--election-id", election_id, "--mode", "incremental"]
        for station_id in batch["stationIds"]:
            argv += ["--station", station_id]
        argv += [
            "--max-hosts", str(batch["maxHosts"]),
            "--max-pages", str(batch["maxPages"]),
            "--timeout", str(timeout),
        ]
        args = runner.parse_args(argv)
        # run_workflow raises RunnerError for a held lock or a failed phase.
        run_dir = runner.run_workflow(args, root=workdir)
        report = read_json(run_dir / "discovery-report.json")
        run_candidates = read_json(run_dir / "candidates.json")
        results.update(collect_batch(batch, report, run_candidates, targets_by_id, baseline, election_id))
        runs.append(
            {
                "runId": run_dir.name,
                "runDirectory": str(run_dir),
                "stationIds": list(batch["stationIds"]),
                "hosts": list(batch["hosts"]),
                "maxHosts": batch["maxHosts"],
                "maxPages": batch["maxPages"],
                "fetchedPages": report.get("fetchedPages"),
                "partial": bool(report.get("partial")),
                "failures": report.get("failures", []),
                "deferredStationIds": report.get("deferredStationIds", []),
            }
        )
    return results, runs


# --------------------------------------------------------------------- main


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--root", type=Path, default=ROOT, help="Repository root (default: this repository).")
    parser.add_argument(
        "--workdir",
        type=Path,
        help="Scratch runner root; run directories land in <workdir>/data/election_runs (default: <root>/tmp/recipient-scan).",
    )
    parser.add_argument("--summary", type=Path, help="Write the Markdown summary here (default: <workdir>/report/summary.md).")
    parser.add_argument("--json", type=Path, dest="json_path", help="Write the JSON report here (default: <workdir>/report/report.json).")
    parser.add_argument("--station", action="append", default=[], help="Restrict to this responsible station ID (must be a scan target); repeatable.")
    parser.add_argument("--limit", type=int, help="Scan at most this many responsible missions (smoke checks).")
    parser.add_argument("--batch-hosts", type=int, default=DEFAULT_BATCH_HOSTS, help="Distinct hosts per runner invocation.")
    parser.add_argument("--pages-per-host", type=int, default=DEFAULT_PAGES_PER_HOST, help="Page budget per host in a batch.")
    parser.add_argument("--timeout", type=float, default=15.0, help="Per-request timeout in seconds.")
    parser.add_argument("--select-only", action="store_true", help="Print the selection and batch plan without any network access.")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit <= 0:
        parser.error("--limit must be greater than zero")
    if args.batch_hosts <= 0 or args.pages_per_host <= 0:
        parser.error("--batch-hosts and --pages-per-host must be greater than zero")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    root = args.root.resolve()
    election_id = election_contact_common.CURRENT_ELECTION_ID
    workdir = (args.workdir or root / "tmp" / "recipient-scan").resolve()
    report_dir = workdir / "report"
    canonical = read_json(root / "data" / "missions_canonical.json")
    overrides = read_json(root / "data" / "overrides.json")
    selection = select_scan_targets(canonical, overrides)

    partial_reason = None
    targets = selection["targets"]
    if args.station:
        known = {t["stationId"] for t in targets}
        unknown = sorted(set(args.station) - known)
        if unknown:
            print(f"scan-missing-recipients: not a scan target: {', '.join(unknown)}", file=sys.stderr)
            return 2
        targets = [t for t in targets if t["stationId"] in set(args.station)]
    if args.limit is not None and len(targets) > args.limit:
        targets = targets[: args.limit]
    if len(targets) != len(selection["targets"]):
        partial_reason = (
            f"Restricted to {len(targets)} of {len(selection['targets'])} responsible missions "
            "(--station/--limit); the remaining missions were not scanned in this run."
        )
    scan_selection = {**selection, "targets": targets}
    planned = plan_batches(targets, args.batch_hosts, args.pages_per_host)
    print(
        f"Election {election_id}: {len(selection['missingStationIds'])} of {selection['totalStations']} stations lack a usable recipient; "
        f"{len(selection['coveredByApprovedParent'])} covered by an approved mission; "
        f"{len(targets)} responsible mission(s) on {len({t['host'] for t in targets})} host(s) in {len(planned)} batch(es); "
        f"{len(selection['notScannable'])} without a site.",
        flush=True,
    )
    if args.select_only:
        print(json.dumps({"selection": {**scan_selection, "targets": targets}, "batches": planned}, ensure_ascii=False, indent=2))
        return 0

    overrides_path = root / "data" / "overrides.json"
    overrides_before = file_digest(overrides_path)
    durable = prepare_workspace(root, workdir, election_id)
    baseline = build_baseline(canonical, durable, election_id)
    targets_by_id = {t["stationId"]: t for t in targets}
    runner = importlib.import_module("run_election_contacts")
    try:
        results, runs = run_batches(workdir, election_id, planned, args.timeout, targets_by_id, baseline)
    except runner.RunnerError as error:  # lock held or a failed workflow phase
        print(f"scan-missing-recipients: runner error: {error}", file=sys.stderr)
        return 1
    if file_digest(overrides_path) != overrides_before:
        print("scan-missing-recipients: data/overrides.json changed during the scan; this must never happen.", file=sys.stderr)
        return 1

    report = build_report(election_id, scan_selection, planned, results, runs, partial_reason)
    markdown = render_markdown(report)
    json_path = args.json_path or report_dir / "report.json"
    summary_path = args.summary or report_dir / "summary.md"
    for path, text in ((json_path, json.dumps(report, ensure_ascii=False, indent=2) + "\n"), (summary_path, markdown)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    print(markdown)
    print(f"Run directories: {workdir / 'data' / 'election_runs'}; report: {json_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
