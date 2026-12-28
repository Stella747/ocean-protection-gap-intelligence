"""Smoke check: start the app locally, hit key endpoints, then stop it.

Usage (repo root):
    .venv\\Scripts\\python.exe scripts/smoke_check.py

Exit code 0 = pass, 1 = fail. Standard library only.

The app is started on a free local port (not 8000, so it will not clash with a
dev server). Data endpoints may return 503 when their processed data has not
been built; that is the designed graceful state and counts as a pass. A 500 or
a connection failure counts as a fail.

/countries is not checked: it currently returns 500 because
data/processed/ground_truth.json does not exist (known, predates this check).
"""
from __future__ import annotations

import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STARTUP_TIMEOUT_S = 40
REQUEST_TIMEOUT_S = 15

# path -> statuses that count as a pass
CHECKS = [
    ("/", {200}),
    ("/health", {200}),
    ("/eez?limit=1", {200, 503}),
    ("/country-boundaries", {200, 503}),
    ("/regions?week=1&limit=1", {200, 503}),
    ("/api/upload", {200}),
]


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get_status(base: str, path: str) -> int | None:
    """HTTP status for GET base+path, or None if the server is unreachable."""
    try:
        with urllib.request.urlopen(base + path, timeout=REQUEST_TIMEOUT_S) as r:
            return r.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except (urllib.error.URLError, OSError):
        return None


def wait_until_ready(proc: subprocess.Popen, base: str) -> bool:
    deadline = time.monotonic() + STARTUP_TIMEOUT_S
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        if get_status(base, "/health") == 200:
            return True
        time.sleep(0.5)
    return False


def stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def main() -> int:
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    cmd = [
        sys.executable, "-m", "uvicorn", "backend.api.main:app",
        "--host", "127.0.0.1", "--port", str(port),
    ]
    failures: list[str] = []
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=err)
        try:
            if not wait_until_ready(proc, base):
                failures.append("app did not become ready (/health never returned 200)")
            else:
                for path, ok in CHECKS:
                    status = get_status(base, path)
                    passed = status in ok
                    print(f"{'PASS' if passed else 'FAIL'}  {path}  -> {status}")
                    if not passed:
                        failures.append(
                            f"{path} returned {status}, expected one of {sorted(ok)}"
                        )
        finally:
            stop(proc)
        if failures:
            err.seek(0)
            tail = err.read().decode("utf-8", "replace")[-2000:]
            print("\nSMOKE CHECK FAILED")
            for f in failures:
                print(" -", f)
            if tail.strip():
                print("\nServer log (tail):\n" + tail)
            return 1
    print("\nSMOKE CHECK PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())