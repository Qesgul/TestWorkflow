#!/usr/bin/env python3
"""校验 release-plan.json 与 run-state.json 的可信执行契约。"""

import argparse
import hashlib
import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from import_cases import case_fingerprint, load_cases
from merge_shards import execution_outcome, risk_advice


from validation_common import (
    ANOMALY_STATUSES,
    ANOMALY_TYPES,
    CASE_SOURCES,
    CASE_STATUSES,
    DEFECT_SOURCES,
    DEFECT_STATUSES,
    DEFECT_SEVERITIES,
    FORBIDDEN_SCRIPT_PARAMS,
    INSIGHT_TYPES,
    EXPLORATION_STATUSES,
    INTERACTIVE,
    NOT_RUN_REASONS,
    PLACEHOLDER,
    RISK_LEVELS,
    STABILITIES,
    WEAK_ASSERTION,
    load_json,
    load_receipt,
    parse_time,
    receipt_within_batch,
    scan_secrets,
    validate_evidence,
)


from validation_plan import validate_plan


def validate_run(plan_path: Path, plan: dict, run_state_path: Path, final: bool) -> list[str]:
    errors: list[str] = []
    state = load_json(run_state_path, errors)
    run_dir = run_state_path.parent.resolve()
    if state.get("schema_version") != "3.0":
        errors.append("run-state schema_version 必须为 3.0")
    expected_digest = hashlib.sha256(plan_path.read_bytes()).hexdigest()
    if state.get("plan_sha256") != expected_digest:
        errors.append("run-state 与当前 release-plan 不一致")

    environment = state.get("environment", {})
    run_status = state.get("run", {}).get("status")
    if final and run_status not in {"COMPLETED", "ABORTED", "BUILD_CHANGED"}:
        errors.append("最终 Run 状态必须为 COMPLETED、ABORTED 或 BUILD_CHANGED")
    build_epoch = environment.get("build_epoch") if isinstance(environment, dict) else None
    if final and (not isinstance(build_epoch, dict) or not build_epoch.get("fingerprint") or not build_epoch.get("verified_at")):
        errors.append("最终 Run 缺少 build 指纹")
    if final and environment.get("build_changed") is True and run_status == "COMPLETED":
        errors.append("Build 已变化的 Run 不得标记 COMPLETED")
    receipt_calls: dict[str, Path] = {}
    receipt_dir = run_dir / "evidence" / "receipts"
    if receipt_dir.is_dir():
        for receipt_path in receipt_dir.glob("*.json"):
            receipt = load_json(receipt_path, errors)
            call_ref = receipt.get("call_ref")
            if call_ref:
                if call_ref in receipt_calls:
                    errors.append(f"执行回执 call_ref 重复: {call_ref}")
                receipt_calls[call_ref] = receipt_path
    endpoints = environment.get("endpoints", []) if isinstance(environment, dict) else []
    ready = [item for item in endpoints if isinstance(item, dict) and item.get("status") == "READY"]
    ready_by_id = {item.get("id"): item for item in ready if item.get("id")}
    if final and environment.get("status") not in {"READY", "DEGRADED"}:
        errors.append("最终 Run 环境预检未完成")
    if final and not ready:
        errors.append("最终 Run 没有可用 Playwright MCP endpoint")
    for endpoint in ready:
        for field in ("id", "tool_namespace", "instance_id", "profiles"):
            if not endpoint.get(field):
                errors.append(f"READY endpoint 缺少 {field}")
        if final:
            receipt = load_receipt(
                endpoint.get("verification_receipt"),
                run_dir,
                f"endpoint.{endpoint.get('id')}.verification_receipt",
                {
                    "kind": "endpoint_verification",
                    "producer": "playwright_mcp",
                    "endpoint_id": endpoint.get("id"),
                    "tool_namespace": endpoint.get("tool_namespace"),
                    "instance_id": endpoint.get("instance_id"),
                },
                errors,
            )
            if not receipt.get("url"):
                errors.append(f"endpoint.{endpoint.get('id')} 回执缺少 url")
    namespaces = {item.get("tool_namespace") for item in ready}
    instances = {item.get("instance_id") for item in ready}
    if environment.get("execution_mode") == "parallel":
        if len(ready) < 2 or len(namespaces) != len(ready) or len(instances) != len(ready):
            errors.append("并行模式没有两个真实独立 endpoint")
    elif final and plan.get("worker_pool", {}).get("requested_endpoints", 0) >= 2 and not environment.get("fallback_reason"):
        errors.append("串行降级缺少 fallback_reason")

    bindings = environment.get("worker_bindings", []) if isinstance(environment, dict) else []
    binding_by_unit: dict[str, dict] = {}
    bound_endpoints: set[str] = set()
    for index, binding in enumerate(bindings if isinstance(bindings, list) else []):
        where = f"worker_bindings[{index}]"
        unit_id = binding.get("execution_unit_id") if isinstance(binding, dict) else None
        endpoint_id = binding.get("endpoint_id") if isinstance(binding, dict) else None
        if not unit_id or unit_id in binding_by_unit or endpoint_id in bound_endpoints:
            errors.append(f"{where} 执行单元或 endpoint 缺失/重复")
            continue
        if endpoint_id not in ready_by_id or binding.get("status") != "READY":
            errors.append(f"{where} 未绑定 READY endpoint")
        binding_by_unit[unit_id] = binding
        bound_endpoints.add(endpoint_id)
    if final and not binding_by_unit:
        errors.append("最终 Run 缺少执行单元绑定")
    if environment.get("execution_mode") == "parallel" and len(binding_by_unit) < 2:
        errors.append("并行模式缺少两个独立执行单元")

    cases = plan.get("cases", [])
    case_by_id = {case["id"]: case for case in cases if isinstance(case, dict) and case.get("id")}
    charter_by_id = {
        charter["id"]: charter
        for charter in plan.get("exploration_charters", [])
        if isinstance(charter, dict) and charter.get("id")
    }
    code_review_finding_ids = {
        item.get("id")
        for item in plan.get("code_review", {}).get("findings", [])
        if isinstance(item, dict) and item.get("id")
    }
    scope_exclusions = set(plan.get("authorization", {}).get("approved_scope_exclusions", []))
    batches = state.get("execution_plan", {}).get("batches", [])
    assigned: set[str] = set()
    intervals: dict[str, list[tuple[datetime, datetime, str]]] = {}
    scheduled: list[tuple[datetime, datetime, str, set[str]]] = []
    batch_by_case: dict[str, dict] = {}
    shard_paths: set[str] = set()
    lease_ids: set[str] = set()
    shard_results: dict[str, dict] = {}
    for index, batch in enumerate(batches if isinstance(batches, list) else []):
        where = f"batches[{index}]"
        if not isinstance(batch, dict):
            errors.append(f"{where} 必须为对象")
            continue
        for field in (
            "batch_id",
            "lane_id",
            "endpoint_id",
            "execution_unit_id",
            "lease_id",
            "state_phase",
            "session_epoch",
            "case_ids",
            "lease_status",
            "shard",
        ):
            if field not in batch:
                errors.append(f"{where} 缺少 {field}")
        binding = binding_by_unit.get(batch.get("execution_unit_id"))
        if not binding or binding.get("endpoint_id") != batch.get("endpoint_id"):
            errors.append(f"{where} 执行单元与 endpoint 绑定不一致")
        lease_id = batch.get("lease_id")
        if not lease_id or lease_id in lease_ids:
            errors.append(f"{where} lease_id 缺失或重复")
        lease_ids.add(lease_id)
        for case_id in batch.get("case_ids", []):
            if case_id not in case_by_id:
                errors.append(f"{where} 引用未知用例 {case_id}")
            if case_id in assigned:
                errors.append(f"{where} 重复分配用例 {case_id}")
            assigned.add(case_id)
            batch_by_case[case_id] = batch
            case = case_by_id.get(case_id, {})
            execution = case.get("execution", {})
            if execution.get("execution_lane") != batch.get("lane_id"):
                errors.append(f"{where}/{case_id} lane 与 release-plan 不一致")
            if execution.get("state_phase") != batch.get("state_phase"):
                errors.append(f"{where}/{case_id} 状态阶段与 release-plan 不一致")
            endpoint = ready_by_id.get(batch.get("endpoint_id"))
            if not endpoint:
                errors.append(f"{where} 使用未验活 endpoint")
            elif execution.get("session_profile") not in endpoint.get("profiles", []):
                errors.append(f"{where}/{case_id} endpoint 不支持 session_profile")
        if len(batch.get("case_ids", [])) > plan.get("worker_pool", {}).get("batch_size", 20):
            errors.append(f"{where} 超过批次上限")
        shard = batch.get("shard")
        if shard in shard_paths:
            errors.append(f"{where} 重复 shard 路径")
        elif shard:
            shard_paths.add(shard)
            shard_file = run_dir / shard
            if final and not shard_file.is_file():
                errors.append(f"{where} shard 不存在: {shard}")
            elif shard_file.is_file():
                shard_doc = load_json(shard_file, errors)
                if shard_doc.get("schema_version") != "3.0":
                    errors.append(f"{where} shard schema_version 必须为 3.0")
                expected_cases = set(batch.get("case_ids", []))
                completed_cases = set(shard_doc.get("completed_case_ids", []))
                pending_cases = set(shard_doc.get("pending_case_ids", []))
                if shard_doc.get("batch_id") != batch.get("batch_id"):
                    errors.append(f"{where} shard batch_id 不一致")
                if final and shard_doc.get("batch_status") != "completed":
                    errors.append(f"{where} shard 未完成")
                if final and (completed_cases != expected_cases or pending_cases):
                    errors.append(f"{where} shard completed/pending 未闭合")
                for shard_result in shard_doc.get("results", []):
                    case_id = shard_result.get("case_id")
                    if case_id not in expected_cases:
                        errors.append(f"{where} shard 包含批次外用例 {case_id}")
                    if case_id in shard_results:
                        errors.append(f"不同 shard 重复结果: {case_id}")
                    shard_results[case_id] = shard_result
                shard_case_ids = {
                    result.get("case_id")
                    for result in shard_doc.get("results", [])
                    if isinstance(result, dict)
                }
                if final and shard_case_ids != expected_cases:
                    errors.append(f"{where} shard 结果未覆盖完整批次")
        if final and batch.get("lease_status") != "completed":
            errors.append(f"{where} 最终状态不是 completed")
        start, finish = parse_time(batch.get("started_at")), parse_time(batch.get("finished_at"))
        if final and (not start or not finish or finish < start):
            errors.append(f"{where} 缺少有效执行时间")
        elif start and finish:
            intervals.setdefault(str(batch.get("endpoint_id")), []).append((start, finish, str(batch.get("batch_id"))))
            resources = {
                resource
                for case_id in batch.get("case_ids", [])
                for resource in case_by_id.get(case_id, {}).get("execution", {}).get("exclusive_resources", [])
            }
            scheduled.append((start, finish, str(batch.get("batch_id")), resources))
    for endpoint, values in intervals.items():
        ordered = sorted(values)
        for previous, current in zip(ordered, ordered[1:]):
            if current[0] < previous[1]:
                errors.append(f"endpoint {endpoint} 批次时间重叠: {previous[2]} / {current[2]}")
    for index, left in enumerate(scheduled):
        for right in scheduled[index + 1 :]:
            if left[0] < right[1] and right[0] < left[1] and left[3] & right[3]:
                errors.append(f"并行批次独占资源冲突: {left[2]} / {right[2]}")
    if final:
        for case_id, case in case_by_id.items():
            current = batch_by_case.get(case_id)
            if not current:
                continue
            current_start = parse_time(current.get("started_at"))
            for dependency in case.get("execution", {}).get("depends_on_case_ids", []):
                dependency_batch = batch_by_case.get(dependency)
                dependency_finish = parse_time(dependency_batch.get("finished_at")) if dependency_batch else None
                if not dependency_batch or not current_start or not dependency_finish or dependency_finish > current_start:
                    errors.append(f"{case_id} 在依赖 {dependency} 完成前执行")

    orchestration = state.get("orchestration")
    if final and not isinstance(orchestration, dict):
        errors.append("最终 Run 缺少主控闭环状态")
        orchestration = {}
    elif not isinstance(orchestration, dict):
        orchestration = {}
    interventions = orchestration.get("interventions", [])
    if not isinstance(interventions, list):
        errors.append("orchestration.interventions 必须为数组")
        interventions = []
    intervention_ids: set[str] = set()
    batch_ids = {item.get("batch_id") for item in batches if isinstance(item, dict)}
    allowed_problems = {
        "AGENT_STALLED", "EXECUTION_INCOMPLETE", "AUTOMATION_FAILURE",
        "SESSION_FAILURE", "ENDPOINT_FAILURE", "PLAN_GAP",
    }
    allowed_outcomes = {"OPEN", "RESOLVED", "REASSIGNED", "REPLANNED", "ESCALATED"}
    for index, item in enumerate(interventions):
        where = f"orchestration.interventions[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{where} 必须为对象")
            continue
        intervention_id = item.get("id")
        if not intervention_id or intervention_id in intervention_ids:
            errors.append(f"{where} id 缺失或重复")
        intervention_ids.add(intervention_id)
        if item.get("batch_id") not in batch_ids:
            errors.append(f"{where} batch_id 无效")
        if item.get("problem_type") not in allowed_problems or item.get("outcome") not in allowed_outcomes:
            errors.append(f"{where} 问题类型或结果非法")
        for field in ("detail", "action", "recorded_at"):
            if not item.get(field):
                errors.append(f"{where} 缺少 {field}")
        if item.get("evidence"):
            validate_evidence(item.get("evidence"), run_dir, f"{where}.evidence", errors)
    if final and run_status == "COMPLETED":
        if orchestration.get("status") != "COMPLETED":
            errors.append("最终 Run 主控闭环尚未完成")
        if any(item.get("outcome") == "OPEN" for item in interventions):
            errors.append("最终 Run 存在未关闭的主控干预")

    if final:
        executable_ids = {
            case_id
            for case_id, case in case_by_id.items()
            if case.get("execution", {}).get("contract_status") == "COMPILED"
        }
        missing_assignments = executable_ids - assigned
        if missing_assignments:
            errors.append(f"用例未进入任何批次: {sorted(missing_assignments)}")
        unexpected_assignments = assigned - executable_ids
        if unexpected_assignments:
            errors.append(f"不可执行用例被分配到批次: {sorted(unexpected_assignments)}")

    observability = state.get("observability", {})
    required_sentinels = {
        "CONSOLE_ERROR",
        "PAGE_ERROR",
        "REQUEST_FAILURE",
        "UNEXPECTED_HTTP_ERROR",
        "UNEXPECTED_NAVIGATION",
        "UNEXPECTED_DIALOG",
        "UNEXPECTED_TOAST",
    }
    if not isinstance(observability, dict) or observability.get("sentinel_policy") != "STRICT":
        errors.append("Run 必须启用 STRICT 全局异常哨兵")
        observability = {}
    elif not required_sentinels <= set(observability.get("sentinels", [])):
        errors.append("Run 全局异常哨兵不完整")
    if not isinstance(state.get("anomalies"), list) or not isinstance(state.get("defects"), list):
        errors.append("Run 缺少 anomalies 或 defects 事实集合")

    anomaly_by_id: dict[str, dict] = {}
    for index, anomaly in enumerate(state.get("anomalies", [])):
        where = f"anomalies[{index}]"
        if not isinstance(anomaly, dict):
            errors.append(f"{where} 必须为对象")
            continue
        anomaly_id = anomaly.get("id")
        if not anomaly_id or anomaly_id in anomaly_by_id:
            errors.append(f"{where} id 缺失或重复")
            continue
        anomaly_by_id[anomaly_id] = anomaly
        if anomaly.get("case_id") not in case_by_id:
            errors.append(f"{where} case_id 无效")
        if anomaly.get("source_exploration_id") and anomaly.get("source_exploration_id") not in charter_by_id:
            errors.append(f"{where} source_exploration_id 无效")
        if anomaly.get("type") not in ANOMALY_TYPES or anomaly.get("status") not in ANOMALY_STATUSES:
            errors.append(f"{where} 类型或状态非法")
        for field in ("summary", "actual", "expected_context"):
            if not anomaly.get(field):
                errors.append(f"{where} 缺少 {field}")
        validate_evidence(anomaly.get("evidence"), run_dir, f"{where}.evidence", errors)
        if anomaly.get("status") != "OPEN" and not anomaly.get("classification_reason"):
            errors.append(f"{where} 已分类异常缺少 classification_reason")
        if anomaly.get("status") == "CONFIRMED_DEFECT" and not anomaly.get("defect_id"):
            errors.append(f"{where} CONFIRMED_DEFECT 缺少 defect_id")

    defect_by_id: dict[str, dict] = {}
    for index, defect in enumerate(state.get("defects", [])):
        where = f"defects[{index}]"
        if not isinstance(defect, dict):
            errors.append(f"{where} 必须为对象")
            continue
        defect_id = defect.get("id")
        if not defect_id or defect_id in defect_by_id:
            errors.append(f"{where} id 缺失或重复")
            continue
        defect_by_id[defect_id] = defect
        if defect.get("source") not in DEFECT_SOURCES or defect.get("status") not in DEFECT_STATUSES:
            errors.append(f"{where} 来源或状态非法")
        if defect.get("first_case_id") not in case_by_id:
            errors.append(f"{where} first_case_id 无效")
        if defect.get("source_exploration_id") and defect.get("source_exploration_id") not in charter_by_id:
            errors.append(f"{where} source_exploration_id 无效")
        if defect.get("source_code_review_id") and defect.get("source_code_review_id") not in code_review_finding_ids:
            errors.append(f"{where} source_code_review_id 无效")
        if not isinstance(defect.get("related_case_ids"), list) or defect.get("first_case_id") not in defect.get("related_case_ids", []):
            errors.append(f"{where} related_case_ids 必须包含 first_case_id")
        if defect.get("severity") not in DEFECT_SEVERITIES:
            errors.append(f"{where} severity 非法")
        for field in (
            "failure_signature",
            "title",
            "module",
            "scenario",
            "preconditions",
            "page_url",
            "endpoint_id",
            "session_profile",
            "actual",
            "expected",
            "impact_scope",
            "discovered_at",
        ):
            if not defect.get(field):
                errors.append(f"{where} 缺少 {field}")
        reproduction_steps = defect.get("reproduction_steps")
        if (
            not isinstance(reproduction_steps, list)
            or not reproduction_steps
            or not all(isinstance(step, str) and step.strip() for step in reproduction_steps)
        ):
            errors.append(f"{where} reproduction_steps 必须为非空步骤数组")
        reproducibility = defect.get("reproducibility")
        if not isinstance(reproducibility, dict):
            errors.append(f"{where} 缺少 reproducibility")
        else:
            attempts = reproducibility.get("attempts")
            reproduced = reproducibility.get("reproduced")
            if (
                not isinstance(attempts, int)
                or not isinstance(reproduced, int)
                or attempts < 1
                or reproduced < 1
                or reproduced > attempts
            ):
                errors.append(f"{where} reproducibility 次数非法")
        if not parse_time(defect.get("discovered_at")):
            errors.append(f"{where} discovered_at 必须为有效时间")
        endpoint = ready_by_id.get(defect.get("endpoint_id"), {})
        if not endpoint:
            errors.append(f"{where} endpoint_id 未验活")
        elif defect.get("session_profile") not in endpoint.get("profiles", []):
            errors.append(f"{where} session_profile 与 endpoint 不匹配")
        if not isinstance(defect.get("workaround_available"), bool) or not isinstance(defect.get("risk_factors"), list):
            errors.append(f"{where} workaround_available 或 risk_factors 非法")
        confirmation = defect.get("confirmation")
        if not isinstance(confirmation, dict) or confirmation.get("result") not in {"REPRODUCED", "NOT_REPLAYED_UNSAFE"}:
            errors.append(f"{where} 缺少有效 confirmation")
        validate_evidence(defect.get("evidence"), run_dir, f"{where}.evidence", errors)
    for anomaly in anomaly_by_id.values():
        if anomaly.get("defect_id") and anomaly.get("defect_id") not in defect_by_id:
            errors.append(f"异常 {anomaly.get('id')} 引用未知 defect")
        elif anomaly.get("status") == "CONFIRMED_DEFECT" and defect_by_id.get(anomaly.get("defect_id"), {}).get("source") != "CONFIRMED_ANOMALY":
            errors.append(f"异常 {anomaly.get('id')} 关联缺陷来源不正确")
    for defect in defect_by_id.values():
        if defect.get("source") == "CONFIRMED_ANOMALY" and not any(
            anomaly.get("defect_id") == defect.get("id") for anomaly in anomaly_by_id.values()
        ):
            errors.append(f"缺陷 {defect.get('id')} 缺少确认异常来源")
    if final and any(item.get("status") == "OPEN" for item in anomaly_by_id.values()):
        errors.append("最终 Run 存在未分类异常")

    results = state.get("results", [])
    result_by_id: dict[str, dict] = {}
    unplanned_recovery_by_case: dict[str, list[str]] = {}
    for index, result in enumerate(results if isinstance(results, list) else []):
        where = f"results[{index}]"
        if not isinstance(result, dict):
            errors.append(f"{where} 必须为对象")
            continue
        case_id = result.get("case_id")
        if case_id not in case_by_id:
            errors.append(f"{where} 引用未知用例 {case_id}")
            continue
        if case_id in result_by_id:
            errors.append(f"用例存在重复最终结果: {case_id}")
        result_by_id[case_id] = result
        status = result.get("status")
        if status not in CASE_STATUSES:
            errors.append(f"{where} status 非法")
            continue
        if not isinstance(result.get("attempts"), int) or result.get("attempts", 0) < 1:
            errors.append(f"{where} attempts 必须 >= 1")
        stability = result.get("stability", "STABLE")
        if stability not in STABILITIES:
            errors.append(f"{where} stability 非法")

        execution = case_by_id[case_id].get("execution", {})
        required_actions = {
            action["id"]: action
            for action in execution.get("required_actions", [])
            if isinstance(action, dict) and action.get("id")
        }
        assertions = {
            assertion["id"]: assertion
            for step in execution.get("steps", [])
            for assertion in step.get("assertions", [])
            if isinstance(assertion, dict) and assertion.get("id")
        }
        planned_steps = {
            step["id"]: step
            for step in execution.get("steps", [])
            if isinstance(step, dict) and step.get("id")
        }
        performed = {
            action.get("action_id"): action
            for action in result.get("performed_actions", [])
            if isinstance(action, dict)
        }
        step_results = {
            step.get("step_id"): step
            for step in result.get("step_results", [])
            if isinstance(step, dict)
        }
        assertion_results = {
            assertion.get("assertion_id"): assertion
            for step in step_results.values()
            if isinstance(step, dict)
            for assertion in step.get("assertions", [])
            if isinstance(assertion, dict)
        }
        result_observability = result.get("observability", {})
        observed_anomaly_ids = result_observability.get("observed_anomaly_ids", []) if isinstance(result_observability, dict) else []
        unplanned_actions = result_observability.get("unplanned_recovery_actions", []) if isinstance(result_observability, dict) else []
        case_anomaly_ids = {
            anomaly_id
            for anomaly_id, anomaly in anomaly_by_id.items()
            if anomaly.get("case_id") == case_id
        }
        if final and execution.get("contract_status") == "COMPILED":
            batch = batch_by_case.get(case_id, {})
            endpoint = ready_by_id.get(batch.get("endpoint_id"), {})
            if not isinstance(result_observability, dict):
                errors.append(f"{case_id} 缺少异常哨兵记录")
            if not isinstance(observed_anomaly_ids, list) or not all(isinstance(item, str) for item in observed_anomaly_ids):
                errors.append(f"{case_id} observed_anomaly_ids 必须为字符串数组")
                observed_anomaly_ids = []
            if set(observed_anomaly_ids) != case_anomaly_ids:
                errors.append(f"{case_id} 异常哨兵结果与异常事实不一致")
            if not isinstance(unplanned_actions, list) or not all(isinstance(item, str) and item for item in unplanned_actions):
                errors.append(f"{case_id} unplanned_recovery_actions 必须为非空字符串数组")
                unplanned_actions = []
            receipt = load_receipt(
                result_observability.get("sentinel_receipt") if isinstance(result_observability, dict) else None,
                run_dir,
                f"{case_id}.observability.sentinel_receipt",
                {
                    "kind": "sentinel_snapshot",
                    "producer": "playwright_mcp",
                    "case_id": case_id,
                    "endpoint_id": batch.get("endpoint_id"),
                    "tool_namespace": endpoint.get("tool_namespace"),
                    "instance_id": endpoint.get("instance_id"),
                },
                errors,
            )
            receipt_anomaly_ids = receipt.get("anomaly_ids", [])
            if not isinstance(receipt_anomaly_ids, list) or not all(isinstance(item, str) for item in receipt_anomaly_ids):
                errors.append(f"{case_id} 异常哨兵回执 anomaly_ids 非法")
                receipt_anomaly_ids = []
            if set(receipt_anomaly_ids) != set(observed_anomaly_ids):
                errors.append(f"{case_id} 异常哨兵回执与结果不一致")
            if not receipt.get("url"):
                errors.append(f"{case_id} 异常哨兵回执缺少 url")
            receipt_within_batch(receipt, batch, f"{case_id}.observability", errors)
            if unplanned_actions:
                unplanned_recovery_by_case[case_id] = unplanned_actions
            if status == "PASS":
                unresolved = [
                    anomaly_id
                    for anomaly_id in observed_anomaly_ids
                    if anomaly_by_id.get(anomaly_id, {}).get("status") not in {"EXPECTED", "DISMISSED"}
                ]
                if unresolved:
                    errors.append(f"{case_id} PASS 存在未解释异常: {unresolved}")
                if unplanned_actions:
                    errors.append(f"{case_id} PASS 存在静默恢复动作")
        if status == "PASS":
            batch = batch_by_case.get(case_id, {})
            endpoint = ready_by_id.get(batch.get("endpoint_id"), {})
            for step_id in planned_steps:
                if step_id not in step_results or step_results[step_id].get("status") != "PASS":
                    errors.append(f"{case_id} PASS 缺少成功步骤 {step_id}")
            for action_id, expected_action in required_actions.items():
                actual_action = performed.get(action_id)
                if not actual_action or actual_action.get("status") != "PASS":
                    errors.append(f"{case_id} PASS 缺少成功动作 {action_id}")
                    continue
                if actual_action.get("type") != expected_action.get("type"):
                    errors.append(f"{case_id}/{action_id} 动作类型不一致")
                actual = actual_action.get("actual")
                if actual in (None, "") or PLACEHOLDER.match(str(actual).strip()):
                    errors.append(f"{case_id}/{action_id} actual 缺失或为占位说明")
                action_receipt = load_receipt(
                    actual_action.get("execution_receipt"),
                    run_dir,
                    f"{case_id}/{action_id}.execution_receipt",
                    {
                        "kind": "playwright_action",
                        "producer": "playwright_mcp",
                        "case_id": case_id,
                        "action_id": action_id,
                        "endpoint_id": batch.get("endpoint_id"),
                        "tool_namespace": endpoint.get("tool_namespace"),
                        "instance_id": endpoint.get("instance_id"),
                        "operation": expected_action.get("type"),
                    },
                    errors,
                )
                if not action_receipt.get("url"):
                    errors.append(f"{case_id}/{action_id} Playwright 回执缺少 url")
                receipt_within_batch(action_receipt, batch, f"{case_id}/{action_id}", errors)
            for assertion_id, expected_assertion in assertions.items():
                if expected_assertion.get("core") is not True:
                    continue
                actual_assertion = assertion_results.get(assertion_id)
                if not actual_assertion or actual_assertion.get("status") != "PASS":
                    errors.append(f"{case_id} PASS 缺少成功核心断言 {assertion_id}")
                    continue
                if actual_assertion.get("expected") != expected_assertion.get("expected"):
                    errors.append(f"{case_id}/{assertion_id} expected 与计划不一致")
                if actual_assertion.get("source_step_id") != expected_assertion.get("source_step_id"):
                    errors.append(f"{case_id}/{assertion_id} 来源步骤不可追溯")
                actual = actual_assertion.get("actual")
                if actual in (None, "") or PLACEHOLDER.match(str(actual).strip()):
                    errors.append(f"{case_id}/{assertion_id} actual 缺失或为占位说明")
                elif WEAK_ASSERTION.search(str(actual)):
                    errors.append(f"{case_id}/{assertion_id} actual 仅描述入口或存在性，不能作为行为 PASS")
                validate_evidence(actual_assertion.get("evidence"), run_dir, f"{case_id}/{assertion_id}.evidence", errors)
                receipt = load_receipt(
                    actual_assertion.get("execution_receipt"),
                    run_dir,
                    f"{case_id}/{assertion_id}.execution_receipt",
                    {
                        "kind": "assertion",
                        "case_id": case_id,
                        "assertion_id": assertion_id,
                    },
                    errors,
                )
                if receipt.get("producer") == "playwright_mcp":
                    if not receipt.get("url"):
                        errors.append(f"{case_id}/{assertion_id} Playwright 回执缺少 url")
                    for field, value in (
                        ("endpoint_id", batch.get("endpoint_id")),
                        ("tool_namespace", endpoint.get("tool_namespace")),
                        ("instance_id", endpoint.get("instance_id")),
                    ):
                        if receipt.get(field) != value:
                            errors.append(f"{case_id}/{assertion_id} 回执 {field} 不匹配")
                    receipt_within_batch(receipt, batch, f"{case_id}/{assertion_id}", errors)
                elif receipt.get("producer") != "python":
                    errors.append(f"{case_id}/{assertion_id} 回执 producer 非法")
            for step_id, planned_step in planned_steps.items():
                python_step = planned_step.get("python")
                if not python_step:
                    continue
                script_id = python_step.get("script_ref")
                script = next((item for item in plan.get("scripts", []) if item.get("id") == script_id), {})
                receipt = load_receipt(
                    step_results.get(step_id, {}).get("python_receipt"),
                    run_dir,
                    f"{case_id}/{step_id}.python_receipt",
                    {
                        "kind": "python_step",
                        "producer": "python",
                        "case_id": case_id,
                        "step_id": step_id,
                        "script_id": script_id,
                        "script_sha256": script.get("sha256"),
                        "exit_code": 0,
                    },
                    errors,
                )
                if not isinstance(receipt.get("stdout_json"), dict):
                    errors.append(f"{case_id}/{step_id} Python 回执缺少 stdout_json")
                if script.get("operation") == "mutating":
                    cleanup = receipt.get("cleanup")
                    if not isinstance(cleanup, dict) or cleanup.get("status") != "PASS":
                        errors.append(f"{case_id}/{step_id} mutating cleanup 未完成")
        elif status == "CONFIRMED_FAILED":
            failed_core = [
                actual
                for assertion_id, actual in assertion_results.items()
                if assertions.get(assertion_id, {}).get("core") is True and actual.get("status") == "FAIL"
            ]
            linked_anomaly = any(
                anomaly.get("status") == "CONFIRMED_DEFECT" and anomaly.get("defect_id") == result.get("issue_id")
                for anomaly in anomaly_by_id.values()
                if anomaly.get("case_id") == case_id
            )
            if (not failed_core and not linked_anomaly) or result.get("issue_id") not in defect_by_id:
                errors.append(f"{case_id} CONFIRMED_FAILED 缺少失败证据或有效 issue_id")
            if result.get("defect_severity") not in DEFECT_SEVERITIES:
                errors.append(f"{case_id} CONFIRMED_FAILED 缺少合法 defect_severity")
            elif defect_by_id.get(result.get("issue_id"), {}).get("severity") != result.get("defect_severity"):
                errors.append(f"{case_id} CONFIRMED_FAILED 严重度与缺陷事实不一致")
            if not result.get("impact_scope") or not isinstance(result.get("workaround_available"), bool):
                errors.append(f"{case_id} CONFIRMED_FAILED 缺少影响范围或替代路径结论")
            if not isinstance(result.get("risk_factors"), list):
                errors.append(f"{case_id} CONFIRMED_FAILED risk_factors 必须为数组")
            for failed in failed_core:
                expected_assertion = assertions.get(failed.get("assertion_id"), {})
                if failed.get("expected") != expected_assertion.get("expected"):
                    errors.append(f"{case_id}/{failed.get('assertion_id')} expected 与计划不一致")
                if failed.get("source_step_id") != expected_assertion.get("source_step_id"):
                    errors.append(f"{case_id}/{failed.get('assertion_id')} 来源步骤不可追溯")
                actual = failed.get("actual")
                if actual in (None, "") or PLACEHOLDER.match(str(actual).strip()):
                    errors.append(f"{case_id}/{failed.get('assertion_id')} actual 缺失或为占位说明")
                validate_evidence(
                    failed.get("evidence"),
                    run_dir,
                    f"{case_id}/{failed.get('assertion_id')}.evidence",
                    errors,
                )
                failed_receipt = load_receipt(
                    failed.get("execution_receipt"),
                    run_dir,
                    f"{case_id}/{failed.get('assertion_id')}.execution_receipt",
                    {
                        "kind": "assertion",
                        "case_id": case_id,
                        "assertion_id": failed.get("assertion_id"),
                    },
                    errors,
                )
                if failed_receipt.get("producer") not in {"playwright_mcp", "python"}:
                    errors.append(f"{case_id}/{failed.get('assertion_id')} 回执 producer 非法")
                if failed_receipt.get("producer") == "playwright_mcp" and not failed_receipt.get("url"):
                    errors.append(f"{case_id}/{failed.get('assertion_id')} Playwright 回执缺少 url")
        if status != "PASS" and not result.get("disposition_reason"):
            errors.append(f"{case_id} 非 PASS 缺少 disposition_reason")

        if status == "NOT_RUN" and result.get("disposition_reason") not in NOT_RUN_REASONS:
            errors.append(f"{case_id} NOT_RUN 原因不允许")
        if status == "NOT_RUN":
            reason = result.get("disposition_reason")
            if reason == "MANUAL_ONLY" and not result.get("capability_gap"):
                errors.append(f"{case_id} MANUAL_ONLY 缺少 capability_gap")
            if reason == "OUT_OF_SCOPE" and (
                case_id not in scope_exclusions or not result.get("scope_ref")
            ):
                errors.append(f"{case_id} OUT_OF_SCOPE 未在授权范围排除清单中")
            if reason == "CROSS_TIME_WINDOW" and not result.get("time_window"):
                errors.append(f"{case_id} CROSS_TIME_WINDOW 缺少 time_window")
        if status == "NEEDS_DECISION":
            blocker = result.get("decision_blocker")
            if not blocker:
                errors.append(f"{case_id} NEEDS_DECISION 缺少 decision_blocker")
            planned_blocker = execution.get("decision_blocker")
            if execution.get("contract_status") == "NEEDS_DECISION" and blocker != planned_blocker:
                errors.append(f"{case_id} NEEDS_DECISION 与计划阻塞原因不一致")
        if status == "BLOCKED_BY_BUG" and (
            not result.get("blocked_by_bug_id")
            or result.get("blocked_by_bug_id") not in defect_by_id
            or not result.get("evidence_reused_from_case_id")
        ):
            errors.append(f"{case_id} BLOCKED_BY_BUG 缺少有效 Bug 或证据来源")
        if status == "BLOCKED":
            validate_evidence(result.get("blocker_evidence"), run_dir, f"{case_id}.blocker_evidence", errors)

    exploration_state = state.get("exploration", {})
    exploration_results = exploration_state.get("results", []) if isinstance(exploration_state, dict) else []
    exploration_by_id: dict[str, dict] = {}
    for index, item in enumerate(exploration_results if isinstance(exploration_results, list) else []):
        where = f"exploration.results[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{where} 必须为对象")
            continue
        charter_id = item.get("charter_id")
        if charter_id not in charter_by_id or charter_id in exploration_by_id:
            errors.append(f"{where} charter_id 无效或重复")
            continue
        exploration_by_id[charter_id] = item
        if item.get("status") not in EXPLORATION_STATUSES:
            errors.append(f"{where} status 非法")
        started_at, finished_at = parse_time(item.get("started_at")), parse_time(item.get("finished_at"))
        if not started_at or not finished_at or finished_at < started_at:
            errors.append(f"{where} 缺少有效执行时间窗")
        planned_focuses = set(charter_by_id[charter_id].get("focuses", []))
        completed_focuses = item.get("completed_focuses", [])
        if not isinstance(completed_focuses, list) or not set(completed_focuses) <= planned_focuses:
            errors.append(f"{where} completed_focuses 无效")
            completed_focuses = []
        if item.get("status") == "NO_NEW_DEFECT" and set(completed_focuses) != planned_focuses:
            errors.append(f"{where} NO_NEW_DEFECT 必须完成全部 focuses")
        endpoint = ready_by_id.get(item.get("endpoint_id"), {})
        if not endpoint:
            errors.append(f"{where} endpoint_id 未验活")
        action_receipts = item.get("action_receipts", [])
        if item.get("status") in {"NO_NEW_DEFECT", "DEFECT_CONFIRMED"} and (
            not isinstance(action_receipts, list) or not action_receipts
        ):
            errors.append(f"{where} 缺少真实探索动作回执")
        for receipt_ref in action_receipts if isinstance(action_receipts, list) else []:
            receipt = load_receipt(
                receipt_ref,
                run_dir,
                f"{where}.action_receipts",
                {
                    "kind": "playwright_action",
                    "producer": "playwright_mcp",
                    "case_id": charter_id,
                    "endpoint_id": item.get("endpoint_id"),
                    "tool_namespace": endpoint.get("tool_namespace"),
                    "instance_id": endpoint.get("instance_id"),
                },
                errors,
            )
            if not receipt.get("url"):
                errors.append(f"{where} 探索动作回执缺少 url")
            receipt_within_batch(
                receipt,
                {"started_at": item.get("started_at"), "finished_at": item.get("finished_at")},
                f"{where}.action_receipts",
                errors,
            )
        observed_ids = item.get("observed_anomaly_ids", [])
        observed_anomalies = {
            anomaly_id
            for anomaly_id, anomaly in anomaly_by_id.items()
            if anomaly.get("source_exploration_id") == charter_id
        }
        if not isinstance(observed_ids, list) or set(observed_ids) != observed_anomalies:
            errors.append(f"{where} observed_anomaly_ids 与异常事实不一致")
            observed_ids = []
        if item.get("status") == "NO_NEW_DEFECT" and any(
            anomaly_by_id.get(anomaly_id, {}).get("status") not in {"EXPECTED", "DISMISSED"}
            for anomaly_id in observed_ids
        ):
            errors.append(f"{where} NO_NEW_DEFECT 存在未解释异常")
        defect_ids = item.get("defect_ids", [])
        if not isinstance(defect_ids, list) or not set(defect_ids) <= set(defect_by_id):
            errors.append(f"{where} defect_ids 非法")
            defect_ids = []
        if item.get("status") == "NO_NEW_DEFECT" and defect_ids:
            errors.append(f"{where} NO_NEW_DEFECT 不得关联正式缺陷")
        if item.get("status") == "DEFECT_CONFIRMED" and not defect_ids:
            errors.append(f"{where} DEFECT_CONFIRMED 缺少正式缺陷")
        if any(defect_by_id.get(defect_id, {}).get("source_exploration_id") != charter_id for defect_id in defect_ids):
            errors.append(f"{where} 缺陷与探索任务关联不一致")
        if item.get("status") in {"BLOCKED", "AUTOMATION_ERROR", "NOT_RUN"}:
            validate_evidence(item.get("evidence"), run_dir, f"{where}.evidence", errors)
    if final:
        if not isinstance(exploration_state, dict) or exploration_state.get("status") != "COMPLETED":
            errors.append("模块探索尚未完成")
        missing_charters = set(charter_by_id) - set(exploration_by_id)
        if missing_charters:
            errors.append(f"模块探索缺少最终结果: {sorted(missing_charters)}")

    referenced_defects = {
        result.get("issue_id")
        for result in result_by_id.values()
        if result.get("status") == "CONFIRMED_FAILED"
    }
    unlinked_defects = {
        defect_id
        for defect_id, defect in defect_by_id.items()
        if defect_id not in referenced_defects and not defect.get("source_exploration_id")
    }
    if final and unlinked_defects:
        errors.append(f"正式缺陷未关联 CONFIRMED_FAILED 用例或模块探索: {sorted(unlinked_defects)}")

    if final:
        missing_results = set(case_by_id) - set(result_by_id)
        if missing_results:
            errors.append(f"用例缺少最终结果: {sorted(missing_results)}")
        for case_id, result in result_by_id.items():
            if (
                case_by_id[case_id].get("execution", {}).get("contract_status") == "COMPILED"
                and shard_results.get(case_id) != result
            ):
                errors.append(f"{case_id} 最终结果与 shard 不一致")
            if result.get("status") == "BLOCKED_BY_BUG":
                source_result = result_by_id.get(result.get("evidence_reused_from_case_id"))
                if (
                    not source_result
                    or source_result.get("status") != "CONFIRMED_FAILED"
                    or source_result.get("issue_id") != result.get("blocked_by_bug_id")
                ):
                    errors.append(f"{case_id} BLOCKED_BY_BUG 未引用有效首个缺陷")

    recovery = state.get("recovery", {})
    entries = recovery.get("entries", []) if isinstance(recovery, dict) else []
    recovery_by_case: dict[str, dict] = {}
    for index, entry in enumerate(entries if isinstance(entries, list) else []):
        where = f"recovery.entries[{index}]"
        case_id = entry.get("case_id") if isinstance(entry, dict) else None
        if case_id not in case_by_id or case_id in recovery_by_case:
            errors.append(f"{where} case_id 无效或重复")
            continue
        recovery_by_case[case_id] = entry
        for field in (
            "error_class",
            "remedy_actions",
            "session_rebuilt",
            "original_attempt",
            "retry_attempt",
            "result_status",
            "completed_at",
        ):
            if field not in entry:
                errors.append(f"{where} 缺少 {field}")
        validate_evidence(entry.get("original_evidence"), run_dir, f"{where}.original_evidence", errors)
        if not isinstance(entry.get("remedy_actions"), list) or not entry.get("remedy_actions"):
            errors.append(f"{where} 缺少补救动作")
        skipped = entry.get("status") == "SKIPPED"
        if skipped and entry.get("skip_reason") != "UNSAFE_TO_RETRY":
            errors.append(f"{where} 跳过 Recovery 缺少 UNSAFE_TO_RETRY 原因")
        if not skipped and (entry.get("retry_attempt") != entry.get("original_attempt", 0) + 1 or entry.get("retry_attempt", 99) > 2):
            errors.append(f"{where} 只允许一次 Recovery")
        result = result_by_id.get(case_id, {})
        if entry.get("result_status") != result.get("status"):
            errors.append(f"{where} Recovery 结果与最终结果不一致")
    for case_id, result in result_by_id.items():
        needs_recovery = result.get("status") == "AUTOMATION_ERROR" or result.get("stability") == "FLAKY"
        if final and needs_recovery and case_id not in recovery_by_case:
            errors.append(f"{case_id} 缺少 Recovery 轨迹")
        if result.get("stability") == "FLAKY" and (
            result.get("status") != "PASS" or result.get("attempts") != 2
        ):
            errors.append(f"{case_id} FLAKY 必须是两次尝试后 PASS")
        skipped = recovery_by_case.get(case_id, {}).get("status") == "SKIPPED"
        if result.get("status") == "AUTOMATION_ERROR" and not skipped and result.get("attempts") != 2:
            errors.append(f"{case_id} AUTOMATION_ERROR 必须完成一次 Recovery 后闭合")
    for case_id in unplanned_recovery_by_case:
        if case_id not in recovery_by_case:
            errors.append(f"{case_id} 存在未计划恢复动作但未记录 Recovery")
    expected_silent_count = sum(len(actions) for actions in unplanned_recovery_by_case.values())
    if observability.get("silent_recovery_count") != expected_silent_count:
        errors.append("observability.silent_recovery_count 与结果不一致")

    insight_review = state.get("insight_review", {})
    if final and (not isinstance(insight_review, dict) or insight_review.get("status") != "COMPLETED"):
        errors.append("实现盲区洞察尚未完成")
    insight_ids: set[str] = set()
    for index, insight in enumerate(state.get("insights", [])):
        where = f"insights[{index}]"
        if not isinstance(insight, dict):
            errors.append(f"{where} 必须为对象")
            continue
        insight_id = insight.get("id")
        if not insight_id or insight_id in insight_ids:
            errors.append(f"{where} id 缺失或重复")
        insight_ids.add(insight_id)
        if insight.get("type") not in INSIGHT_TYPES or insight.get("risk") not in RISK_LEVELS:
            errors.append(f"{where} 类型或风险非法")
        for field in ("title", "description", "recommendation"):
            if not insight.get(field):
                errors.append(f"{where} 缺少 {field}")
        if insight.get("type") == "OBSERVED_RISK":
            validate_evidence(insight.get("runtime_evidence"), run_dir, f"{where}.runtime_evidence", errors)
        if insight.get("type") == "IMPLEMENTATION_RISK" and not insight.get("implementation_refs"):
            errors.append(f"{where} 实现风险缺少代码或 diff 引用")
        if insight.get("type") == "IMPLEMENTATION_RISK" and insight.get("verified") is not False and not insight.get("runtime_evidence"):
            errors.append(f"{where} 未验证实现风险必须标 verified=false")
        if insight.get("type") == "OPEN_QUESTION" and not insight.get("source_refs"):
            errors.append(f"{where} 口径问题缺少冲突来源")

    if final:
        expected_outcome = execution_outcome(plan, result_by_id, exploration_results)
        expected_risk = risk_advice(
            plan, result_by_id, state.get("insights", []), state.get("defects", []), exploration_results
        )
        if state.get("execution_outcome") != expected_outcome:
            errors.append(f"execution_outcome 应为 {expected_outcome}")
        if state.get("risk_advice") != expected_risk:
            errors.append(f"risk_advice 应为 {expected_risk}")
        if state.get("run", {}).get("finished_at") is None:
            errors.append("Run 缺少 finished_at")

    scan_secrets(state, "run-state", errors)
    return errors


def validate(plan_path: Path, run_state_path: Path | None = None, final: bool = False) -> list[str]:
    plan_errors, plan = validate_plan(plan_path)
    if run_state_path is None:
        return plan_errors
    return plan_errors + validate_run(plan_path, plan, run_state_path, final)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--run-state")
    parser.add_argument("--final", action="store_true")
    args = parser.parse_args()
    errors = validate(
        Path(args.plan).resolve(),
        Path(args.run_state).resolve() if args.run_state else None,
        final=args.final,
    )
    if errors:
        print(json.dumps({"status": "FAIL", "errors": errors}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps({"status": "PASS", "summary": "契约校验通过"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
