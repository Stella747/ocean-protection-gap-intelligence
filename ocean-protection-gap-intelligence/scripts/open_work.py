"""List the open weekly requirements from frontend/requirements-status.json.

Read-only and deterministic: no network, no AWS, no LLM, and nothing is written.
The JSON file is the single source of truth for what is done. This script only
reads it and prints what is still open, week by week.

Each open requirement is marked:
- BLOCKED: the file gives a non-empty `blocked_by` text (for example data we do
  not have yet). The text is printed.
- BUILDABLE: no `blocked_by`. It can be worked on now. The `note` says what is
  already built or what is waiting for the Tester.
Weeks the official server has not published yet are listed as "not published".
`done` flags are never changed here; only the Tester sets them (see squad.md).

Usage:
    python scripts/open_work.py [--file PATH] [--week N] [--json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

DEFAULT_FILE = Path(__file__).resolve().parents[1] / "frontend" / "requirements-status.json"
BLOCKED = "blocked"
BUILDABLE = "buildable"


class OpenWorkError(Exception):
    """An expected failure with a user-facing message (printed as 'error: ...', exit 1)."""


def load_status(path: Path) -> dict:
    """Read and check the status file. Raises OpenWorkError when it is not usable."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise OpenWorkError(f"file not found: {path}") from None
    except (OSError, ValueError) as exc:
        raise OpenWorkError(f"cannot read {path}: {exc}") from None
    check_status(data)
    return data


def check_status(data: object) -> None:
    """Same checks as frontend/js/progress.js readWeeks, plus requirement fields we print."""
    if not isinstance(data, dict) or not isinstance(data.get("weeks"), list):
        raise OpenWorkError("status file must be an object with a 'weeks' list")
    for entry in data["weeks"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("week"), int) or isinstance(entry.get("week"), bool):
            raise OpenWorkError("every week needs an integer 'week'")
        if not isinstance(entry.get("published"), bool) or not isinstance(entry.get("requirements"), list):
            raise OpenWorkError(f"week {entry['week']}: needs boolean 'published' and a 'requirements' list")
        for req in entry["requirements"]:
            if not isinstance(req, dict) or not isinstance(req.get("done"), bool):
                raise OpenWorkError(f"week {entry['week']}: every requirement needs a boolean 'done'")
            if not isinstance(req.get("id"), str) or not req["id"]:
                raise OpenWorkError(f"week {entry['week']}: every requirement needs an 'id'")


def _clean(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def open_items(data: dict, week: int | None = None) -> list[dict]:
    """Open (done: false) requirements of published weeks, in week then file order."""
    items = []
    for entry in sorted(data["weeks"], key=lambda e: e["week"]):
        if week is not None and entry["week"] != week:
            continue
        if not entry["published"]:
            continue
        for req in entry["requirements"]:
            if req["done"]:
                continue
            blocked_by = _clean(req.get("blocked_by"))
            items.append(
                {
                    "week": entry["week"],
                    "date": _clean(entry.get("date")),
                    "id": req["id"],
                    "text": _clean(req.get("text")),
                    "status": BLOCKED if blocked_by else BUILDABLE,
                    "blocked_by": blocked_by,
                    "note": _clean(req.get("note")),
                }
            )
    return items


def unpublished_weeks(data: dict, week: int | None = None) -> list[dict]:
    return [
        {"week": e["week"], "date": _clean(e.get("date"))}
        for e in sorted(data["weeks"], key=lambda e: e["week"])
        if not e["published"] and (week is None or e["week"] == week)
    ]


def summary(data: dict, items: list[dict]) -> dict:
    published = [e for e in data["weeks"] if e["published"]]
    total = sum(len(e["requirements"]) for e in published)
    done = sum(1 for e in published for r in e["requirements"] if r["done"])
    return {
        "published_requirements": total,
        "done": done,
        "open": len(items),
        "buildable": sum(1 for i in items if i["status"] == BUILDABLE),
        "blocked": sum(1 for i in items if i["status"] == BLOCKED),
    }


def format_report(data: dict, week: int | None = None) -> str:
    """Plain-text report. ASCII only so it prints on any Windows console."""
    items = open_items(data, week)
    stats = summary(data, open_items(data))
    lines = [
        "Open requirements (from frontend/requirements-status.json)",
        f"Published requirements: {stats['published_requirements']}, done: {stats['done']}, "
        f"open: {stats['open']} (buildable {stats['buildable']}, blocked {stats['blocked']})",
    ]
    weeks_seen = []
    for item in items:
        if item["week"] not in weeks_seen:
            weeks_seen.append(item["week"])
            lines.append("")
            date = f" ({item['date']})" if item["date"] else ""
            lines.append(f"Week {item['week']}{date}")
        label = "BLOCKED" if item["status"] == BLOCKED else "BUILDABLE"
        lines.append(f"  [{label}] {item['id']}: {item['text']}")
        if item["blocked_by"]:
            lines.append(f"      blocked by: {item['blocked_by']}")
        if item["note"]:
            lines.append(f"      note: {item['note']}")
    if not items:
        lines.append("")
        lines.append("No open requirements in the published weeks" + (f" for week {week}." if week else "."))
    pending = unpublished_weeks(data, week)
    if pending:
        lines.append("")
        for p in pending:
            date = f" ({p['date']})" if p["date"] else ""
            lines.append(f"Week {p['week']}{date}: not published yet")
    return "\n".join(lines) + "\n"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="List open weekly requirements from the status file (read-only).")
    p.add_argument("--file", metavar="PATH", default=str(DEFAULT_FILE), help="status file to read")
    p.add_argument("--week", type=int, metavar="N", help="only this week")
    p.add_argument("--json", action="store_true", help="print JSON instead of text")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        data = load_status(Path(args.file))
    except OpenWorkError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        items = open_items(data, args.week)
        out = {
            "summary": summary(data, open_items(data)),
            "open": items,
            "not_published": unpublished_weeks(data, args.week),
        }
        print(json.dumps(out, indent=2, ensure_ascii=True))
    else:
        sys.stdout.write(format_report(data, args.week))
    return 0


if __name__ == "__main__":
    sys.exit(main())
