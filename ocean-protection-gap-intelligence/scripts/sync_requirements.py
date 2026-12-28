"""Requirements Sync Agent (spec .kiro/specs/requirements-sync-agent).

Keeps .kiro/specs/ aligned with the challenge server's `current_requirements`:

1. Gets a requirements snapshot, from the server (SigV4-signed JSON-RPC POST to
   the Lambda Function URL in MCP_URL, as in mcp_client.py) or from a saved JSON
   file (--from-file, no network, no AWS).
2. Diffs it against the spec folders and prints a report.
3. Only with --write, creates a requirements.md skeleton for each NEW category.
   Nothing else is ever written, and no existing file is ever changed.

Deterministic only: no LLM calls. botocore is imported only for the network
fetch, so offline mode needs nothing beyond the standard library.

Category to folder matching, in order:
- an explicit entry in <specs-dir>/category-map.json ({"Map layers": "map-layers-and-gaps"},
  a value may also be a list of folders);
- a folder named by the category slug ("Map visibility" -> map-visibility);
- otherwise, if any of the category's criteria appear verbatim (normalized) in
  another spec's requirements.md, the category is FOUND_ELSEWHERE and gets no
  skeleton; only a category found nowhere is NEW.

Usage:
    python scripts/sync_requirements.py [--dry-run | --write] [--from-file PATH] [--specs-dir PATH]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

TIERS = ("must_have", "optional", "extra", "gimmick")
TIMEOUT_SECONDS = 35
MAP_FILE = "category-map.json"
TODO_MARKER = "TODO(kiro): author acceptance criteria"
DEFAULT_SPECS_DIR = Path(__file__).resolve().parents[1] / ".kiro" / "specs"

MATCHING_LIMITS = (
    "Matching limits: criteria are matched by normalized text containment in requirements.md "
    "(case, line wrapping, markdown emphasis and quote style are ignored). A reworded criterion "
    "is reported as missing; a criterion mentioned only in design.md or tasks.md is not found; "
    "a one-word server edit shows as a missing criterion, not as a change; a short criterion can "
    "match inside a longer sentence."
)


class SyncError(Exception):
    """An expected failure with a user-facing message (printed as 'error: ...', exit 1)."""


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Snapshot:
    milestone_date: str
    tiers: dict  # tier -> {category: [description, ...]}, server order preserved

    def categories(self) -> list[str]:
        seen: list[str] = []
        for tier in TIERS:
            for cat in self.tiers.get(tier, {}):
                if cat not in seen:
                    seen.append(cat)
        return seen

    def criteria(self, category: str) -> list[tuple[str, str]]:
        """(tier, description) pairs for a category, in tier then server order."""
        out = []
        for tier in TIERS:
            for desc in self.tiers.get(tier, {}).get(category, []):
                out.append((tier, desc))
        return out


@dataclass(frozen=True)
class CategoryDiff:
    category: str
    slug: str
    status: str  # "NEW" | "EXISTING" | "FOUND_ELSEWHERE"
    folders: tuple  # spec folders matched (EXISTING) or where criteria were found (FOUND_ELSEWHERE)
    matched_by: str  # "map" | "slug" | "content" | ""
    missing: dict = field(default_factory=dict)  # tier -> [criterion]
    milestone_changes: tuple = ()  # ((folder, recorded, server), ...)
    dates_not_found: tuple = ()  # folders whose requirements.md has no date
    missing_requirements_md: tuple = ()  # matched folders without requirements.md


@dataclass(frozen=True)
class Diff:
    milestone_date: str
    categories: list
    unmatched_specs: list  # folders matching no category, sorted
    map_problems: list  # mapping entries pointing at missing folders or unknown categories


@dataclass(frozen=True)
class WriteResult:
    category: str
    path: Path
    action: str  # "created" | "skipped_exists"


# ---------------------------------------------------------------------------
# Input: file, envelope, parsing
# ---------------------------------------------------------------------------

def load_file(path: str) -> dict:
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SyncError(f"cannot read {path}: {exc.__class__.__name__}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise SyncError(f"{path} is not valid JSON (line {exc.lineno}, column {exc.colno})")


def extract_payload(doc) -> dict:
    """Return the bare requirements object from the accepted shapes (design OD-1).

    Accepted: the bare object; {"result": <object>}; {"result": {"structuredContent": <object>}};
    {"result": {"content": [{"type": "text", "text": "<json>"}]}}. A JSON-RPC error raises.
    """
    if not isinstance(doc, dict):
        raise SyncError("response is not a JSON object")
    if "error" in doc and "result" not in doc:
        err = doc.get("error") or {}
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise SyncError(f"server returned a JSON-RPC error: {msg}")
    if "milestone_date" in doc or any(t in doc for t in TIERS):
        return doc
    result = doc.get("result")
    if isinstance(result, dict):
        if result.get("isError"):
            raise SyncError("server tool call reported an error (result.isError is true)")
        if isinstance(result.get("structuredContent"), dict):
            return extract_payload(result["structuredContent"])
        content = result.get("content")
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    try:
                        inner = json.loads(item["text"])
                    except json.JSONDecodeError:
                        continue
                    return extract_payload(inner)
            raise SyncError("result.content holds no JSON text item")
        if "milestone_date" in result or any(t in result for t in TIERS):
            return result
    raise SyncError("response has no requirements object (no milestone_date, no tiers, no result)")


def parse_snapshot(payload: dict) -> Snapshot:
    if not isinstance(payload, dict):
        raise SyncError("requirements payload is not a JSON object")
    date = payload.get("milestone_date")
    if not isinstance(date, str) or not date.strip():
        raise SyncError("response lacks milestone_date")
    present = [t for t in TIERS if t in payload]
    if not present:
        raise SyncError(f"response lacks all four tiers ({', '.join(TIERS)})")
    tiers: dict = {}
    for tier in present:
        value = payload[tier]
        if not isinstance(value, dict):
            raise SyncError(f"tier '{tier}' is not an object of category -> criteria")
        cats: dict = {}
        for cat, items in value.items():
            if not isinstance(cat, str) or not isinstance(items, list):
                raise SyncError(f"tier '{tier}', category '{cat}': expected a list of criteria")
            descs = []
            for i, item in enumerate(items, 1):
                if not isinstance(item, dict) or not isinstance(item.get("description"), str):
                    raise SyncError(f"tier '{tier}', category '{cat}', item {i}: expected an object with a string description")
                descs.append(item["description"])
            cats[cat] = descs
        tiers[tier] = cats
    return Snapshot(milestone_date=date, tiers=tiers)


def snapshot_to_json(s: Snapshot) -> dict:
    out: dict = {"milestone_date": s.milestone_date}
    for tier in TIERS:
        if tier in s.tiers:
            out[tier] = {cat: [{"description": d} for d in descs] for cat, descs in s.tiers[tier].items()}
    return out


# ---------------------------------------------------------------------------
# Slug, normalization, milestone date
# ---------------------------------------------------------------------------

def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def check_slugs(categories: list[str]) -> dict[str, str]:
    slugs: dict[str, str] = {}
    by_slug: dict[str, str] = {}
    for cat in categories:
        slug = slugify(cat)
        if not slug:
            raise SyncError(f"category '{cat}' gives an empty folder name")
        if slug in by_slug and by_slug[slug] != cat:
            raise SyncError(f"categories '{by_slug[slug]}' and '{cat}' give the same folder name '{slug}'")
        by_slug[slug] = cat
        slugs[cat] = slug
    return slugs


_QUOTES = str.maketrans({"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'", "\u00ab": '"', "\u00bb": '"'})


def normalize(text: str) -> str:
    """Lower case, unified quotes, no markdown emphasis or line markers, single spaces."""
    text = text.translate(_QUOTES).lower()
    text = re.sub(r"(?m)^\s*(?:>+\s*|[-*+]\s+|\d+\.\s+)", " ", text)  # blockquote and list markers
    text = re.sub(r"[*_`]", "", text)  # emphasis and code marks
    return re.sub(r"\s+", " ", text).strip()


def extract_milestone(spec_text: str) -> str | None:
    m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", spec_text)
    return m.group(1) if m else None


# ---------------------------------------------------------------------------
# Specs directory
# ---------------------------------------------------------------------------

def scan_specs(specs_dir: Path) -> dict[str, str | None]:
    """Folder name -> requirements.md text (None if absent). Hidden folders skipped."""
    if not specs_dir.is_dir():
        raise SyncError(f"specs directory not found: {specs_dir}")
    out: dict[str, str | None] = {}
    for child in sorted(specs_dir.iterdir()):
        if child.is_dir() and not child.name.startswith("."):
            req = child / "requirements.md"
            out[child.name] = req.read_text(encoding="utf-8") if req.is_file() else None
    return out


def load_category_map(specs_dir: Path) -> dict[str, list[str]]:
    path = specs_dir / MAP_FILE
    if not path.is_file():
        return {}
    raw = load_file(str(path))
    entries = raw.get("categories", raw) if isinstance(raw, dict) else None
    if not isinstance(entries, dict):
        raise SyncError(f"{path} must be an object of category -> folder or [folders]")
    out: dict[str, list[str]] = {}
    for cat, value in entries.items():
        if cat.startswith("_"):
            continue  # comments such as "_note"
        folders = [value] if isinstance(value, str) else value
        if not isinstance(folders, list) or not all(isinstance(f, str) and f for f in folders):
            raise SyncError(f"{path}: entry '{cat}' must be a folder name or a list of folder names")
        out[cat] = list(folders)
    return out


# ---------------------------------------------------------------------------
# Diff and report
# ---------------------------------------------------------------------------

def diff_snapshot(s: Snapshot, specs: dict[str, str | None], category_map: dict[str, list[str]] | None = None) -> Diff:
    category_map = category_map or {}
    slugs = check_slugs(s.categories())
    norm = {folder: normalize(text) for folder, text in specs.items() if text is not None}
    used: set[str] = set()
    problems: list[str] = []
    for cat, folders in category_map.items():
        if cat not in slugs:
            problems.append(f"category-map entry '{cat}' is not a category on the server")
        for f in folders:
            if f not in specs:
                problems.append(f"category-map entry '{cat}' points to missing folder '{f}'")
    results = []
    for cat in s.categories():
        slug = slugs[cat]
        crit = s.criteria(cat)
        mapped = [f for f in category_map.get(cat, []) if f in specs]
        if mapped:
            folders, how = mapped, "map"
        elif slug in specs:
            folders, how = [slug], "slug"
        else:
            folders, how = [], ""
        if folders:
            used.update(folders)
            text = " ".join(norm.get(f, "") for f in folders)
            missing: dict = {}
            for tier, desc in crit:
                if normalize(desc) not in text:
                    missing.setdefault(tier, []).append(desc)
            changes, no_date, no_req = [], [], []
            for f in folders:
                if specs[f] is None:
                    no_req.append(f)
                    continue
                recorded = extract_milestone(specs[f])
                if recorded is None:
                    no_date.append(f)
                elif recorded != s.milestone_date:
                    changes.append((f, recorded, s.milestone_date))
            results.append(CategoryDiff(cat, slug, "EXISTING", tuple(folders), how, missing,
                                        tuple(changes), tuple(no_date), tuple(no_req)))
            continue
        found_in = sorted({f for f, t in norm.items() for _, d in crit if normalize(d) in t})
        if found_in:
            text = " ".join(norm[f] for f in found_in)
            missing = {}
            for tier, desc in crit:
                if normalize(desc) not in text:
                    missing.setdefault(tier, []).append(desc)
            results.append(CategoryDiff(cat, slug, "FOUND_ELSEWHERE", tuple(found_in), "content", missing))
        else:
            results.append(CategoryDiff(cat, slug, "NEW", (), ""))
    # A folder holding found-elsewhere criteria is not "unmatched" either.
    for r in results:
        if r.status == "FOUND_ELSEWHERE":
            used.update(r.folders)
    unmatched = sorted(f for f in specs if f not in used)
    return Diff(s.milestone_date, results, unmatched, problems)


def render_report(d: Diff) -> str:
    lines = [f"Requirements sync report - server milestone {d.milestone_date}", ""]
    differences = False
    for c in d.categories:
        where = f" -> {', '.join(c.folders)} (by {c.matched_by})" if c.folders else ""
        lines.append(f"[{c.status}] {c.category} ({c.slug}){where}")
        if c.status == "NEW":
            differences = True
            lines.append("  no spec folder and no criterion found in any spec; --write creates a skeleton")
        if c.status == "FOUND_ELSEWHERE":
            differences = True
            lines.append(f"  criteria found in other specs; no skeleton will be written. Add it to {MAP_FILE} to track it")
        for tier in TIERS:
            for desc in c.missing.get(tier, []):
                differences = True
                lines.append(f"  MISSING_FROM_SPEC ({tier}): {desc}")
        for folder, recorded, server in c.milestone_changes:
            differences = True
            lines.append(f"  MILESTONE_CHANGED ({folder}): {recorded} -> {server}")
        for folder in c.missing_requirements_md:
            lines.append(f"  NOTE: {folder} has no requirements.md (all criteria counted as missing)")
        for folder in c.dates_not_found:
            lines.append(f"  NOTE: no milestone date found in {folder}/requirements.md")
    if d.unmatched_specs:
        lines.append("")
        for folder in d.unmatched_specs:
            lines.append(f"UNMATCHED_SPEC: {folder} (matches no server category; not a problem by itself)")
    if d.map_problems:
        lines.append("")
        for p in d.map_problems:
            differences = True
            lines.append(f"MAP_PROBLEM: {p}")
    lines.append("")
    if not differences:
        lines.append("Existing specs match the server.")
    lines.append(MATCHING_LIMITS)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Skeletons and writing
# ---------------------------------------------------------------------------

def render_skeleton(category: str, s: Snapshot) -> str:
    others = [c for c in s.categories() if c != category]
    out = [
        f"# Requirements - {category}",
        "",
        "## Introduction",
        "",
        f"This spec covers the **{category}** category for the milestone dated",
        f"**{s.milestone_date}**, as returned by the `solution-mcp` challenge server",
        "(`current_requirements`). The criteria below are copied verbatim from that",
        "source; nothing is inferred or added.",
        "",
        "## Requirements",
        "",
    ]
    n = 0
    for tier in TIERS:
        k = 0
        for desc in s.tiers.get(tier, {}).get(category, []):
            n += 1
            k += 1
            out += [
                f"### Requirement {n} - Criterion {k} ({tier})",
                "",
                f"Source: {category} criterion {k}, {tier} (verbatim) - \"{desc}\"",
                "",
                TODO_MARKER,
                "",
            ]
    out += ["## Out of scope", "", f"Other categories in the server response: {', '.join(others) if others else 'none'}.", ""]
    return "\n".join(out)


def write_skeletons(d: Diff, s: Snapshot, specs_dir: Path) -> list[WriteResult]:
    results: list[WriteResult] = []
    for c in d.categories:
        if c.status != "NEW":
            continue
        folder = specs_dir / c.slug
        path = folder / "requirements.md"
        try:
            folder.mkdir(parents=False, exist_ok=True)
        except FileExistsError:  # something that is not a folder already has this name
            raise SyncError(f"could not write {path}: {folder} exists and is not a folder")
        except OSError as exc:
            raise SyncError(f"could not write {path}: {exc.strerror or exc.__class__.__name__}")
        try:
            with open(path, "x", encoding="utf-8", newline="\n") as fh:
                fh.write(render_skeleton(c.category, s))
            results.append(WriteResult(c.category, path, "created"))
        except FileExistsError:
            results.append(WriteResult(c.category, path, "skipped_exists"))
        except OSError as exc:
            raise SyncError(f"could not write {path}: {exc.strerror or exc.__class__.__name__}")
    return results


# ---------------------------------------------------------------------------
# Network fetch (SigV4, as mcp_client.py)
# ---------------------------------------------------------------------------

def parse_region(url: str) -> str:
    host = urlsplit(url).hostname or ""
    if ".lambda-url." not in host:
        raise SyncError("MCP_URL must be an AWS Lambda Function URL")
    region = host.split(".lambda-url.", 1)[1].split(".", 1)[0]
    if not region:
        raise SyncError("MCP_URL must be an AWS Lambda Function URL")
    return region


def build_request(tool: str = "current_requirements", request_id: int = 1) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "method": "tools/call", "params": {"name": tool, "arguments": {}}}


def fetch_snapshot_payload(url: str, timeout: int = TIMEOUT_SECONDS) -> dict:
    """One signed tools/call. Error messages never include credentials or headers."""
    import socket
    import urllib.error
    import urllib.request

    region = parse_region(url)
    try:
        import botocore.session
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest
    except ImportError:
        raise SyncError("botocore is not installed; install scripts/requirements.txt (or use --from-file)")
    try:
        credentials = botocore.session.get_session().get_credentials()
    except Exception as exc:  # botocore raises many types (profile not found, SSO expired)
        raise SyncError(f"could not load AWS credentials ({exc.__class__.__name__})")
    if credentials is None:
        raise SyncError("no AWS credentials available")
    body = json.dumps(build_request()).encode("utf-8")
    req = AWSRequest(method="POST", url=url, data=body,
                     headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        SigV4Auth(credentials.get_frozen_credentials(), "lambda", region).add_auth(req)
    except Exception as exc:
        raise SyncError(f"could not sign the request ({exc.__class__.__name__})")
    try:
        with urllib.request.urlopen(
            urllib.request.Request(url, data=body, headers=dict(req.headers), method="POST"), timeout=timeout
        ) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        raise SyncError(f"server returned HTTP {exc.code} {exc.reason}")
    except urllib.error.URLError as exc:
        reason = exc.reason if isinstance(exc.reason, str) else exc.reason.__class__.__name__
        raise SyncError(f"could not reach the server ({reason})")
    except (socket.timeout, TimeoutError):
        raise SyncError(f"request timed out after {timeout} s")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise SyncError("server response is not valid JSON")
    if isinstance(doc, dict) and doc.get("error"):
        err = doc["error"]
        raise SyncError(f"server returned a JSON-RPC error: {err.get('message') if isinstance(err, dict) else err}")
    return doc


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Diff .kiro/specs against the challenge server's current requirements.")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="print the report only (default)")
    mode.add_argument("--write", action="store_true", help="also create requirements.md skeletons for NEW categories")
    p.add_argument("--from-file", metavar="PATH", help="read a saved response instead of calling the server")
    p.add_argument("--specs-dir", metavar="PATH", default=str(DEFAULT_SPECS_DIR), help="specs directory")
    return p


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:  # argparse printed its message (e.g. the option conflict); 0 for --help
        return exc.code if isinstance(exc.code, int) else 2
    try:
        if args.from_file:
            doc = load_file(args.from_file)
        else:
            url = os.environ.get("MCP_URL")
            if not url:
                raise SyncError("MCP_URL is not set (or use --from-file PATH)")
            doc = fetch_snapshot_payload(url)
        snapshot = parse_snapshot(extract_payload(doc))
        specs_dir = Path(args.specs_dir)
        diff = diff_snapshot(snapshot, scan_specs(specs_dir), load_category_map(specs_dir))
        sys.stdout.write(render_report(diff))
        if args.write:
            results = write_skeletons(diff, snapshot, specs_dir)
            if not results:
                print("No NEW categories; nothing written.")
            for r in results:
                print(f"{r.action}: {r.path}")
        return 0
    except SyncError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
