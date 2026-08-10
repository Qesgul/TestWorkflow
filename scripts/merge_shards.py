#!/usr/bin/env python3
"""将唯一租约 shard 合并到 run-state.json，并计算执行完整度与发布风险。"""

import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path


INCOMPLETE_CASE_STATUSES = {"BLOCKED", "AUTOMATION_ERROR", "NOT_RUN", "NEEDS_DECISION"}
INCOMPLETE_EXPLORATION_STATUSES = {"BLOCKED", "AUTOMATION_ERROR", "NOT_RUN"}


def load_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} 顶层必须是对象")
    return value


def save_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def assertion_passed(result: dict, assertion_id: str) -> bool:
    return any(
        assertion.get("assertion_id") == assertion_id and assertion.get("status") == "PASS"
        for step in result.get("step_results", [])
        if isinstance(step, dict)
        for assertion in step.get("assertions", [])
        if isinstance(assertion, dict)
    )


def exploration_focus_covered(item: dict, focus: str) -> bool:
    return item.get("status") == "NO_NEW_DEFECT" and focus in item.get("completed_focuses", [])


def benchmark_statuses(plan: dict, results: dict[str, dict], exploration_results: list[dict]) -> dict[str, str]:
    exploration_by_id = {item.get("charter_id"): item for item in exploration_results if isinstance(item, dict)}
    statuses: dict[str, str] = {}
    for benchmark in plan.get("historical_benchmarks", []):
        targets: list[bool] = []
        for target in benchmark.get("target_assertions", []):
            result = results.get(target.get("case_id"), {})
            targets.append(result.get("status") == "PASS" and assertion_passed(result, target.get("assertion_id", "")))
        for target in benchmark.get("target_exploration_focuses", []):
            item = exploration_by_id.get(target.get("exploration_id"), {})
            targets.append(exploration_focus_covered(item, target.get("focus", "")))
        statuses[benchmark.get("id", "")] = "COVERED" if targets and all(targets) else "UNRESOLVED"
    return statuses


def code_review_statuses(
    plan: dict,
    results: dict[str, dict],
    exploration_results: list[dict],
    defects: list[dict],
) -> dict[str, str]:
    exploration_by_id = {item.get("charter_id"): item for item in exploration_results if isinstance(item, dict)}
    statuses: dict[str, str] = {}
    for finding in plan.get("code_review", {}).get("findings", []):
        finding_id = finding.get("id", "")
        if finding.get("category") == "CODE_DEFECT" and finding.get("confidence") == "CONFIRMED":
            statuses[finding_id] = "MUST_FIX"
            continue
        if any(defect.get("source_code_review_id") == finding_id for defect in defects):
            statuses[finding_id] = "DEFECT_CONFIRMED"
            continue
        targets: list[bool] = []
        for target in finding.get("target_assertions", []):
            result = results.get(target.get("case_id"), {})
            targets.append(result.get("status") == "PASS" and assertion_passed(result, target.get("assertion_id", "")))
        for target in finding.get("target_exploration_focuses", []):
            item = exploration_by_id.get(target.get("exploration_id"), {})
            targets.append(exploration_focus_covered(item, target.get("focus", "")))
        if finding.get("runtime_validation") == "NOT_TESTABLE":
            statuses[finding_id] = "NOT_TESTABLE"
        elif targets and all(targets):
            statuses[finding_id] = "COVERED"
        else:
            statuses[finding_id] = "UNRESOLVED"
    return statuses


def testability_statuses(
    plan: dict,
    results: dict[str, dict],
    exploration_results: list[dict],
) -> dict[str, str]:
    exploration_by_id = {item.get("charter_id"): item for item in exploration_results if isinstance(item, dict)}
    statuses: dict[str, str] = {}
    for item in plan.get("code_review", {}).get("testability", {}).get("manifest", []):
        item_id = item.get("id", "")
        if item.get("status") != "READY":
            statuses[item_id] = item.get("status", "UNRESOLVED")
            continue
        targets: list[bool] = []
        for target in item.get("target_assertions", []):
            result = results.get(target.get("case_id"), {})
            targets.append(result.get("status") == "PASS" and assertion_passed(result, target.get("assertion_id", "")))
        for target in item.get("target_exploration_focuses", []):
            charter = exploration_by_id.get(target.get("exploration_id"), {})
            targets.append(exploration_focus_covered(charter, target.get("focus", "")))
        statuses[item_id] = "COVERED" if targets and all(targets) else "UNRESOLVED"
    return statuses


def execution_outcome(plan: dict, results: dict[str, dict], exploration_results: list[dict] | None = None) -> str:
    baseline_ids = {
        case["id"]
        for case in plan.get("cases", [])
        if case.get("source") != "MODEL_SUPPLEMENTED"
    }
    if not baseline_ids:
        return "INVALID"
    if baseline_ids - set(results):
        return "PARTIAL"
    if any(results[case_id].get("status") in INCOMPLETE_CASE_STATUSES for case_id in baseline_ids):
        return "PARTIAL"
    charters = {item.get("id") for item in plan.get("exploration_charters", [])}
    if charters:
        exploration_by_id = {item.get("charter_id"): item for item in exploration_results or [] if isinstance(item, dict)}
        if charters - set(exploration_by_id):
            return "PARTIAL"
        if any(item.get("status") in INCOMPLETE_EXPLORATION_STATUSES for item in exploration_by_id.values()):
            return "PARTIAL"
    return "COMPLETE"


def risk_advice(
    plan: dict,
    results: dict[str, dict],
    insights: list[dict] | None = None,
    defects: list[dict] | None = None,
    exploration_results: list[dict] | None = None,
) -> str:
    insights = insights or []
    defects = defects or []
    exploration_results = exploration_results or []
    review_statuses = code_review_statuses(plan, results, exploration_results, defects)
    review_by_id = {item.get("id"): item for item in plan.get("code_review", {}).get("findings", [])}
    for finding_id, status in review_statuses.items():
        finding = review_by_id.get(finding_id, {})
        if status == "MUST_FIX" and finding.get("severity") == "BLOCKER":
            return "CRITICAL"
        if status in {"MUST_FIX", "UNRESOLVED", "NOT_TESTABLE"} and finding.get("severity") in {"BLOCKER", "HIGH"}:
            return "HIGH"
    if any(item.get("severity") == "BLOCKER" for item in defects):
        return "CRITICAL"
    if any(item.get("severity") == "HIGH" for item in defects):
        return "HIGH"
    if any(item.get("risk") == "CRITICAL" for item in insights):
        return "CRITICAL"
    if any(item.get("risk") == "HIGH" for item in insights):
        return "HIGH"
    benchmark = benchmark_statuses(plan, results, exploration_results)
    if any(
        item.get("risk") == "HIGH" and benchmark.get(item.get("id")) != "COVERED"
        for item in plan.get("historical_benchmarks", [])
    ):
        return "HIGH"
    case_by_id = {case.get("id"): case for case in plan.get("cases", [])}
    if any(
        case_by_id.get(case_id, {}).get("priority") == "P0"
        and result.get("status") in INCOMPLETE_CASE_STATUSES
        for case_id, result in results.items()
    ):
        return "HIGH"
    if any(result.get("status") != "PASS" for result in results.values()) or insights:
        return "MEDIUM"
    return "LOW"


def merge_fact_items(existing: list[dict], incoming: list[dict], kind: str) -> list[dict]:
    merged: dict[str, dict] = {}
    for item in [*existing, *incoming]:
        item_id = item.get("id")
        if not item_id:
            raise ValueError(f"{kind} 缺少 id")
        previous = merged.get(item_id)
        if previous and previous != item:
            raise ValueError(f"{kind} id 冲突: {item_id}")
        merged[item_id] = item
    return list(merged.values())


def merge_defects(existing: list[dict], incoming: list[dict]) -> list[dict]:
    merged = merge_fact_items(existing, [], "defect")
    by_signature = {
        (item.get("failure_signature"), item.get("source_exploration_id")): item
        for item in merged
        if item.get("failure_signature")
    }
    for defect in incoming:
        defect_id = defect.get("id")
        if defect_id in {item.get("id") for item in merged}:
            merged = merge_fact_items(merged, [defect], "defect")
            continue
        key = (defect.get("failure_signature"), defect.get("source_exploration_id"))
        canonical = by_signature.get(key) if defect.get("failure_signature") else None
        if canonical:
            canonical["related_case_ids"] = sorted(set(canonical.get("related_case_ids", [])) | set(defect.get("related_case_ids", [])))
            canonical["evidence"] = sorted(set(canonical.get("evidence", [])) | set(defect.get("evidence", [])))
            continue
        merged.append(defect)
        if defect.get("failure_signature"):
            by_signature[key] = defect
    return merged


def shard_cases(batch: dict, shard: dict, completed_only: bool) -> list[dict]:
    expected = set(batch.get("case_ids", []))
    completed = set(shard.get("completed_case_ids", []))
    pending = set(shard.get("pending_case_ids", []))
    result_ids = {item.get("case_id") for item in shard.get("results", []) if isinstance(item, dict)}
    if not completed <= expected or not pending <= expected or completed & pending:
        raise ValueError(f"shard 用例集合非法: {batch.get('shard')}")
    if result_ids != completed:
        raise ValueError(f"shard 结果与 completed_case_ids 不一致: {batch.get('shard')}")
    if completed_only and (shard.get("batch_status") != "completed" or completed != expected or pending):
        raise ValueError(f"已完成批次 shard 未闭合: {batch.get('shard')}")
    return list(shard.get("results", []))


def merge(plan_path: Path, state_path: Path) -> dict:
    plan = load_json(plan_path)
    state = load_json(state_path)
    if state.get("plan_sha256") != hashlib.sha256(plan_path.read_bytes()).hexdigest():
        raise ValueError("run-state 与 release-plan 不一致")
    run_dir = state_path.parent
    merged: dict[str, dict] = {
        item["case_id"]: item
        for item in state.get("results", [])
        if isinstance(item, dict)
        and plan.get("cases")
        and next((case for case in plan["cases"] if case.get("id") == item.get("case_id")), {}).get("execution", {}).get("contract_status") == "NEEDS_DECISION"
    }
    anomalies = list(state.get("anomalies", []))
    defects = list(state.get("defects", []))
    for batch in state.get("execution_plan", {}).get("batches", []):
        shard_path = run_dir / batch.get("shard", "")
        if not shard_path.is_file():
            if batch.get("lease_status") == "completed":
                raise ValueError(f"已完成批次缺少 shard: {batch.get('batch_id')}")
            continue
        shard = load_json(shard_path)
        if shard.get("batch_id") != batch.get("batch_id"):
            raise ValueError(f"shard batch_id 不一致: {batch.get('shard')}")
        results = shard_cases(batch, shard, batch.get("lease_status") == "completed")
        for result in results:
            case_id = result.get("case_id")
            if case_id in merged:
                raise ValueError(f"重复用例结果: {case_id}")
            merged[case_id] = result
        anomalies = merge_fact_items(anomalies, shard.get("anomalies", []), "anomaly")
        defects = merge_defects(defects, shard.get("defects", []))
    ordered_ids = [case.get("id") for case in plan.get("cases", [])]
    state["results"] = [merged[case_id] for case_id in ordered_ids if case_id in merged]
    state["anomalies"] = anomalies
    state["defects"] = defects
    result_by_id = {item["case_id"]: item for item in state["results"]}
    exploration_state = state.setdefault("exploration", {"status": "PENDING", "results": []})
    if not plan.get("exploration_charters") and exploration_state.get("status") == "PENDING":
        exploration_state["status"] = "COMPLETED"
    exploration = exploration_state.get("results", [])
    state["execution_outcome"] = execution_outcome(plan, result_by_id, exploration)
    state["risk_advice"] = risk_advice(plan, result_by_id, state.get("insights", []), defects, exploration)
    all_completed = state.get("execution_plan", {}).get("batches") and all(
        item.get("lease_status") == "completed" for item in state["execution_plan"]["batches"]
    )
    run = state.setdefault("run", {})
    if all_completed and state["execution_outcome"] == "COMPLETE" and run.get("status") == "RUNNING":
        run["status"] = "COMPLETED"
        run["finished_at"] = datetime.now().astimezone().isoformat()
    elif run.get("status") in {"ABORTED", "BUILD_CHANGED"} and not run.get("finished_at"):
        run["finished_at"] = datetime.now().astimezone().isoformat()
    orchestration = state.setdefault("orchestration", {"status": "ACTIVE", "last_progress_at": None, "interventions": []})
    if run.get("status") == "COMPLETED" and not any(
        item.get("outcome") == "OPEN" for item in orchestration.get("interventions", [])
    ):
        orchestration["status"] = "COMPLETED"
    save_json(state_path, state)
    return state


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--run-state", required=True)
    args = parser.parse_args()
    try:
        state = merge(Path(args.plan).resolve(), Path(args.run_state).resolve())
    except ValueError as exc:
        print(json.dumps({"status": "FAILED", "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({
        "status": "MERGED",
        "result_count": len(state.get("results", [])),
        "execution_outcome": state.get("execution_outcome"),
        "risk_advice": state.get("risk_advice"),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
