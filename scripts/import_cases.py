#!/usr/bin/env python3
"""无损导入 Markdown、JSON 或 XLSX 用例到 release-plan.json。"""

import argparse
import hashlib
import json
import re
from pathlib import Path


HEADER_ALIASES = {
    "id": {"用例编号", "用例id", "编号", "case id", "case_id", "id"},
    "title": {"用例标题", "标题", "title"},
    "priority": {"优先级", "priority"},
    "preconditions": {"前置条件", "preconditions"},
    "steps": {"测试步骤", "步骤", "steps"},
    "expected": {"预期结果", "预期", "expected"},
    "test_level": {"测试层级", "层级", "test level", "test_level", "level"},
    "test_data": {"测试数据", "test data", "test_data"},
    "execution_route": {"执行路由", "自动化方式", "自动化可行性", "automation", "execution_route"},
    "route_note": {"执行路由说明", "自动化备注", "automation_note", "route_note"},
}
REQUIRED_COLUMNS = {"id", "title", "priority", "steps", "expected"}
RAW_FIELDS = (
    "id",
    "source",
    "source_ref",
    "title",
    "priority",
    "preconditions_text",
    "steps_text",
    "expected_text",
    "test_level",
    "test_data_text",
)


def normalized(value: object) -> str:
    return str(value or "").strip().lower()


def case_fingerprint(case: dict) -> str:
    payload = {field: case.get(field, "") for field in RAW_FIELDS}
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def source_manifest(path: Path, cases: list[dict], case_source: str) -> dict:
    return {
        "source_path": str(path),
        "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "case_source": case_source,
        "case_count": len(cases),
        "case_fingerprints": {case["id"]: case_fingerprint(case) for case in cases},
    }


def column_map(cells: list[object]) -> dict[str, int]:
    return {
        field: index
        for index, cell in enumerate(cells)
        for field, aliases in HEADER_ALIASES.items()
        if normalized(cell) in aliases
    }


def split_markdown_row(line: str) -> list[str]:
    body = line.strip().strip("|")
    return [cell.replace(r"\|", "|").strip() for cell in re.split(r"(?<!\\)\|", body)]


def read_markdown(path: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    columns: dict[str, int] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.lstrip().startswith("|"):
            columns = {}
            continue
        cells = split_markdown_row(line)
        candidate = column_map(cells)
        if REQUIRED_COLUMNS <= candidate.keys():
            columns = candidate
            continue
        if not columns or all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
            continue
        row = {
            field: cells[index] if index < len(cells) else ""
            for field, index in columns.items()
        }
        if row.get("id"):
            rows.append(row)
    return rows


def read_xlsx(path: Path) -> list[dict[str, str]]:
    from openpyxl import load_workbook

    sheet = load_workbook(path, read_only=True, data_only=True).active
    rows = list(sheet.iter_rows(values_only=True))
    header_index = next(
        (index for index, row in enumerate(rows[:30]) if REQUIRED_COLUMNS <= column_map(list(row)).keys()),
        None,
    )
    if header_index is None:
        raise ValueError("XLSX 未找到完整用例表头")
    columns = column_map(list(rows[header_index]))
    return [
        {
            field: str(row[index] or "").strip() if index < len(row) else ""
            for field, index in columns.items()
        }
        for row in rows[header_index + 1 :]
        if columns["id"] < len(row) and str(row[columns["id"]] or "").strip()
    ]


def raw_case(row: dict[str, str], source_name: str, case_source: str) -> dict:
    case_id = row["id"].strip()
    return {
        "id": case_id,
        "source": case_source,
        "source_ref": f"{source_name}#{case_id}",
        "title": row.get("title", "").strip(),
        "priority": row.get("priority", "").strip().upper(),
        "preconditions_text": row.get("preconditions", "").strip(),
        "steps_text": row.get("steps", "").strip(),
        "expected_text": row.get("expected", "").strip(),
        "test_level": row.get("test_level", "").strip().upper(),
        "test_data_text": row.get("test_data", "").strip(),
        "requirement_ids": [],
        "execution": {
            "contract_status": "RAW_IMPORTED",
            "interactive": None,
            "session_profile": None,
            "execution_lane": None,
            "endpoint_preference": "any",
            "depends_on_case_ids": [],
            "exclusive_resources": [],
            "test_data_required": None,
            "test_data": {},
            "route": row.get("execution_route", "").strip().upper() or None,
            "route_note": row.get("route_note", "").strip(),
            "evidence_level": None,
            "required_actions": [],
            "steps": [],
        },
    }


def new_plan(name: str, url: str, environment: str) -> dict:
    return {
        "schema_version": "3.2",
        "requirement": {
            "name": name,
            "environment": environment,
            "base_url": url,
            "build_id": "unknown",
            "commit_hash": "unknown",
            "source_documents": [],
            "implementation_sources": [],
        },
        "mode": "CASES_WITH_EXPLORATION",
        "authorization": {
            "status": "PENDING",
            "approved_at": None,
            "allowed_mutations": [],
            "approved_scope_exclusions": [],
        },
        "worker_pool": {
            "parallel_preference": "multi_endpoint_first",
            "requested_endpoints": 2,
            "serial_fallback": True,
            "batch_size": 20,
        },
        "risks": [],
        "code_review": {
            "status": "NOT_APPLICABLE",
            "trigger_reason": "未提供实现代码",
            "repositories": [],
            "findings": [],
            "quality_checks": [],
            "testability": {"status": "NOT_APPLICABLE", "manifest": [], "gaps": []},
        },
        "scripts": [],
        "source_manifests": [],
        "test_design": {"status": "EXTERNAL_FINAL_CASES", "basis": [], "coverage": [], "matrices": [], "baselines": []},
        "cases": [],
    }


def load_cases(path: Path, case_source: str) -> list[dict]:
    if path.suffix.lower() == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("schema_version") in {"3.1", "3.2"}:
            return payload.get("cases", [])
        rows = payload.get("cases", [])
        return [
            raw_case(
                {
                    "id": row.get("id", ""),
                    "title": row.get("title", ""),
                    "priority": row.get("priority", ""),
                    "preconditions": row.get("preconditions_text", row.get("preconditions", "")),
                    "steps": row.get("steps_text", row.get("steps", "")),
                    "expected": row.get("expected_text", row.get("expected", "")),
                },
                path.name,
                case_source,
            )
            for row in rows
        ]
    rows = read_xlsx(path) if path.suffix.lower() == ".xlsx" else read_markdown(path)
    return [raw_case(row, path.name, case_source) for row in rows]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-doc", required=True)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--name", default="")
    parser.add_argument("--url", default="")
    parser.add_argument("--environment", default="test")
    parser.add_argument(
        "--case-source",
        choices=("USER_PROVIDED", "WORKFLOW_GENERATED", "MODEL_SUPPLEMENTED"),
        default="USER_PROVIDED",
    )
    args = parser.parse_args()

    source = Path(args.case_doc).resolve()
    plan_path = Path(args.plan).resolve()
    plan = (
        json.loads(plan_path.read_text(encoding="utf-8"))
        if plan_path.is_file()
        else new_plan(args.name or source.stem, args.url, args.environment)
    )
    cases = load_cases(source, args.case_source)
    ids = [case.get("id") for case in cases]
    if not cases or len(ids) != len(set(ids)) or any(not case_id for case_id in ids):
        raise ValueError("导入结果为空、缺少编号或存在重复编号")
    plan["cases"] = cases
    plan["schema_version"] = "3.2"
    plan["source_manifests"] = [source_manifest(source, cases, args.case_source)]
    documents = plan.setdefault("requirement", {}).setdefault("source_documents", [])
    if str(source) not in documents:
        documents.append(str(source))
    design = plan.setdefault("test_design", {"status": "EXTERNAL_FINAL_CASES", "basis": [], "coverage": [], "matrices": [], "baselines": []})
    if not design.get("basis"):
        design["basis"] = [{
            "id": "BASIS-CASE-DOC",
            "role": "CASE_DOCUMENT",
            "path": str(source),
            "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        }]
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": "IMPORTED", "case_count": len(cases), "plan": str(plan_path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
