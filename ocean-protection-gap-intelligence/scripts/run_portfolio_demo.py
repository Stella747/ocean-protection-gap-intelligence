"""Build and run the synthetic public portfolio demo."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.build_portfolio_demo import DEFAULT_OUTPUT, build_demo  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8000, type=int)
    parser.add_argument("--no-rebuild", action="store_true")
    args = parser.parse_args()

    runtime = ROOT / "runtime-test" / ".portfolio-runtime"
    if not args.no_rebuild or not (runtime / "data" / "processed" / "releases" / "week1.parquet").exists():
        build_demo(runtime)

    os.environ.update({
        "OCEAN_LLM": "off",
        "CHAT_AGENT_ENABLED": "false",
        "AGENTS_WARM": "0",
        "AWS_EC2_METADATA_DISABLED": "true",
    })
    os.chdir(runtime)
    print(f"Synthetic portfolio demo: http://{args.host}:{args.port}")
    print("All map shapes and figures are fabricated for demonstration.")
    uvicorn.run("backend.api.main:app", host=args.host, port=args.port, reload=False)


if __name__ == "__main__":
    main()
