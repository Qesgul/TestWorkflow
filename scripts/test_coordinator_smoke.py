#!/usr/bin/env python3
"""协调器最小回归：租约、重派、主控干预、回执与暂停。"""

import json
import tempfile
from argparse import Namespace
from pathlib import Path

from run_coordinator import (
    claim_batch,
    complete_batch,
    record_call,
    record_cleanup,
    record_intervention,
    register_data,
    reopen_batch,
    set_build,
    transition,
)


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        run_dir = Path(directory)
        (run_dir / "evidence/receipts").mkdir(parents=True)
        state_path = run_dir / "run-state.json"
        state_path.write_text(
            json.dumps(
                {
                    "run": {"status": "RUNNING"},
                    "environment": {
                        "endpoints": [
                            {
                                "id": "browser-a",
                                "tool_namespace": "mcp__playwright_a",
                                "instance_id": "instance-a",
                            }
                        ],
                        "worker_bindings": [
                            {"execution_unit_id": "worker-a", "endpoint_id": "browser-a", "status": "READY"}
                        ],
                    },
                    "execution_plan": {
                        "batches": [
                            {
                                "batch_id": "BATCH-1",
                                "execution_unit_id": "worker-a",
                                "lease_status": "pending",
                                "case_ids": ["TC-001"],
                                "shard": "shards/BATCH-1.json",
                            }
                        ]
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        claimed = claim_batch(state_path, "worker-a", 60)
        assert claimed["batch"]["lease_status"] == "leased"
        opened = record_intervention(
            state_path,
            "BATCH-1",
            "AGENT_STALLED",
            "两个心跳周期无进展",
            "重开批次并换 Agent",
            "OPEN",
        )
        assert reopen_batch(state_path, "BATCH-1", "Agent 停滞")["status"] == "REOPENED"
        assert claim_batch(state_path, "worker-a", 60)["batch"]["reopen_count"] == 1
        resolved = record_intervention(
            state_path,
            "BATCH-1",
            "AGENT_STALLED",
            "新 Agent 已接管",
            "继续执行未完成用例",
            "REASSIGNED",
        )
        assert resolved["id"] == opened["id"] and resolved["outcome"] == "REASSIGNED"
        try:
            complete_batch(state_path, "worker-a", "BATCH-1")
            raise AssertionError("未闭合 shard 不应完成批次")
        except ValueError:
            pass
        (run_dir / "shards").mkdir()
        (run_dir / "shards/BATCH-1.json").write_text(
            json.dumps(
                {
                    "batch_id": "BATCH-1",
                    "batch_status": "completed",
                    "completed_case_ids": ["TC-001"],
                    "pending_case_ids": [],
                    "results": [{"case_id": "TC-001"}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        assert complete_batch(state_path, "worker-a", "BATCH-1")["status"] == "COMPLETED"
        receipt = record_call(
            Namespace(
                run_state=str(state_path),
                unit="worker-a",
                kind="playwright_action",
                producer="playwright_mcp",
                call_ref="call/1",
                case_id="TC-001",
                action_id="ACT-1",
                assertion_id=None,
                step_id=None,
                operation="click",
                url="https://example.test",
                started_at=None,
                finished_at=None,
            )
        )
        assert (run_dir / receipt["receipt"]).is_file()
        data = register_data(state_path, "worker-a", "TC-001", "q7A-template", "cleanup-template")
        assert record_cleanup(state_path, data["id"], "PASS", "已删除")["status"] == "PASS"
        assert set_build(state_path, "build-1", "header")["status"] == "BUILD_OK"
        assert set_build(state_path, "build-2", "header")["status"] == "BUILD_CHANGED"
        assert transition(state_path, "PAUSED")["status"] == "PAUSED"
        final_state = json.loads(state_path.read_text(encoding="utf-8"))
        interventions = final_state["orchestration"]["interventions"]
        assert len(interventions) == 1 and not any(item["outcome"] == "OPEN" for item in interventions)
    print("coordinator smoke passed")


if __name__ == "__main__":
    main()
