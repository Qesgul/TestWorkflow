#!/usr/bin/env python3
"""Single-manifest runtime, validation, and reporting for test-release-workflow."""

from __future__ import annotations

import argparse
import json
import re
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


TERMINAL = {"PASS", "FAIL", "BLOCKED", "OUT_OF_SCOPE"}
BLOCKER_TYPES = {"EXTERNAL", "ENVIRONMENT", "PRODUCT_DEFECT"}
RUNTIME_EVIDENCE = re.compile(r"^(playwright|browser|dom|network|api|script|db|console|screenshot)[-_:]", re.I)
PLACEHOLDER = re.compile(r"需.*验证|待验证|未执行|not[ _-]?run|todo|\bn/?a\b", re.I)
DEFECT_FIELDS = {
    "title", "module", "scene", "preconditions", "steps", "actual", "expected",
    "repro_rate", "impact", "workaround", "account_state", "channel_id", "evidence", "observed_at",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, value: dict) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def payload(args: argparse.Namespace) -> dict:
    if getattr(args, "payload_file", None):
        return load(Path(args.payload_file))
    if getattr(args, "payload", None):
        return json.loads(args.payload)
    raise ValueError("provide --payload or --payload-file")


def case_id(case: dict) -> str:
    return str(case.get("case_id") or case.get("id") or "").strip()


def ensure_compiled(case: dict) -> None:
    cid = case_id(case)
    if not case.get("compiled_steps"):
        raw = case.get("original_steps") or case.get("steps") or []
        if isinstance(raw, str):
            raw = [raw]
        case["compiled_steps"] = [
            {"step_id": f"{cid}-STEP-{index:03d}", "action": str(value)}
            for index, value in enumerate(raw, 1) if str(value).strip()
        ]
    if not case.get("compiled_assertions"):
        raw = case.get("original_assertions") or case.get("assertions") or case.get("expected") or []
        if isinstance(raw, str):
            raw = [raw]
        case["compiled_assertions"] = [
            {
                "assertion_id": f"{cid}-ASSERT-{index:03d}",
                "expected": str(value),
                "core": True,
                "role": "POSITIVE",
            }
            for index, value in enumerate(raw, 1) if str(value).strip()
        ]


def indexes(data: dict) -> tuple[dict[str, dict], dict[str, dict]]:
    cases = {case_id(item): item for item in data.get("cases", []) if case_id(item)}
    tasks = {str(item.get("task_id", "")): item for item in data.get("tasks", []) if item.get("task_id")}
    return cases, tasks


def task_requirements(task: dict) -> list[str]:
    explicit = [str(item).strip() for item in task.get("requirements", []) if str(item).strip()]
    if explicit:
        return sorted(set(explicit))
    required: list[str] = []
    for key in ("endpoint", "auth", "group", "data", "isolation"):
        value = str(task.get("state", {}).get(key, "")).strip()
        if value and value not in {"ANY", "MIXED"}:
            required.append(f"{key}:{value}")
    for item in task.get("resources", []):
        if not isinstance(item, dict):
            continue
        resource_type = str(item.get("type", "OTHER")).strip().upper()
        feature = str(item.get("feature", "")).strip()
        required.append(f"resource:{resource_type}:{feature}" if feature else f"resource:{resource_type}")
        ref = str(item.get("resource_ref") or item.get("ref") or "").strip()
        if ref:
            required.append(f"resource_ref:{ref}")
    return sorted(set(required))


def preflight_errors(task: dict, data: dict | None = None) -> list[str]:
    preflight_value = task.get("runtime", {}).get("preflight", {})
    status = str(preflight_value.get("status", "")).upper()
    if status == "OUT_OF_SCOPE":
        return [] if preflight_value.get("actual") and values(preflight_value.get("evidence")) else ["OUT_OF_SCOPE preflight requires actual and evidence"]
    if status == "BLOCKED":
        errors = []
        if str(preflight_value.get("actor_role", "")).upper() != "CONTROLLER":
            errors.append("BLOCKED preflight can only be recorded by CONTROLLER")
        if str(preflight_value.get("blocker_type", "")).upper() not in BLOCKER_TYPES:
            errors.append("BLOCKED preflight requires blocker_type EXTERNAL, ENVIRONMENT or PRODUCT_DEFECT")
        if not preflight_value.get("actual") or not values(preflight_value.get("evidence")) or not values(preflight_value.get("recovery_attempts")):
            errors.append("BLOCKED preflight requires actual, recovery_attempts and evidence")
        return errors
    if status != "READY":
        return [f"preflight is not READY: {status or '<empty>'}"]
    verified = values(preflight_value.get("verified_requirements"))
    verified_ids = {
        str(item.get("requirement", "")).strip()
        for item in verified if isinstance(item, dict)
        and str(item.get("requirement", "")).strip()
        and not blank_or_placeholder(item.get("actual"))
        and values(item.get("evidence"))
    }
    missing = sorted(set(task_requirements(task)) - verified_ids)
    errors = ["preflight missing verified requirements: " + ", ".join(missing)] if missing else []
    if data is not None:
        entries = {
            str(item.get("ref")): item
            for item in data.get("run", {}).get("resource_index", {}).get("entries", [])
            if isinstance(item, dict) and item.get("ref")
        }
        unavailable = sorted({
            ref for item in task.get("resources", [])
            for ref in [str(item.get("resource_ref") or item.get("ref") or "").strip()]
            if ref and str(entries.get(ref, {}).get("status", "")).upper() != "VERIFIED"
        })
        if unavailable:
            errors.append("task resources not VERIFIED in demand index: " + ", ".join(unavailable))
    return errors


def structure_errors(data: dict) -> list[str]:
    errors: list[str] = []
    raw_cases = data.get("cases", [])
    raw_tasks = data.get("tasks", [])
    ids = [case_id(item) for item in raw_cases]
    if not raw_cases:
        errors.append("manifest has no cases")
    if not raw_tasks:
        errors.append("manifest has no tasks")
    if any(not value for value in ids):
        errors.append("case missing case_id")
    duplicate_cases = sorted(key for key, count in Counter(ids).items() if key and count > 1)
    if duplicate_cases:
        errors.append("duplicate case ids: " + ", ".join(duplicate_cases))
    task_ids = [str(item.get("task_id", "")) for item in raw_tasks]
    duplicate_tasks = sorted(key for key, count in Counter(task_ids).items() if key and count > 1)
    if duplicate_tasks:
        errors.append("duplicate task ids: " + ", ".join(duplicate_tasks))
    mapped = [str(cid) for task in raw_tasks for cid in task.get("case_ids", [])]
    duplicates = sorted(key for key, count in Counter(mapped).items() if count > 1)
    missing = sorted(set(ids) - set(mapped))
    unknown = sorted(set(mapped) - set(ids))
    if duplicates:
        errors.append("cases mapped more than once: " + ", ".join(duplicates))
    if missing:
        errors.append("unmapped cases: " + ", ".join(missing))
    if unknown:
        errors.append("tasks reference unknown cases: " + ", ".join(unknown))
    resource_index = data.get("run", {}).get("resource_index", {})
    index_entries = {
        str(item.get("ref", "")).strip()
        for item in resource_index.get("entries", [])
        if isinstance(item, dict) and str(item.get("ref", "")).strip()
    }
    missing_resource_refs = sorted({
        str(item.get("resource_ref") or item.get("ref")).strip()
        for task in raw_tasks
        for item in task.get("resources", [])
        if isinstance(item, dict)
        and str(item.get("resource_ref") or item.get("ref") or "").strip()
        and str(item.get("resource_ref") or item.get("ref")).strip() not in index_entries
    })
    if resource_index.get("configured") and missing_resource_refs:
        errors.append("resource refs missing from demand index: " + ", ".join(missing_resource_refs))
    for item in raw_cases:
        cid = case_id(item) or "<missing>"
        if not item.get("compiled_steps"):
            errors.append(f"{cid} has no compiled steps")
        if not item.get("compiled_assertions"):
            errors.append(f"{cid} has no compiled assertions")
    return errors


def init_manifest(path: Path) -> dict:
    data = load(path)
    for item in data.get("cases", []):
        ensure_compiled(item)
    errors = structure_errors(data)
    if errors:
        raise ValueError("; ".join(errors))
    data["workflow_schema"] = "3.0"
    data.setdefault("run", {})
    data["run"].setdefault("status", "PLANNED")
    data["run"].setdefault("approved", False)
    data["run"].setdefault("created_at", now())
    data["run"].setdefault("target_url", "")
    data["run"].setdefault("environment", "")
    data["run"].setdefault("channels", [])
    data["run"].setdefault("resources", [])
    data["run"].setdefault("resource_index", {"scope": "DEMAND", "run_id": "", "path": "", "entries": []})
    data["run"].setdefault("interventions", [])
    data.setdefault("results", {})
    data.setdefault("defects", [])
    data.setdefault("explorations", [])
    for cid in (case_id(item) for item in data["cases"]):
        data["results"].setdefault(cid, {"status": "NOT_RUN"})
    for task in data["tasks"]:
        runtime = task.setdefault("runtime", {})
        runtime.setdefault("status", "PLANNED")
        runtime.setdefault("channel_id", "")
        runtime.setdefault("attempts", 0)
        runtime.setdefault("state_contract", {"prepare": [], "verify": [], "restore": [], "escalate": []})
        runtime.setdefault("preflight", {"status": "PENDING", "actual": "", "evidence": []})
    save(path, data)
    return {"status": "INITIALIZED", "cases": len(data["cases"]), "tasks": len(data["tasks"])}


def configure(path: Path, value: dict) -> dict:
    data = load(path)
    run = data.setdefault("run", {})
    for key in ("target_url", "environment", "channels", "resources", "resource_index"):
        if key in value:
            run[key] = value[key]
    if "resource_index" in value:
        if not isinstance(run["resource_index"], dict) or run["resource_index"].get("scope") != "DEMAND":
            raise ValueError("resource_index must be a demand-scoped object")
        run["resource_index"]["configured"] = True
    run["configured_at"] = now()
    save(path, data)
    return {"status": "CONFIGURED", "channels": len(run.get("channels", []))}


def find_task(data: dict, task_id: str) -> dict:
    _, tasks = indexes(data)
    if task_id not in tasks:
        raise ValueError(f"unknown task: {task_id}")
    return tasks[task_id]


def preflight(path: Path, task_id: str, value: dict) -> dict:
    data = load(path)
    task = find_task(data, task_id)
    status = str(value.get("status", "")).upper()
    if status not in {"READY", "FAILED", "BLOCKED", "OUT_OF_SCOPE"}:
        raise ValueError("preflight status must be READY, FAILED, BLOCKED or OUT_OF_SCOPE")
    if not str(value.get("actual", "")).strip() or not value.get("evidence"):
        raise ValueError("preflight requires actual and evidence")
    contract = value.get("state_contract", {})
    if status == "READY":
        missing = [key for key in ("prepare", "verify", "restore", "escalate") if not contract.get(key)]
        if missing:
            raise ValueError("READY preflight missing state contract: " + ", ".join(missing))
        entries = {
            str(item.get("ref")): item
            for item in data.get("run", {}).get("resource_index", {}).get("entries", [])
            if isinstance(item, dict) and item.get("ref")
        }
        unavailable = sorted({
            ref for item in task.get("resources", [])
            for ref in [str(item.get("resource_ref") or item.get("ref") or "").strip()]
            if ref and str(entries.get(ref, {}).get("status", "")).upper() != "VERIFIED"
        })
        if unavailable:
            raise ValueError("READY preflight requires VERIFIED demand resources: " + ", ".join(unavailable))
        verified = values(value.get("verified_requirements"))
        verified_ids = set()
        for item in verified:
            if not isinstance(item, dict) or not item.get("requirement") or blank_or_placeholder(item.get("actual")) or not values(item.get("evidence")):
                raise ValueError("verified_requirements require requirement, actual and evidence")
            verified_ids.add(str(item["requirement"]).strip())
        missing_requirements = sorted(set(task_requirements(task)) - verified_ids)
        if missing_requirements:
            raise ValueError("READY preflight missing verified requirements: " + ", ".join(missing_requirements))
        task["runtime"]["state_contract"] = contract
    task["runtime"]["preflight"] = {
        "status": status,
        "actual": value["actual"],
        "evidence": value["evidence"],
        "verified_requirements": value.get("verified_requirements", []),
        "validated_at": now(),
    }
    if status == "BLOCKED":
        task["runtime"]["preflight"].update({
            "actor_role": "CONTROLLER",
            "blocker_type": value.get("blocker_type", ""),
            "recovery_attempts": value.get("recovery_attempts", []),
        })
    if value.get("channel_id"):
        task["runtime"]["channel_id"] = value["channel_id"]
    task["runtime"]["status"] = status if status in {"READY", "BLOCKED", "OUT_OF_SCOPE"} else "NEEDS_RECOVERY"
    if status == "BLOCKED":
        for cid in task.get("case_ids", []):
            data.setdefault("results", {})[cid] = {
                "status": "BLOCKED", "actor_role": "CONTROLLER",
                "blocker_type": value.get("blocker_type", "EXTERNAL"),
                "reason": value["actual"],
                "recovery_attempts": value["recovery_attempts"],
                "evidence": value["evidence"], "observed_at": now(), "task_id": task_id,
            }
    if status == "OUT_OF_SCOPE":
        for cid in task.get("case_ids", []):
            data.setdefault("results", {})[cid] = {
                "status": "OUT_OF_SCOPE", "actor_role": "CONTROLLER", "reason": value["actual"],
                "evidence": value["evidence"], "observed_at": now(), "task_id": task_id,
            }
    save(path, data)
    return {"task_id": task_id, "status": task["runtime"]["status"]}


def approve(path: Path, approved_by: str) -> dict:
    data = load(path)
    pending = [
        task["task_id"] for task in data.get("tasks", [])
        if task.get("runtime", {}).get("preflight", {}).get("status") not in {"READY", "BLOCKED", "OUT_OF_SCOPE"}
        or preflight_errors(task, data)
    ]
    run = data.get("run", {})
    channels = [item for item in run.get("channels", []) if str(item.get("status", "")).upper() == "READY"]
    if pending:
        raise ValueError("tasks not READY: " + ", ".join(pending))
    if not run.get("target_url") or not run.get("environment"):
        raise ValueError("run target_url and environment are required")
    if any(task.get("runtime", {}).get("preflight", {}).get("status") == "READY" for task in data.get("tasks", [])) and not channels:
        raise ValueError("at least one READY browser channel is required")
    run.update({"approved": True, "approved_by": approved_by, "approved_at": now(), "status": "RUNNING"})
    save(path, data)
    return {"status": "APPROVED", "ready_channels": len(channels)}


def values(values: object) -> list:
    return values if isinstance(values, list) else []


def blank_or_placeholder(value: object) -> bool:
    text = str(value or "").strip()
    return not text or bool(PLACEHOLDER.search(text))


def defect_errors(defect: dict) -> list[str]:
    errors = [f"defect missing {key}" for key in sorted(DEFECT_FIELDS) if key not in defect or defect[key] in (None, "", [])]
    if not isinstance(defect.get("steps", []), list):
        errors.append("defect steps must be a list")
    if not isinstance(defect.get("evidence", []), list):
        errors.append("defect evidence must be a list")
    return errors


def result_errors(case: dict, result: dict) -> list[str]:
    status = str(result.get("status", "")).upper()
    errors: list[str] = []
    if status not in TERMINAL:
        return [f"invalid terminal status: {status or '<empty>'}"]
    actions = values(result.get("actions"))
    assertions = values(result.get("assertions"))
    evidence = values(result.get("evidence"))
    if status in {"PASS", "FAIL"} and (not actions or not assertions or not evidence):
        errors.append(f"{status} requires actions, assertions and evidence")
    for item in actions:
        if not isinstance(item, dict) or not item.get("step_id") or blank_or_placeholder(item.get("actual")):
            errors.append(f"{status} action has no step_id or actual value")
    if status == "PASS":
        required_steps = {str(item.get("step_id")) for item in case.get("compiled_steps", [])}
        actual_steps = {str(item.get("step_id")) for item in actions if isinstance(item, dict)}
        missing_steps = sorted(required_steps - actual_steps)
        if missing_steps:
            errors.append("PASS missing steps: " + ", ".join(missing_steps))
        required_assertions = {
            str(item.get("assertion_id")) for item in case.get("compiled_assertions", []) if item.get("core", True)
        }
        actual_assertions = {str(item.get("assertion_id")): item for item in assertions if isinstance(item, dict)}
        missing_assertions = sorted(required_assertions - set(actual_assertions))
        if missing_assertions:
            errors.append("PASS missing core assertions: " + ", ".join(missing_assertions))
        for aid in sorted(required_assertions & set(actual_assertions)):
            item = actual_assertions[aid]
            if (
                str(item.get("status", "")).upper() != "PASS"
                or blank_or_placeholder(item.get("expected"))
                or blank_or_placeholder(item.get("actual"))
                or not values(item.get("evidence"))
            ):
                errors.append(f"PASS assertion {aid} lacks expected, actual or traceable evidence")
    elif status == "FAIL":
        failed = [
            item for item in assertions
            if isinstance(item, dict)
            and str(item.get("status", "")).upper() == "FAIL"
            and not blank_or_placeholder(item.get("expected"))
            and not blank_or_placeholder(item.get("actual"))
            and values(item.get("evidence"))
        ]
        if not failed:
            errors.append("FAIL requires a failed assertion with expected, actual and evidence")
        errors.extend(defect_errors(result.get("defect", {})))
    elif status == "BLOCKED":
        if str(result.get("actor_role", "")).upper() != "CONTROLLER":
            errors.append("BLOCKED can only be recorded by CONTROLLER")
        if str(result.get("blocker_type", "")).upper() not in BLOCKER_TYPES:
            errors.append("BLOCKED requires blocker_type EXTERNAL, ENVIRONMENT or PRODUCT_DEFECT")
        attempts = values(result.get("recovery_attempts"))
        if not result.get("reason") or not attempts or not evidence:
            errors.append("BLOCKED requires reason, recovery_attempts and evidence")
        for item in attempts:
            if (
                not isinstance(item, dict)
                or blank_or_placeholder(item.get("action"))
                or blank_or_placeholder(item.get("actual"))
                or not values(item.get("evidence"))
            ):
                errors.append("BLOCKED recovery attempt requires action, actual and evidence")
        if str(case.get("route", "")).upper() in {"BROWSER", "HYBRID"} and not any(RUNTIME_EVIDENCE.search(str(item)) for item in evidence):
            errors.append("browser BLOCKED requires runtime browser, DOM, network or script evidence")
    else:
        if str(result.get("actor_role", "")).upper() != "CONTROLLER":
            errors.append("OUT_OF_SCOPE can only be recorded by CONTROLLER")
        if not result.get("reason") or not evidence:
            errors.append("OUT_OF_SCOPE requires reason and scope evidence")
    return errors


def next_defect_id(data: dict) -> str:
    return f"BUG-{len(data.get('defects', [])) + 1:03d}"


def store_defect(data: dict, defect: dict, source: str) -> str:
    item = dict(defect)
    item.setdefault("defect_id", next_defect_id(data))
    item.setdefault("source", source)
    if any(existing.get("defect_id") == item["defect_id"] for existing in data.get("defects", [])):
        raise ValueError(f"duplicate defect id: {item['defect_id']}")
    data.setdefault("defects", []).append(item)
    return item["defect_id"]


def refresh_task_status(data: dict, task: dict) -> None:
    statuses = [data["results"].get(cid, {}).get("status", "NOT_RUN") for cid in task.get("case_ids", [])]
    task["runtime"]["status"] = "COMPLETED" if statuses and all(value in TERMINAL for value in statuses) else "RUNNING"


def record_result(path: Path, task_id: str, cid: str, value: dict, replace: bool) -> dict:
    data = load(path)
    if not data.get("run", {}).get("approved"):
        raise ValueError("run is not approved")
    cases, _ = indexes(data)
    task = find_task(data, task_id)
    if cid not in cases or cid not in task.get("case_ids", []):
        raise ValueError(f"case {cid} does not belong to {task_id}")
    if task.get("runtime", {}).get("preflight", {}).get("status") != "READY":
        raise ValueError(f"task {task_id} preflight is not READY")
    current = data.get("results", {}).get(cid, {"status": "NOT_RUN"})
    if current.get("status") in TERMINAL and not replace:
        raise ValueError(f"case {cid} already has terminal result; use --replace after re-execution")
    value = dict(value)
    value["status"] = str(value.get("status", "")).upper()
    errors = result_errors(cases[cid], value)
    if errors:
        raise ValueError("; ".join(errors))
    value.setdefault("observed_at", now())
    value["task_id"] = task_id
    if value["status"] == "FAIL":
        value["defect_id"] = store_defect(data, value.pop("defect"), f"CASE:{cid}")
    data["results"][cid] = value
    task["runtime"]["attempts"] = int(task["runtime"].get("attempts", 0)) + 1
    refresh_task_status(data, task)
    save(path, data)
    return {"case_id": cid, "status": value["status"], "task_status": task["runtime"]["status"]}


def record_exploration(path: Path, task_id: str, value: dict) -> dict:
    data = load(path)
    find_task(data, task_id)
    assessment = str(value.get("assessment", "")).upper()
    required = ("scenario", "action", "observation", "evidence")
    missing = [key for key in required if value.get(key) in (None, "", [])]
    if assessment not in {"DEFECT", "RISK", "NO_ISSUE"}:
        missing.append("assessment")
    if missing:
        raise ValueError("exploration missing/invalid: " + ", ".join(missing))
    item = dict(value)
    item.update({"assessment": assessment, "task_id": task_id, "observed_at": item.get("observed_at", now())})
    if assessment == "DEFECT":
        errors = defect_errors(item.get("defect", {}))
        if errors:
            raise ValueError("; ".join(errors))
        item["defect_id"] = store_defect(data, item.pop("defect"), f"EXPLORATION:{task_id}")
    data.setdefault("explorations", []).append(item)
    save(path, data)
    return {"task_id": task_id, "assessment": assessment}


def intervene(path: Path, task_id: str, value: dict) -> dict:
    data = load(path)
    task = find_task(data, task_id)
    required = ("problem", "actions", "outcome", "evidence")
    missing = [key for key in required if value.get(key) in (None, "", [])]
    if missing:
        raise ValueError("intervention missing: " + ", ".join(missing))
    item = dict(value)
    item.update({"task_id": task_id, "recorded_at": now()})
    data.setdefault("run", {}).setdefault("interventions", []).append(item)
    if "requirements" in value:
        task["requirements"] = sorted({str(item).strip() for item in values(value["requirements"]) if str(item).strip()})
    if value.get("state_contract"):
        contract = value["state_contract"]
        missing_contract = [key for key in ("prepare", "verify", "restore", "escalate") if not contract.get(key)]
        if missing_contract:
            raise ValueError("updated state contract missing: " + ", ".join(missing_contract))
        task["runtime"]["state_contract"] = contract
        task["runtime"]["preflight"] = {
            "status": "READY" if str(value.get("outcome", "")).upper() == "RESOLVED" else "FAILED",
            "actual": value["outcome"],
            "evidence": value["evidence"],
            "validated_at": now(),
        }
    save(path, data)
    return {"task_id": task_id, "outcome": value["outcome"]}


def reopen(path: Path, value: dict) -> dict:
    data = load(path)
    case_ids = [str(item) for item in values(value.get("case_ids"))]
    reason = str(value.get("reason", "")).strip()
    if not case_ids or not reason:
        raise ValueError("reopen requires case_ids and reason")
    cases, tasks = indexes(data)
    unknown = sorted(set(case_ids) - set(cases))
    if unknown:
        raise ValueError("reopen references unknown cases: " + ", ".join(unknown))
    task_for_case = {cid: task for task in tasks.values() for cid in task.get("case_ids", [])}
    reopened = []
    for cid in case_ids:
        current = data.get("results", {}).get(cid, {"status": "NOT_RUN"})
        if current.get("status") not in {"BLOCKED", "OUT_OF_SCOPE"}:
            continue
        data["results"][cid] = {"status": "NOT_RUN", "reopened_at": now(), "reopen_reason": reason}
        task_for_case[cid]["runtime"]["status"] = "NEEDS_RECOVERY"
        reopened.append(cid)
    save(path, data)
    return {"status": "REOPENED", "count": len(reopened), "case_ids": reopened}


def stop(path: Path, reason: str) -> dict:
    data = load(path)
    data.setdefault("run", {}).update({"status": "USER_STOPPED", "stop_reason": reason, "stopped_at": now()})
    save(path, data)
    return {"status": "USER_STOPPED", "reason": reason}


def check_data(data: dict, final: bool) -> dict:
    errors = structure_errors(data)
    cases, _ = indexes(data)
    results = data.get("results", {})
    pending = sorted(cid for cid in cases if results.get(cid, {}).get("status", "NOT_RUN") == "NOT_RUN")
    invalid: dict[str, list[str]] = {}
    for cid, case in cases.items():
        result = results.get(cid, {"status": "NOT_RUN"})
        if result.get("status") in TERMINAL:
            problems = result_errors(case, result)
            if result.get("status") == "FAIL":
                defect_id = result.get("defect_id")
                defect = next((item for item in data.get("defects", []) if item.get("defect_id") == defect_id), None)
                problems = [item for item in problems if not item.startswith("defect missing")]
                if not defect:
                    problems.append("FAIL has no linked defect")
                elif defect_errors(defect):
                    problems.extend(defect_errors(defect))
            if problems:
                invalid[cid] = problems
    unknown_results = sorted(set(results) - set(cases))
    if unknown_results:
        errors.append("results reference unknown cases: " + ", ".join(unknown_results))
    if final and pending and data.get("run", {}).get("status") != "USER_STOPPED":
        errors.append("NOT_RUN remains without user stop: " + ", ".join(pending))
    if final and invalid:
        errors.append("invalid terminal results remain")
    if final and data.get("run", {}).get("status") != "USER_STOPPED":
        if not data.get("run", {}).get("approved"):
            errors.append("run was not approved")
        not_ready = [task.get("task_id", "") for task in data.get("tasks", []) if preflight_errors(task, data)]
        if not_ready:
            errors.append("tasks without valid preflight: " + ", ".join(not_ready))
        explored = {item.get("task_id") for item in data.get("explorations", [])}
        unexplored = [
            task.get("task_id", "") for task in data.get("tasks", [])
            if task.get("runtime", {}).get("preflight", {}).get("status") == "READY"
            and task.get("task_id") not in explored
        ]
        if unexplored:
            errors.append("tasks without exploration record: " + ", ".join(unexplored))
    counts = Counter(results.get(cid, {}).get("status", "NOT_RUN") for cid in cases)
    out_of_scope = counts.get("OUT_OF_SCOPE", 0)
    applicable = len(cases) - out_of_scope
    executed = counts.get("PASS", 0) + counts.get("FAIL", 0)
    terminal = executed + counts.get("BLOCKED", 0)
    return {
        "ok": not errors and not invalid,
        "counts": dict(sorted(counts.items())),
        "applicable": applicable,
        "executed": executed,
        "execution_rate": round(executed / applicable, 4) if applicable else 1.0,
        "terminal_coverage": round(terminal / applicable, 4) if applicable else 1.0,
        "verdict_rate": round(executed / applicable, 4) if applicable else 1.0,
        "pending": pending,
        "invalid": invalid,
        "retry": sorted(set(pending) | set(invalid)),
        "errors": errors,
    }


def check(path: Path, final: bool) -> dict:
    return check_data(load(path), final)


def text(value: object) -> str:
    if isinstance(value, list):
        return "\n".join(str(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return str(value or "")


def release_advice(data: dict, summary: dict) -> str:
    severe = [item for item in data.get("defects", []) if str(item.get("severity", "")).upper() in {"BLOCKER", "CRITICAL", "P0"}]
    if severe:
        return "存在高风险确认缺陷，建议修复并回归后再评估发布。"
    if summary["counts"].get("BLOCKED", 0):
        return "存在未覆盖阻塞范围，建议结合阻塞影响和已确认缺陷评估发布风险。"
    if summary["counts"].get("FAIL", 0):
        return "已发现确认缺陷，建议按影响与替代路径评估发布风险。"
    return "本轮未发现确认缺陷或阻塞；该结论仅代表已执行范围，不等于零风险。"


def build_markdown(data: dict, summary: dict) -> str:
    run = data.get("run", {})
    lines = [
        "# 测试报告", "", f"- 环境：{run.get('environment', '')}", f"- 地址：{run.get('target_url', '')}",
        f"- 状态：{run.get('status', '')}", f"- 用例：{len(data.get('cases', []))}",
        f"- 适用用例：{summary.get('applicable', 0)}", f"- 已执行：{summary.get('executed', 0)}",
        f"- 可判定率：{summary.get('verdict_rate', 0):.1%}",
        f"- 终态覆盖率：{summary.get('terminal_coverage', 0):.1%}", "",
        "## 结果汇总", "",
    ]
    for status in ("PASS", "FAIL", "BLOCKED", "OUT_OF_SCOPE", "NOT_RUN"):
        lines.append(f"- {status}: {summary['counts'].get(status, 0)}")
    lines += ["", "## 发布风险建议", "", release_advice(data, summary), "", "## 缺陷", ""]
    if data.get("defects"):
        for item in data["defects"]:
            lines += [
                f"### {item.get('defect_id')} {item.get('title')}", "",
                f"- 模块/场景：{item.get('module')} / {item.get('scene')}",
                f"- 实际：{item.get('actual')}", f"- 预期：{item.get('expected')}",
                f"- 影响：{item.get('impact')}", f"- 证据：{text(item.get('evidence'))}", "",
            ]
    else:
        lines.append("无确认缺陷。")
    lines += ["", "## 探索发现", ""]
    if data.get("explorations"):
        for item in data["explorations"]:
            lines.append(f"- [{item.get('assessment')}] {item.get('scenario')}：{item.get('observation')}")
    else:
        lines.append("无额外探索发现。")
    if summary.get("pending"):
        lines += ["", "## 未执行范围", "", ", ".join(summary["pending"])]
    return "\n".join(lines) + "\n"


def build_xlsx(path: Path, data: dict, summary: dict) -> None:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
    except ImportError as exc:
        raise RuntimeError("openpyxl is required to build XLSX report") from exc
    workbook = Workbook()
    overview = workbook.active
    overview.title = "汇总"
    overview.append(["项目", "值"])
    rows = [
        ("环境", data.get("run", {}).get("environment", "")),
        ("测试地址", data.get("run", {}).get("target_url", "")),
        ("运行状态", data.get("run", {}).get("status", "")),
        ("用例总数", len(data.get("cases", []))),
        ("发布风险建议", release_advice(data, summary)),
        ("适用用例", summary.get("applicable", 0)),
        ("已执行", summary.get("executed", 0)),
        ("可判定率", f"{summary.get('verdict_rate', 0):.1%}"),
        ("终态覆盖率", f"{summary.get('terminal_coverage', 0):.1%}"),
    ] + [(status, summary["counts"].get(status, 0)) for status in ("PASS", "FAIL", "BLOCKED", "OUT_OF_SCOPE", "NOT_RUN")]
    for row in rows:
        overview.append(row)
    cases, tasks = indexes(data)
    result_sheet = workbook.create_sheet("用例结果")
    result_sheet.append(["用例ID", "任务", "标题", "状态", "实际结果", "证据", "缺陷ID"])
    task_for_case = {cid: task_id for task_id, task in tasks.items() for cid in task.get("case_ids", [])}
    for cid, case in cases.items():
        result = data.get("results", {}).get(cid, {"status": "NOT_RUN"})
        actual = [item.get("actual", "") for item in result.get("assertions", []) if isinstance(item, dict)]
        result_sheet.append([cid, task_for_case.get(cid, ""), case.get("title", ""), result.get("status", "NOT_RUN"), text(actual), text(result.get("evidence")), result.get("defect_id", "")])
    defect_sheet = workbook.create_sheet("缺陷")
    defect_headers = ["缺陷ID", "标题", "模块", "场景", "前置", "复现步骤", "实际", "预期", "复现率", "影响", "替代路径", "账号态", "通道", "证据", "时间"]
    defect_sheet.append(defect_headers)
    for item in data.get("defects", []):
        defect_sheet.append([item.get(key, "") if key not in {"preconditions", "steps", "evidence"} else text(item.get(key)) for key in ("defect_id", "title", "module", "scene", "preconditions", "steps", "actual", "expected", "repro_rate", "impact", "workaround", "account_state", "channel_id", "evidence", "observed_at")])
    exploration_sheet = workbook.create_sheet("探索发现")
    exploration_sheet.append(["任务", "场景", "动作", "观察", "判断", "证据", "缺陷ID", "时间"])
    for item in data.get("explorations", []):
        exploration_sheet.append([item.get("task_id", ""), item.get("scenario", ""), text(item.get("action")), item.get("observation", ""), item.get("assessment", ""), text(item.get("evidence")), item.get("defect_id", ""), item.get("observed_at", "")])
    for sheet in workbook.worksheets:
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
    workbook.save(path)


def report(path: Path, output_dir: Path) -> dict:
    data = load(path)
    summary = check_data(data, final=True)
    if not summary["ok"]:
        raise ValueError("final check failed: " + json.dumps(summary, ensure_ascii=False))
    if data.get("run", {}).get("status") != "USER_STOPPED":
        if summary["counts"].get("BLOCKED", 0):
            data["run"]["status"] = "PARTIAL_WITH_BLOCKERS"
        elif summary["counts"].get("OUT_OF_SCOPE", 0):
            data["run"]["status"] = "COMPLETED_IN_SCOPE"
        else:
            data["run"]["status"] = "COMPLETED"
        data["run"]["completed_at"] = now()
        save(path, data)
    output_dir.mkdir(parents=True, exist_ok=True)
    md_path = output_dir / "test-report.md"
    xlsx_path = output_dir / "test-report.xlsx"
    md_path.write_text(build_markdown(data, summary), encoding="utf-8")
    build_xlsx(xlsx_path, data, summary)
    return {"status": data["run"]["status"], "markdown": str(md_path), "xlsx": str(xlsx_path)}


def self_check() -> dict:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        manifest = root / "execution-manifest.json"
        data = {
            "cases": [
                {"case_id": "TC-1", "title": "正常场景", "original_steps": ["点击"], "original_assertions": ["成功"]},
                {"case_id": "TC-2", "title": "缺陷场景", "original_steps": ["提交"], "original_assertions": ["提示正确"]},
                {"case_id": "TC-3", "title": "宿主场景", "original_steps": ["启动宿主"], "original_assertions": ["启动成功"]},
            ],
            "tasks": [
                {"task_id": "TASK-1", "case_ids": ["TC-1", "TC-2"], "requirements": ["endpoint:WEB"]},
                {"task_id": "TASK-2", "case_ids": ["TC-3"], "requirements": ["endpoint:HOST"]},
            ],
        }
        save(manifest, data)
        init_manifest(manifest)
        configure(manifest, {"target_url": "https://example.test", "environment": "test", "channels": [{"channel_id": "browser-a", "status": "READY", "independent": True}]})
        contract = {"prepare": [{"action": "open"}], "verify": [{"check": "url", "expected": "open"}], "restore": [{"action": "reload"}], "escalate": ["return controller"]}
        preflight(manifest, "TASK-1", {
            "status": "READY", "state_contract": contract, "actual": "ready", "evidence": ["dom:url"], "channel_id": "browser-a",
            "verified_requirements": [{"requirement": "endpoint:WEB", "actual": "opened", "evidence": ["browser:url"]}],
        })
        preflight(manifest, "TASK-2", {"status": "OUT_OF_SCOPE", "actual": "Web run has no host", "evidence": ["scope:web-only"]})
        approve(manifest, "self-check")
        current = load(manifest)
        cases, _ = indexes(current)
        one = cases["TC-1"]
        record_result(manifest, "TASK-1", "TC-1", {
            "status": "PASS",
            "actions": [{"step_id": one["compiled_steps"][0]["step_id"], "actual": "clicked"}],
            "assertions": [{"assertion_id": one["compiled_assertions"][0]["assertion_id"], "status": "PASS", "expected": "success", "actual": "success", "evidence": ["dom:success"]}],
            "evidence": ["dom:success"],
        }, False)
        two = cases["TC-2"]
        record_result(manifest, "TASK-1", "TC-2", {
            "status": "FAIL",
            "actions": [{"step_id": two["compiled_steps"][0]["step_id"], "actual": "submitted"}],
            "assertions": [{"assertion_id": two["compiled_assertions"][0]["assertion_id"], "status": "FAIL", "expected": "correct message", "actual": "wrong message", "evidence": ["dom:wrong-message"]}],
            "evidence": ["dom:wrong-message"],
            "defect": {
                "title": "错误提示不符", "module": "demo", "scene": "submit", "preconditions": ["ready"],
                "steps": ["submit"], "actual": "wrong message", "expected": "correct message", "repro_rate": "1/1",
                "impact": "user confusion", "workaround": "none", "account_state": "anonymous", "channel_id": "browser-a",
                "evidence": ["dom:wrong-message"], "observed_at": now(),
            },
        }, False)
        record_exploration(manifest, "TASK-1", {
            "scenario": "重复提交", "action": "再次提交", "observation": "状态稳定",
            "assessment": "NO_ISSUE", "evidence": ["dom:stable"],
        })
        blocked_errors = result_errors(one, {
            "status": "BLOCKED", "actor_role": "CONTROLLER", "reason": "not prepared",
            "recovery_actions": ["prepare later"], "evidence": ["controller:execution-not-claimed"],
        })
        assert blocked_errors, "generic BLOCKED must be rejected"
        result = check(manifest, True)
        assert result["ok"], result
        outputs = report(manifest, root / "out")
        assert Path(outputs["markdown"]).exists() and Path(outputs["xlsx"]).exists()
        assert result["counts"]["OUT_OF_SCOPE"] == 1
        return {"status": "PASS", "counts": result["counts"], "execution_rate": result["execution_rate"]}


def add_payload_args(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--payload")
    group.add_argument("--payload-file")


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "check", "report", "configure", "preflight", "approve", "result", "exploration", "intervene", "reopen", "stop"):
        command = sub.add_parser(name)
        if name != "self-check":
            command.add_argument("--manifest", required=True)
        if name in {"configure", "preflight", "result", "exploration", "intervene", "reopen"}:
            add_payload_args(command)
        if name in {"preflight", "result", "exploration", "intervene"}:
            command.add_argument("--task", required=True)
        if name == "result":
            command.add_argument("--case", required=True)
            command.add_argument("--replace", action="store_true")
        if name == "approve":
            command.add_argument("--by", required=True)
        if name == "check":
            command.add_argument("--final", action="store_true")
        if name == "report":
            command.add_argument("--output-dir", required=True)
        if name == "stop":
            command.add_argument("--reason", required=True)
    sub.add_parser("self-check")
    args = parser.parse_args()
    path = Path(args.manifest) if hasattr(args, "manifest") else None
    commands = {
        "init": lambda: init_manifest(path),
        "configure": lambda: configure(path, payload(args)),
        "preflight": lambda: preflight(path, args.task, payload(args)),
        "approve": lambda: approve(path, args.by),
        "result": lambda: record_result(path, args.task, args.case, payload(args), args.replace),
        "exploration": lambda: record_exploration(path, args.task, payload(args)),
        "intervene": lambda: intervene(path, args.task, payload(args)),
        "reopen": lambda: reopen(path, payload(args)),
        "stop": lambda: stop(path, args.reason),
        "check": lambda: check(path, args.final),
        "report": lambda: report(path, Path(args.output_dir)),
        "self-check": self_check,
    }
    try:
        output = commands[args.command]()
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0 if output.get("ok", True) else 1
    except (ValueError, RuntimeError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
