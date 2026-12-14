"""Phase 2 browser acceptance (P2-14b): run every maintained Phase 2 browser runner in order.

Each runner intercepts every API request and terminal socket, so the data is fixture data and
nothing reaches FastAPI or a cluster. This shows UI behavior for platform-admin, operator and
viewer; server-side authorization is shown by backend/tests/test_phase2_acceptance.py, and live
workload behavior by the Step 13 gate. Requires a current UI on PHASE2_UI_BASE (default
http://127.0.0.1:3001). Source scripts/dev-env.sh first and run with the backend virtualenv.

Writes an allowlisted summary to .tools/phase2-step12/browser-acceptance.json (ignored).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNNERS = (
    "check-phase2-workspaces.py",
    "check-phase2-mutations.py",
    "check-phase2-explorer.py",
    "check-phase2-operations.py",
)
ROLES = os.environ.get("PHASE2_ROLES", "platform-admin,operator,viewer")
TIMEOUT = 1800


def main() -> int:
    base = os.environ.get("PHASE2_UI_BASE", "http://127.0.0.1:3001")
    results = []
    for runner in RUNNERS:
        started = time.monotonic()
        try:
            completed = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / runner)],
                env={**os.environ, "PHASE2_ROLES": ROLES, "PHASE2_UI_BASE": base},
                capture_output=True,
                text=True,
                timeout=TIMEOUT,
            )
            passed, code = completed.returncode == 0, completed.returncode
            tail = (completed.stdout + completed.stderr).strip().splitlines()[-3:]
        except subprocess.TimeoutExpired:
            passed, code, tail = False, None, [f"timed out after {TIMEOUT} s"]
        results.append(
            {
                "runner": runner,
                "passed": passed,
                "exit_code": code,
                "seconds": round(time.monotonic() - started, 1),
                "last_lines": tail,
            }
        )
        print(f"{'PASS' if passed else 'FAIL'} {runner} ({results[-1]['seconds']} s)", flush=True)
        if not passed:
            print("\n".join(tail), flush=True)
    summary = {
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "ui_base": base,
        "roles": ROLES.split(","),
        "data": "fixture: every API request and terminal socket intercepted; not live qualification",
        "passed": all(result["passed"] for result in results),
        "runners": results,
    }
    out = ROOT / ".tools/phase2-step12"
    out.mkdir(parents=True, exist_ok=True)
    (out / "browser-acceptance.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(("PASS" if summary["passed"] else "FAIL") + f": {len(RUNNERS)} runners, roles {ROLES}", flush=True)
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
