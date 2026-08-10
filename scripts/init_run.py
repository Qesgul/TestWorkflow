#!/usr/bin/env python3
"""从 release-plan.json 初始化 Run。"""

import argparse
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path


def init_run(plan_path: Path, output: Path) -> Path:
    plan_bytes = plan_path.read_bytes()
    plan = json.loads(plan_bytes)
    timestamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    safe_name = re.sub(r'[<>:"/\\|?*\s]+', "-", plan["requirement"]["name"]).strip("-") or "release"
    run_dir = output / f"{safe_name}-run-{timestamp}"
    for relative in (
        "shards",
        "evidence/screenshots",
        "evidence/dom",
        "evidence/network",
        "evidence/scripts",
        "evidence/console",
        "evidence/receipts",
    ):
        (run_dir / relative).mkdir(parents=True, exist_ok=True)

    state = {
        "schema_version": "3.0",
        "plan_sha256": hashlib.sha256(plan_bytes).hexdigest(),
        "run": {
            "run_id": f"run-{timestamp}",
            "started_at": datetime.now().astimezone().isoformat(),
            "finished_at": None,
            "status": "RUNNING",
        },
        "environment": {
            "status": "PENDING",
            "endpoints": [],
            "worker_bindings": [],
            "execution_mode": "serial",
            "fallback_reason": None,
            "build_epoch": None,
            "build_changed": False,
            "session_profiles": [],
        },
        "execution_plan": {"batches": []},
        "orchestration": {"status": "ACTIVE", "last_progress_at": None, "interventions": []},
        "data_registry": {"marker": timestamp[-3:], "items": [], "cleanup": []},
        "results": [],
        "observability": {
            "sentinel_policy": "STRICT",
            "sentinels": [
                "CONSOLE_ERROR",
                "PAGE_ERROR",
                "REQUEST_FAILURE",
                "UNEXPECTED_HTTP_ERROR",
                "UNEXPECTED_NAVIGATION",
                "UNEXPECTED_DIALOG",
                "UNEXPECTED_TOAST",
            ],
            "silent_recovery_count": 0,
        },
        "anomalies": [],
        "defects": [],
        "exploration": {"status": "PENDING", "results": []},
        "recovery": {"entries": []},
        "insight_review": {"status": "PENDING", "sources": []},
        "insights": [],
        "execution_outcome": None,
        "risk_advice": None,
    }
    (run_dir / "run-state.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return run_dir


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    run_dir = init_run(Path(args.plan).resolve(), Path(args.output).resolve())
    print(json.dumps({"status": "CREATED", "run_dir": str(run_dir)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
