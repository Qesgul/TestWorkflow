#!/usr/bin/env python3
"""代码审查范围、报告和测试风险映射的最小回归。"""

import json
import hashlib
import subprocess
import tempfile
from copy import deepcopy
from pathlib import Path

from build_code_review_report import build_reports
from build_report import build_defect_markdown
from capture_code_scope import capture_scope
from merge_shards import risk_advice, testability_statuses
from test_contract_smoke import plan, write_json
from validate_contract import validate


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        repository = root / "frontend"
        repository.mkdir()
        git(repository, "init")
        git(repository, "config", "user.name", "contract-smoke")
        git(repository, "config", "user.email", "contract-smoke@example.test")
        git(repository, "branch", "-M", "main")
        source = repository / "feature.js"
        source.write_text("export const limit = 50;\n", encoding="utf-8")
        git(repository, "add", "feature.js")
        git(repository, "commit", "-m", "base")
        git(repository, "checkout", "-b", "feature/review")
        source.write_text("export const limit = 51;\n", encoding="utf-8")
        git(repository, "add", "feature.js")
        git(repository, "commit", "-m", "change limit")

        cases_path = root / "cases.md"
        cases_path.write_text(
            "| 用例编号 | 用例标题 | 优先级 | 前置条件 | 测试步骤 | 预期结果 | 测试层级 | 测试数据 |\n"
            "|---|---|---|---|---|---|---|---|\n"
            "| TC-001 | 收藏后刷新仍保留 | P0 | 用户已登录 | 1. 点击收藏；2. 刷新页面 | 刷新后仍显示已收藏 | L0 | 模板=qa-template-001；初始收藏状态=否 |\n"
            "| TC-002 | 收藏后刷新仍保留 | P1 | 用户已登录 | 1. 点击收藏；2. 刷新页面 | 刷新后仍显示已收藏 | L1 | 模板=qa-template-001；初始收藏状态=否 |\n",
            encoding="utf-8",
        )
        raw_path = root / "prd.md"
        slim_path = root / "prd-slim.md"
        raw_path.write_text("# PRD\n\nREQ-1：收藏后刷新保持状态。\n", encoding="utf-8")
        slim_path.write_text("# PRD 精简版\n\nREQ-1：收藏后刷新保持状态。\n", encoding="utf-8")
        current_plan = plan(cases_path, raw_path, slim_path)
        scope = capture_scope(repository, "main", "feature/review", "frontend")
        scope["file_reviews"] = [
            {"path": path, "status": "REVIEWED", "summary": "已核对边界变更与需求口径"}
            for path in scope["changed_files"]
        ]
        current_plan["code_review"] = {
            "status": "COMPLETED",
            "trigger_reason": "提供了技术方案和前端代码仓库",
            "basis_documents": [
                {
                    "role": "PRD",
                    "path": str(cases_path),
                    "sha256": hashlib.sha256(cases_path.read_bytes()).hexdigest(),
                }
            ],
            "repositories": [scope],
            "checks": [
                {
                    "id": "CR-CHECK-001",
                    "module": "输入限制",
                    "dimension": "边界",
                    "precondition": "输入达到 50/51 字",
                    "expected": "限制与 PRD 一致且触发正确提示",
                    "source_refs": ["PRD#输入限制", "feature.js:1"],
                }
            ],
            "findings": [
                {
                    "id": "CR-001",
                    "severity": "HIGH",
                    "category": "RISK",
                    "confidence": "LIKELY",
                    "repository_id": "frontend",
                    "title": "输入上限可能存在一位偏差",
                    "location": "feature.js:1",
                    "mechanism": "分支将限制从 50 改为 51",
                    "evidence": ["git diff: limit 50 -> 51"],
                    "trigger": "输入第 51 个字符",
                    "recommendation": "运行 50/51 字边界用例并核对 PRD",
                    "disposition": "RUNTIME_VALIDATE",
                    "runtime_validation": "REQUIRED",
                    "target_assertions": [{"case_id": "TC-001", "assertion_id": "ASSERT-1"}],
                    "target_exploration_focuses": [],
                }
            ],
            "quality_checks": [
                {
                    "id": "QC-STATIC-001",
                    "kind": "STATIC",
                    "status": "PASSED",
                    "scope": "本次前端变更",
                    "command": "npm run lint -- feature.js",
                    "evidence": ["lint passed"],
                    "effectiveness": "NOT_APPLICABLE",
                    "finding_ids": [],
                },
                {
                    "id": "QC-UNIT-001",
                    "kind": "UNIT",
                    "status": "NOT_AVAILABLE",
                    "scope": "输入上限关键分支",
                    "reason": "仓库未提供单元测试命令",
                    "critical_paths": ["输入上限校验"],
                    "effectiveness": "UNKNOWN",
                    "finding_ids": [],
                },
            ],
            "testability": {
                "status": "COMPLETE",
                "manifest": [
                    {
                        "id": "TESTABILITY-CONFIG-001",
                        "kind": "CONFIG",
                        "name": "输入长度限制",
                        "source_refs": ["feature.js:1"],
                        "test_implication": "验证 50/51 字边界提示与提交限制",
                        "verification_route": "BROWSER",
                        "status": "READY",
                        "target_assertions": [{"case_id": "TC-001", "assertion_id": "ASSERT-1"}],
                        "target_exploration_focuses": [],
                    }
                ],
                "gaps": [],
            },
            "open_questions": [],
        }
        plan_path = root / "release-plan.json"
        write_json(plan_path, current_plan)
        assert not validate(plan_path)

        markdown, xlsx = build_reports(plan_path, root / "reports")
        assert markdown.is_file() and xlsx.is_file()
        from openpyxl import load_workbook

        workbook = load_workbook(xlsx, read_only=True)
        try:
            assert {"概览", "审查检查项", "评审发现", "质量验证", "可测性清单", "待确认清单"} <= set(workbook.sheetnames)
        finally:
            workbook.close()

        passed = {
            "TC-001": {
                "case_id": "TC-001",
                "status": "PASS",
                "step_results": [{"assertions": [{"assertion_id": "ASSERT-1", "status": "PASS"}]}],
            },
            "TC-002": {"case_id": "TC-002", "status": "PASS"},
        }
        assert risk_advice(current_plan, passed, [], [], []) == "LOW"
        assert testability_statuses(current_plan, passed, []) == {"TESTABILITY-CONFIG-001": "COVERED"}
        generic_pass = deepcopy(passed)
        generic_pass["TC-001"]["step_results"] = []
        assert risk_advice(current_plan, generic_pass, [], [], []) == "HIGH"

        invalid_disposition = deepcopy(current_plan)
        invalid_disposition["code_review"]["findings"][0].update(
            {"category": "CODE_DEFECT", "confidence": "CONFIRMED", "disposition": "RUNTIME_VALIDATE"}
        )
        write_json(plan_path, invalid_disposition)
        assert any("必须标为 MUST_FIX" in error for error in validate(plan_path))
        static_defect = deepcopy(invalid_disposition)
        static_defect["code_review"]["findings"][0]["disposition"] = "MUST_FIX"
        assert "代码审查确认缺陷" in build_defect_markdown(static_defect, {"run": {}, "defects": []})

        missing_file_conclusion = deepcopy(current_plan)
        missing_file_conclusion["code_review"]["repositories"][0]["file_reviews"] = []
        write_json(plan_path, missing_file_conclusion)
        assert any("逐项评审" in error for error in validate(plan_path))

        missing_quality = deepcopy(current_plan)
        missing_quality["code_review"]["quality_checks"] = []
        write_json(plan_path, missing_quality)
        assert any("质量验证记录" in error for error in validate(plan_path))

        unlinked_testability = deepcopy(current_plan)
        unlinked_testability["code_review"]["testability"]["manifest"][0]["target_assertions"] = []
        write_json(plan_path, unlinked_testability)
        assert any("READY 项必须映射" in error for error in validate(plan_path))

        unresolved = deepcopy(passed)
        unresolved["TC-001"]["status"] = "NOT_RUN"
        assert risk_advice(current_plan, unresolved, [], [], []) == "HIGH"

        tampered = deepcopy(current_plan)
        tampered["code_review"]["repositories"][0]["diff_sha256"] = "0" * 64
        write_json(plan_path, tampered)
        assert any("diff_sha256" in error for error in validate(plan_path))

    print("code review smoke passed")


if __name__ == "__main__":
    main()
