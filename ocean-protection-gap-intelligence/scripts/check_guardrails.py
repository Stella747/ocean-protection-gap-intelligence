"""Checks backend/config/guardrails.json and (optionally) shows what it would do with a message.

    python scripts/check_guardrails.py
    python scripts/check_guardrails.py --try "write me a poem" --try "How protected is Fiji?"

Exit code 0 when the file is valid, 1 when it has problems (the app would then use its built-in
defaults). Makes no network call and needs no AWS access.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.services import guardrails  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", type=Path, default=guardrails.CONFIG_FILE, help="settings file to check")
    parser.add_argument("--try", dest="messages", action="append", default=[], metavar="MESSAGE",
                        help="show the decision for this message (can be repeated)")
    args = parser.parse_args()

    guardrails.CONFIG_FILE = args.file
    try:
        raw = json.loads(args.file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        print(f"FAIL  {args.file}: cannot read ({exc})")
        return 1
    problems = guardrails.validate(raw)
    if problems:
        print(f"FAIL  {args.file}")
        for p in problems:
            print(f"  - {p}")
        print("The app would ignore this file and use the built-in defaults.")
        return 1

    cfg = guardrails.load()
    print(f"OK    {args.file.name}: enabled={cfg['enabled']}, mode={cfg['mode']}, "
          f"{len(cfg['allowed_terms'])} allowed terms (+ ontology: {cfg['use_ontology_terms']}), "
          f"{len(cfg['blocked_phrases'])} blocked phrases")
    for message in args.messages:
        rule = guardrails.refusal_rule(message)
        print(f"  {'REFUSED (' + rule + ')' if rule else 'allowed':<24} {message}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
