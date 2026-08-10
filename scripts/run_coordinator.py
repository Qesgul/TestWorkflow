#!/usr/bin/env python3
"""Run 的轻量协调器：批次租约、心跳、回执、暂停与终止。"""

import argparse
import json
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path


def now() -> str:
    return datetime.now().astimezone().isoformat()


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, state: dict) -> None:
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


@contextmanager
def locked(state_path: Path, timeout_seconds: int = 15):
    lock_path = state_path.with_suffix(".lock")
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(descriptor, now().encode("utf-8"))
            os.close(descriptor)
            break
        except FileExistsError:
            if lock_path.exists() and time.time() - lock_path.stat().st_mtime > 120:
                lock_path.unlink(missing_ok=True)
                continue
            if time.monotonic() >= deadline:
                raise TimeoutError(f"无法获取协调锁: {lock_path}")
            time.sleep(0.1)
    try:
        yield load(state_path)
    finally:
        lock_path.unlink(missing_ok=True)


def write_state(state_path: Path, mutate) -> dict:
    with locked(state_path) as state:
        output = mutate(state)
        save(state_path, state)
        return output


def binding(state: dict, unit_id: str) -> dict:
    for item in state.get("environment", {}).get("worker_bindings", []):
        if item.get("execution_unit_id") == unit_id and item.get("status") == "READY":
            return item
    raise ValueError(f"执行单元不可用: {unit_id}")


def claim_batch(state_path: Path, unit_id: str, lease_seconds: int) -> dict:
    def mutate(state: dict) -> dict:
        if state.get("run", {}).get("status", "RUNNING") != "RUNNING":
            raise ValueError("Run 不在 RUNNING 状态")
        target = binding(state, unit_id)
        current = datetime.now().astimezone()
        for batch in state.get("execution_plan", {}).get("batches", []):
            if batch.get("execution_unit_id") != unit_id:
                continue
            expired = datetime.fromisoformat(batch["lease_expires_at"]) <= current if batch.get("lease_expires_at") else False
            if batch.get("lease_status") not in {"pending", "leased"} or (batch.get("lease_status") == "leased" and not expired):
                continue
            batch["lease_status"] = "leased"
            batch["lease_owner"] = unit_id
            batch["lease_started_at"] = now()
            batch.setdefault("started_at", batch["lease_started_at"])
            batch["lease_heartbeat_at"] = now()
            batch["lease_expires_at"] = (current + timedelta(seconds=lease_seconds)).isoformat()
            batch["endpoint_id"] = target["endpoint_id"]
            return {"batch": batch, "endpoint_id": target["endpoint_id"]}
        return {"batch": None}

    return write_state(state_path, mutate)


def heartbeat(state_path: Path, unit_id: str, batch_id: str, lease_seconds: int) -> dict:
    def mutate(state: dict) -> dict:
        batch = next(item for item in state["execution_plan"]["batches"] if item.get("batch_id") == batch_id)
        if batch.get("lease_owner") != unit_id or batch.get("lease_status") != "leased":
            raise ValueError("批次未由当前执行单元持有")
        batch["lease_heartbeat_at"] = now()
        batch["lease_expires_at"] = (datetime.now().astimezone() + timedelta(seconds=lease_seconds)).isoformat()
        return {"batch_id": batch_id, "status": "HEARTBEAT"}

    return write_state(state_path, mutate)


def complete_batch(state_path: Path, unit_id: str, batch_id: str) -> dict:
    """仅在 shard 已完整落盘时收口租约，避免续跑重复领取已完成批次。"""
    run_dir = state_path.parent

    def mutate(state: dict) -> dict:
        batch = next(item for item in state["execution_plan"]["batches"] if item.get("batch_id") == batch_id)
        if batch.get("lease_owner") != unit_id or batch.get("lease_status") != "leased":
            raise ValueError("批次未由当前执行单元持有")
        shard_path = run_dir / batch.get("shard", "")
        if not shard_path.is_file():
            raise ValueError("批次 shard 不存在")
        shard = load(shard_path)
        expected = set(batch.get("case_ids", []))
        completed = set(shard.get("completed_case_ids", []))
        result_ids = {item.get("case_id") for item in shard.get("results", []) if isinstance(item, dict)}
        if (
            shard.get("batch_id") != batch_id
            or shard.get("batch_status") != "completed"
            or completed != expected
            or result_ids != expected
            or shard.get("pending_case_ids")
        ):
            raise ValueError("批次 shard 尚未完整闭合")
        batch["lease_status"] = "completed"
        batch["finished_at"] = now()
        batch["lease_expires_at"] = None
        state.setdefault("orchestration", {})["last_progress_at"] = batch["finished_at"]
        return {"batch_id": batch_id, "status": "COMPLETED"}

    return write_state(state_path, mutate)


def reopen_batch(state_path: Path, batch_id: str, reason: str) -> dict:
    """保留 shard 已落盘事实，将未闭合批次重新放回队列。"""
    def mutate(state: dict) -> dict:
        if state.get("run", {}).get("status") not in {"RUNNING", "PAUSED"}:
            raise ValueError("Run 不允许重开批次")
        batch = next(item for item in state["execution_plan"]["batches"] if item.get("batch_id") == batch_id)
        if batch.get("lease_status") == "completed":
            raise ValueError("已完成批次不能重开")
        history = batch.setdefault("attempt_history", [])
        history.append(
            {
                "lease_owner": batch.get("lease_owner"),
                "lease_started_at": batch.get("lease_started_at"),
                "lease_heartbeat_at": batch.get("lease_heartbeat_at"),
                "reason": reason,
                "closed_at": now(),
            }
        )
        batch["lease_status"] = "pending"
        batch["lease_owner"] = None
        batch["lease_started_at"] = None
        batch["lease_heartbeat_at"] = None
        batch["lease_expires_at"] = None
        batch["reopen_count"] = batch.get("reopen_count", 0) + 1
        return {"batch_id": batch_id, "status": "REOPENED", "reopen_count": batch["reopen_count"]}

    return write_state(state_path, mutate)


def record_intervention(
    state_path: Path,
    batch_id: str,
    problem_type: str,
    detail: str,
    action: str,
    outcome: str,
    evidence: list[str] | None = None,
) -> dict:
    """记录主控对停滞、漏执行或方案问题的诊断与处置。"""
    allowed_problems = {
        "AGENT_STALLED",
        "EXECUTION_INCOMPLETE",
        "AUTOMATION_FAILURE",
        "SESSION_FAILURE",
        "ENDPOINT_FAILURE",
        "PLAN_GAP",
    }
    allowed_outcomes = {"OPEN", "RESOLVED", "REASSIGNED", "REPLANNED", "ESCALATED"}
    if problem_type not in allowed_problems or outcome not in allowed_outcomes:
        raise ValueError("主控干预类型或结果非法")

    def mutate(state: dict) -> dict:
        if batch_id not in {item.get("batch_id") for item in state.get("execution_plan", {}).get("batches", [])}:
            raise ValueError("主控干预引用未知批次")
        orchestration = state.setdefault("orchestration", {"status": "ACTIVE", "last_progress_at": None, "interventions": []})
        if outcome != "OPEN":
            existing = next(
                (
                    item
                    for item in reversed(orchestration["interventions"])
                    if item.get("batch_id") == batch_id
                    and item.get("problem_type") == problem_type
                    and item.get("outcome") == "OPEN"
                ),
                None,
            )
            if existing:
                existing.update(
                    {
                        "detail": detail,
                        "action": action,
                        "outcome": outcome,
                        "evidence": sorted(set(existing.get("evidence", [])) | set(evidence or [])),
                        "resolved_at": now(),
                    }
                )
                return existing
        entry = {
            "id": f"INT-{len(orchestration['interventions']) + 1:03d}",
            "batch_id": batch_id,
            "problem_type": problem_type,
            "detail": detail,
            "action": action,
            "outcome": outcome,
            "evidence": evidence or [],
            "recorded_at": now(),
        }
        orchestration["interventions"].append(entry)
        return entry

    return write_state(state_path, mutate)


def record_call(args: argparse.Namespace) -> dict:
    state_path = Path(args.run_state).resolve()
    run_dir = state_path.parent

    def mutate(state: dict) -> dict:
        endpoint_id = binding(state, args.unit)["endpoint_id"]
        endpoint = next(item for item in state["environment"]["endpoints"] if item.get("id") == endpoint_id)
        receipt = {
            "kind": args.kind,
            "producer": args.producer,
            "call_ref": args.call_ref,
            "started_at": args.started_at or now(),
            "finished_at": args.finished_at or now(),
            "case_id": args.case_id,
            "action_id": args.action_id,
            "assertion_id": args.assertion_id,
            "step_id": args.step_id,
            "operation": args.operation,
            "url": args.url,
            "endpoint_id": endpoint_id,
            "tool_namespace": endpoint.get("tool_namespace"),
            "instance_id": endpoint.get("instance_id"),
        }
        if args.kind == "sentinel_snapshot":
            receipt["anomaly_ids"] = [item for item in args.anomaly_ids.split(",") if item]
        receipt = {key: value for key, value in receipt.items() if value is not None}
        safe_ref = re.sub(r'[^A-Za-z0-9_.-]+', "-", args.call_ref)
        name = f"{args.case_id or 'endpoint'}-{args.action_id or args.assertion_id or args.step_id or args.kind}-{safe_ref}.json"
        relative = Path("evidence/receipts") / name
        (run_dir / relative).write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        state.setdefault("orchestration", {})["last_progress_at"] = receipt["finished_at"]
        return {"receipt": str(relative).replace("\\", "/")}

    return write_state(state_path, mutate)


def set_build(state_path: Path, fingerprint: str, source: str) -> dict:
    def mutate(state: dict) -> dict:
        environment = state.setdefault("environment", {})
        epoch = environment.get("build_epoch")
        if epoch and epoch.get("fingerprint") != fingerprint:
            environment["build_changed"] = True
            state.setdefault("run", {})["status"] = "BUILD_CHANGED"
            return {"status": "BUILD_CHANGED", "previous": epoch.get("fingerprint"), "current": fingerprint}
        environment["build_epoch"] = {"fingerprint": fingerprint, "source": source, "verified_at": now()}
        return {"status": "BUILD_OK", "fingerprint": fingerprint}

    return write_state(state_path, mutate)


def transition(state_path: Path, status: str) -> dict:
    def mutate(state: dict) -> dict:
        state.setdefault("run", {})["status"] = status
        if status == "ABORTED":
            state["run"]["aborted_at"] = now()
        return {"status": status}

    return write_state(state_path, mutate)


def register_data(state_path: Path, unit_id: str, case_id: str, name: str, cleanup_script: str | None) -> dict:
    def mutate(state: dict) -> dict:
        binding(state, unit_id)
        registry = state.setdefault("data_registry", {"marker": "", "items": [], "cleanup": []})
        item_id = f"DATA-{len(registry['items']) + 1}"
        item = {
            "id": item_id,
            "name": name,
            "owner_unit_id": unit_id,
            "owner_case_id": case_id,
            "cleanup_script": cleanup_script,
            "created_at": now(),
        }
        registry["items"].append(item)
        return item

    return write_state(state_path, mutate)


def record_cleanup(state_path: Path, data_id: str, status: str, detail: str) -> dict:
    def mutate(state: dict) -> dict:
        registry = state.setdefault("data_registry", {"marker": "", "items": [], "cleanup": []})
        if data_id not in {item.get("id") for item in registry["items"]}:
            raise ValueError(f"未知测试数据: {data_id}")
        entry = {"data_id": data_id, "status": status, "detail": detail, "completed_at": now()}
        registry["cleanup"].append(entry)
        return entry

    return write_state(state_path, mutate)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    claim = sub.add_parser("claim-batch")
    claim.add_argument("--run-state", required=True)
    claim.add_argument("--unit", required=True)
    claim.add_argument("--lease-seconds", type=int, default=60)
    beat = sub.add_parser("heartbeat")
    beat.add_argument("--run-state", required=True)
    beat.add_argument("--unit", required=True)
    beat.add_argument("--batch-id", required=True)
    beat.add_argument("--lease-seconds", type=int, default=60)
    complete = sub.add_parser("complete-batch")
    complete.add_argument("--run-state", required=True)
    complete.add_argument("--unit", required=True)
    complete.add_argument("--batch-id", required=True)
    reopen = sub.add_parser("reopen-batch")
    reopen.add_argument("--run-state", required=True)
    reopen.add_argument("--batch-id", required=True)
    reopen.add_argument("--reason", required=True)
    intervene = sub.add_parser("record-intervention")
    intervene.add_argument("--run-state", required=True)
    intervene.add_argument("--batch-id", required=True)
    intervene.add_argument("--problem-type", required=True)
    intervene.add_argument("--detail", required=True)
    intervene.add_argument("--action", required=True)
    intervene.add_argument("--outcome", required=True)
    intervene.add_argument("--evidence", action="append", default=[])
    call = sub.add_parser("record-call")
    call.add_argument("--run-state", required=True)
    call.add_argument("--unit", required=True)
    call.add_argument("--kind", choices=("playwright_action", "assertion", "endpoint_verification", "sentinel_snapshot"), required=True)
    call.add_argument("--producer", default="playwright_mcp")
    call.add_argument("--call-ref", required=True)
    call.add_argument("--case-id")
    call.add_argument("--action-id")
    call.add_argument("--assertion-id")
    call.add_argument("--step-id")
    call.add_argument("--operation")
    call.add_argument("--url")
    call.add_argument("--started-at")
    call.add_argument("--finished-at")
    call.add_argument("--anomaly-ids", default="")
    build = sub.add_parser("set-build")
    build.add_argument("--run-state", required=True)
    build.add_argument("--fingerprint", required=True)
    build.add_argument("--source", required=True)
    data = sub.add_parser("register-data")
    data.add_argument("--run-state", required=True)
    data.add_argument("--unit", required=True)
    data.add_argument("--case-id", required=True)
    data.add_argument("--name", required=True)
    data.add_argument("--cleanup-script")
    cleanup = sub.add_parser("record-cleanup")
    cleanup.add_argument("--run-state", required=True)
    cleanup.add_argument("--data-id", required=True)
    cleanup.add_argument("--status", choices=("PASS", "FAILED", "SKIPPED"), required=True)
    cleanup.add_argument("--detail", required=True)
    for name, status in (("pause-run", "PAUSED"), ("abort-run", "ABORTED"), ("resume-run", "RUNNING")):
        item = sub.add_parser(name)
        item.add_argument("--run-state", required=True)
        item.set_defaults(status=status)
    args = parser.parse_args()
    if args.command == "claim-batch":
        output = claim_batch(Path(args.run_state).resolve(), args.unit, args.lease_seconds)
    elif args.command == "heartbeat":
        output = heartbeat(Path(args.run_state).resolve(), args.unit, args.batch_id, args.lease_seconds)
    elif args.command == "complete-batch":
        output = complete_batch(Path(args.run_state).resolve(), args.unit, args.batch_id)
    elif args.command == "reopen-batch":
        output = reopen_batch(Path(args.run_state).resolve(), args.batch_id, args.reason)
    elif args.command == "record-intervention":
        output = record_intervention(
            Path(args.run_state).resolve(),
            args.batch_id,
            args.problem_type,
            args.detail,
            args.action,
            args.outcome,
            args.evidence,
        )
    elif args.command == "record-call":
        output = record_call(args)
    elif args.command == "set-build":
        output = set_build(Path(args.run_state).resolve(), args.fingerprint, args.source)
    elif args.command == "register-data":
        output = register_data(Path(args.run_state).resolve(), args.unit, args.case_id, args.name, args.cleanup_script)
    elif args.command == "record-cleanup":
        output = record_cleanup(Path(args.run_state).resolve(), args.data_id, args.status, args.detail)
    else:
        output = transition(Path(args.run_state).resolve(), args.status)
    print(json.dumps(output, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
