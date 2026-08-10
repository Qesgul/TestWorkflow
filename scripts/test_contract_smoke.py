#!/usr/bin/env python3
"""最小回归：全量闭合可报告，伪 PASS、遗漏和 endpoint 抢占会被拒绝。"""

import json
import hashlib
import tempfile
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path

from build_report import build_defect_markdown, build_defect_xlsx, build_report
from import_cases import load_cases, source_manifest
from init_run import init_run
from merge_shards import execution_outcome, merge, merge_defects, risk_advice
from validate_contract import validate


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def case(case_id: str, priority: str = "P0") -> dict:
    profile = "account-a" if case_id == "TC-001" else "account-b"
    return {
        "id": case_id,
        "source": "USER_PROVIDED",
        "source_ref": f"cases.md#{case_id}",
        "title": "收藏后刷新仍保留",
        "priority": priority,
        "test_level": "L0" if case_id == "TC-001" else "L1",
        "preconditions_text": "用户已登录",
        "steps_text": "1. 点击收藏；2. 刷新页面",
        "expected_text": "刷新后仍显示已收藏",
        "test_data_text": "模板=qa-template-001；初始收藏状态=否",
        "requirement_ids": ["REQ-1"],
        "execution": {
            "contract_status": "COMPILED",
            "interactive": True,
            "session_profile": profile,
            "execution_lane": f"lane-{case_id.lower()}",
            "state_phase": "query",
            "endpoint_preference": "any",
            "depends_on_case_ids": [],
            "exclusive_resources": [case_id],
            "test_data_required": False,
            "test_data": {},
            "route": "BROWSER",
            "route_note": "",
            "evidence_level": "strong",
            "required_actions": [
                {"id": "ACT-1", "type": "click", "source_step_id": "SOURCE-STEP-1"},
                {"id": "ACT-2", "type": "reload", "source_step_id": "SOURCE-STEP-2"},
            ],
            "steps": [
                {
                    "id": "STEP-1",
                    "instruction": "收藏并刷新",
                    "actions": ["ACT-1", "ACT-2"],
                    "assertions": [
                        {
                            "id": "ASSERT-1",
                            "type": "dom",
                            "condition": "state_equals",
                            "expected": "collected",
                            "core": True,
                            "source_step_id": "SOURCE-STEP-2",
                        }
                    ],
                }
            ],
        },
    }


def plan(source_path: Path, raw_path: Path, slim_path: Path) -> dict:
    cases = [case("TC-001"), case("TC-002", "P1")]
    return {
        "schema_version": "3.2",
        "requirement": {
            "name": "contract-smoke",
            "environment": "test",
            "base_url": "https://example.test",
            "build_id": "build-1",
            "commit_hash": "commit-1",
            "source_documents": ["cases.md"],
            "implementation_sources": [],
        },
        "mode": "STRICT_CASES",
        "authorization": {
            "status": "APPROVED",
            "approved_at": datetime.now(timezone.utc).isoformat(),
            "allowed_mutations": [],
            "approved_scope_exclusions": [],
        },
        "worker_pool": {
            "parallel_preference": "multi_endpoint_first",
            "requested_endpoints": 2,
            "serial_fallback": True,
            "batch_size": 20,
        },
        "code_review": {
            "status": "NOT_APPLICABLE",
            "trigger_reason": "契约冒烟未提供实现代码",
            "repositories": [],
            "findings": [],
        },
        "risks": [],
        "scripts": [],
        "test_design": {
            "status": "COMPLETE",
            "basis": [
                {"id": "BASIS-PRD", "role": "ORIGINAL_PRD", "path": str(raw_path), "sha256": hashlib.sha256(raw_path.read_bytes()).hexdigest()},
                {"id": "BASIS-SLIM", "role": "WORKING_INDEX", "path": str(slim_path), "sha256": hashlib.sha256(slim_path.read_bytes()).hexdigest()},
            ],
            "coverage": [
                {"id": "COV-REQ-1", "kind": "RULE", "source_ref": "prd.md#REQ-1", "status": "COVERED", "case_ids": ["TC-001", "TC-002"]}
            ],
            "matrices": [],
            "baselines": [],
        },
        "source_manifests": [source_manifest(source_path, cases, "USER_PROVIDED")],
        "cases": cases,
    }


def passed(case_id: str, evidence: str, action_receipts: list[str], assertion_receipt: str, sentinel_receipt: str) -> dict:
    return {
        "case_id": case_id,
        "status": "PASS",
        "stability": "STABLE",
        "attempts": 1,
        "summary": "收藏状态持久化符合预期",
        "observability": {
            "sentinel_receipt": sentinel_receipt,
            "observed_anomaly_ids": [],
            "unplanned_recovery_actions": [],
        },
        "performed_actions": [
            {
                "action_id": "ACT-1",
                "type": "click",
                "status": "PASS",
                "actual": "已点击收藏",
                "execution_receipt": action_receipts[0],
            },
            {
                "action_id": "ACT-2",
                "type": "reload",
                "status": "PASS",
                "actual": "页面已刷新",
                "execution_receipt": action_receipts[1],
            },
        ],
        "step_results": [
            {
                "step_id": "STEP-1",
                "status": "PASS",
                "assertions": [
                    {
                        "assertion_id": "ASSERT-1",
                        "status": "PASS",
                        "expected": "collected",
                        "actual": "collected",
                        "source_step_id": "SOURCE-STEP-2",
                        "evidence": [evidence],
                        "execution_receipt": assertion_receipt,
                    }
                ],
            }
        ],
    }


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        source_path = root / "cases.md"
        source_path.write_text(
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
        current_plan = plan(source_path, raw_path, slim_path)
        plan_path = root / "release-plan.json"
        write_json(plan_path, current_plan)
        assert not validate(plan_path)

        run_dir = init_run(plan_path, root / "runs")
        state_path = run_dir / "run-state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        now = datetime.now(timezone.utc)
        state["environment"] = {
            "status": "READY",
            "endpoints": [
                {
                    "id": "browser-a",
                    "tool_namespace": "mcp__playwright_a",
                    "instance_id": "instance-a",
                    "status": "READY",
                    "profiles": ["account-a"],
                    "verification_receipt": "evidence/receipts/browser-a.json",
                },
                {
                    "id": "browser-b",
                    "tool_namespace": "mcp__playwright_b",
                    "instance_id": "instance-b",
                    "status": "READY",
                    "profiles": ["account-b"],
                    "verification_receipt": "evidence/receipts/browser-b.json",
                },
            ],
            "worker_bindings": [
                {"execution_unit_id": "worker-a", "endpoint_id": "browser-a", "status": "READY"},
                {"execution_unit_id": "worker-b", "endpoint_id": "browser-b", "status": "READY"},
            ],
            "execution_mode": "parallel",
            "fallback_reason": None,
            "build_epoch": {
                "fingerprint": "build-1",
                "source": "test",
                "verified_at": now.isoformat(),
            },
            "build_changed": False,
            "session_profiles": [],
        }
        for endpoint, namespace, instance in (
            ("browser-a", "mcp__playwright_a", "instance-a"),
            ("browser-b", "mcp__playwright_b", "instance-b"),
        ):
            write_json(
                run_dir / f"evidence/receipts/{endpoint}.json",
                {
                    "kind": "endpoint_verification",
                    "producer": "playwright_mcp",
                    "endpoint_id": endpoint,
                    "tool_namespace": namespace,
                    "instance_id": instance,
                    "call_ref": f"call-{endpoint}",
                    "url": "https://example.test",
                    "started_at": now.isoformat(),
                    "finished_at": (now + timedelta(milliseconds=100)).isoformat(),
                },
            )
        batches = []
        for index, (case_id, endpoint) in enumerate((("TC-001", "browser-a"), ("TC-002", "browser-b")), 1):
            shard_name = f"shards/batch-{index}.json"
            evidence = f"evidence/dom/{case_id}.json"
            (run_dir / evidence).write_text('{"state":"collected"}', encoding="utf-8")
            endpoint_doc = next(item for item in state["environment"]["endpoints"] if item["id"] == endpoint)
            action_receipts = [
                f"evidence/receipts/{case_id}-ACT-1.json",
                f"evidence/receipts/{case_id}-ACT-2.json",
            ]
            assertion_receipt = f"evidence/receipts/{case_id}-ASSERT-1.json"
            sentinel_receipt = f"evidence/receipts/{case_id}-sentinels.json"
            for action_id, operation, receipt_path in (
                ("ACT-1", "click", action_receipts[0]),
                ("ACT-2", "reload", action_receipts[1]),
            ):
                write_json(
                    run_dir / receipt_path,
                    {
                        "kind": "playwright_action",
                        "producer": "playwright_mcp",
                        "case_id": case_id,
                        "action_id": action_id,
                        "endpoint_id": endpoint,
                        "tool_namespace": endpoint_doc["tool_namespace"],
                        "instance_id": endpoint_doc["instance_id"],
                        "operation": operation,
                        "call_ref": f"call-{case_id}-{action_id}",
                        "url": "https://example.test",
                        "started_at": (now + timedelta(seconds=index)).isoformat(),
                        "finished_at": (now + timedelta(seconds=index, milliseconds=100)).isoformat(),
                    },
                )
            write_json(
                run_dir / assertion_receipt,
                {
                    "kind": "assertion",
                    "producer": "playwright_mcp",
                    "case_id": case_id,
                    "assertion_id": "ASSERT-1",
                    "endpoint_id": endpoint,
                    "tool_namespace": endpoint_doc["tool_namespace"],
                    "instance_id": endpoint_doc["instance_id"],
                    "call_ref": f"call-{case_id}-ASSERT-1",
                    "url": "https://example.test",
                    "started_at": (now + timedelta(seconds=index, milliseconds=100)).isoformat(),
                    "finished_at": (now + timedelta(seconds=index, milliseconds=200)).isoformat(),
                },
            )
            write_json(
                run_dir / sentinel_receipt,
                {
                    "kind": "sentinel_snapshot",
                    "producer": "playwright_mcp",
                    "case_id": case_id,
                    "endpoint_id": endpoint,
                    "tool_namespace": endpoint_doc["tool_namespace"],
                    "instance_id": endpoint_doc["instance_id"],
                    "anomaly_ids": [],
                    "call_ref": f"call-{case_id}-sentinels",
                    "url": "https://example.test",
                    "started_at": (now + timedelta(seconds=index, milliseconds=200)).isoformat(),
                    "finished_at": (now + timedelta(seconds=index, milliseconds=300)).isoformat(),
                },
            )
            result = passed(case_id, evidence, action_receipts, assertion_receipt, sentinel_receipt)
            lane = next(item for item in current_plan["cases"] if item["id"] == case_id)["execution"]["execution_lane"]
            shard = {
                "schema_version": "3.0",
                "batch_id": f"BATCH-{index}",
                "lane_id": lane,
                "endpoint_id": endpoint,
                "batch_status": "completed",
                "case_ids": [case_id],
                "completed_case_ids": [case_id],
                "pending_case_ids": [],
                "results": [result],
                "anomalies": [],
                "defects": [],
            }
            write_json(run_dir / shard_name, shard)
            batches.append(
                {
                    "batch_id": f"BATCH-{index}",
                    "lane_id": lane,
                    "endpoint_id": endpoint,
                    "execution_unit_id": f"worker-{'a' if index == 1 else 'b'}",
                    "lease_id": f"lease-{index}",
                    "state_phase": "query",
                    "session_epoch": 1,
                    "case_ids": [case_id],
                    "lease_status": "completed",
                    "started_at": (now + timedelta(seconds=index)).isoformat(),
                    "finished_at": (now + timedelta(seconds=index + 1)).isoformat(),
                    "shard": shard_name,
                }
            )
        state["execution_plan"]["batches"] = batches
        state["insight_review"] = {"status": "COMPLETED", "sources": ["runtime"]}
        write_json(state_path, state)

        merge(plan_path, state_path)
        errors = validate(plan_path, state_path, final=True)
        assert not errors, errors
        markdown, xlsx, defect_markdown, defect_xlsx = build_report(plan_path, state_path)
        assert all(path.is_file() for path in (markdown, xlsx, defect_markdown, defect_xlsx))
        assert "## 设计覆盖" in markdown.read_text(encoding="utf-8")
        assert "本轮未确认运行时或代码审查缺陷" in defect_markdown.read_text(encoding="utf-8")

        valid_state = json.loads(state_path.read_text(encoding="utf-8"))
        invalid_level_plan = deepcopy(current_plan)
        invalid_level_plan["cases"][0]["test_level"] = "P0"
        invalid_level_path = root / "invalid-level-plan.json"
        write_json(invalid_level_path, invalid_level_plan)
        assert any("test_level" in error for error in validate(invalid_level_path))
        invalid_coverage_plan = deepcopy(current_plan)
        invalid_coverage_plan["test_design"]["coverage"][0]["case_ids"] = ["TC-404"]
        invalid_coverage_path = root / "invalid-coverage-plan.json"
        write_json(invalid_coverage_path, invalid_coverage_plan)
        assert any("COVERED" in error for error in validate(invalid_coverage_path))
        open_intervention = deepcopy(valid_state)
        open_intervention["orchestration"] = {
            "status": "ACTIVE",
            "last_progress_at": now.isoformat(),
            "interventions": [
                {
                    "id": "INT-001",
                    "batch_id": "BATCH-1",
                    "problem_type": "EXECUTION_INCOMPLETE",
                    "detail": "子任务遗漏核心断言",
                    "action": "退回并重派未完成用例",
                    "outcome": "OPEN",
                    "evidence": [],
                    "recorded_at": now.isoformat(),
                }
            ],
        }
        write_json(state_path, open_intervention)
        open_errors = validate(plan_path, state_path, final=True)
        assert any("主控" in error or "未关闭" in error for error in open_errors), open_errors
        write_json(state_path, valid_state)
        sample_defect = {
            "id": "BUG-001",
            "failure_signature": "favorite-state-lost-after-reload",
            "source": "PLANNED_ASSERTION_FAILURE",
            "status": "OPEN",
            "first_case_id": "TC-001",
            "related_case_ids": ["TC-001"],
            "severity": "HIGH",
            "module": "收藏模块",
            "scenario": "收藏后刷新持久化",
            "preconditions": "用户已登录且模板未收藏",
            "page_url": "https://example.test/template/1",
            "endpoint_id": "browser-a",
            "session_profile": "account-a",
            "title": "收藏后刷新状态丢失",
            "actual": "刷新后恢复为未收藏",
            "expected": "刷新后保持已收藏",
            "reproduction_steps": ["打开模板详情并点击收藏", "刷新页面", "检查收藏状态"],
            "reproducibility": {"attempts": 2, "reproduced": 2},
            "impact_scope": "登录用户收藏状态",
            "workaround_available": False,
            "risk_factors": ["STATE_LOSS"],
            "discovered_at": now.isoformat(),
            "confirmation": {"result": "REPRODUCED"},
            "evidence": ["evidence/dom/TC-001.json"],
        }
        deduplicated = merge_defects(
            [],
            [
                {"id": "BUG-001", "failure_signature": "favorite-state-lost-after-reload", "related_case_ids": ["TC-001"], "evidence": ["evidence/dom/TC-001.json"]},
                {"id": "BUG-002", "failure_signature": "favorite-state-lost-after-reload", "related_case_ids": ["TC-002"], "evidence": ["evidence/dom/TC-002.json"]},
            ],
        )
        assert len(deduplicated) == 1 and deduplicated[0]["related_case_ids"] == ["TC-001", "TC-002"]
        defect_text = build_defect_markdown(current_plan, {"run": valid_state["run"], "defects": [sample_defect]})
        assert all(value in defect_text for value in ("收藏后刷新持久化", "用户已登录", "刷新页面", "实际结果", "预期结果"))
        sample_defect_xlsx = root / "sample-defect-report.xlsx"
        build_defect_xlsx(sample_defect_xlsx, current_plan, {"defects": [sample_defect]})
        from openpyxl import load_workbook

        sample_workbook = load_workbook(sample_defect_xlsx, read_only=True)
        try:
            assert {"缺陷列表", "复现步骤", "代码审查确认缺陷"} <= set(sample_workbook.sheetnames)
            assert sample_workbook["复现步骤"].max_row == 4
        finally:
            sample_workbook.close()
        invalid_defect_state = deepcopy(valid_state)
        invalid_defect_state["defects"] = [dict(sample_defect)]
        invalid_defect_state["defects"][0].pop("scenario")
        write_json(state_path, invalid_defect_state)
        assert any("缺少 scenario" in error for error in validate(plan_path, state_path, final=True))
        write_json(state_path, valid_state)

        exploration_plan = deepcopy(current_plan)
        exploration_plan["mode"] = "CASES_WITH_EXPLORATION"
        exploration_plan["exploration_charters"] = [
            {
                "id": "EXP-001",
                "module": "收藏模块",
                "objective": "围绕收藏状态边界探索未覆盖路径",
                "seed_case_ids": ["TC-001"],
                "focuses": ["刷新后状态", "重复操作"],
                "stop_conditions": ["发现确认缺陷", "完成两个关注点"],
                "session_profile": "account-a",
                "state_phase": "query",
                "evidence_level": "strong",
            }
        ]
        exploration_plan["historical_benchmarks"] = [
            {
                "id": "HB-001",
                "knowledge_ref": "KB-TH-003",
                "title": "状态边界回归",
                "risk": "HIGH",
                "check": "重复操作与刷新后的状态一致性",
                "target_assertions": [],
                "target_exploration_focuses": [{"exploration_id": "EXP-001", "focus": "重复操作"}],
            }
        ]
        exploration_plan_path = root / "exploration-plan.json"
        write_json(exploration_plan_path, exploration_plan)
        assert not validate(exploration_plan_path)
        exploration_receipt = "evidence/receipts/EXP-001-action.json"
        write_json(
            run_dir / exploration_receipt,
            {
                "kind": "playwright_action",
                "producer": "playwright_mcp",
                "case_id": "EXP-001",
                "endpoint_id": "browser-a",
                "tool_namespace": "mcp__playwright_a",
                "instance_id": "instance-a",
                "operation": "click",
                "call_ref": "call-EXP-001-action",
                "url": "https://example.test",
                "started_at": (now + timedelta(seconds=5)).isoformat(),
                "finished_at": (now + timedelta(seconds=5, milliseconds=100)).isoformat(),
            },
        )
        explored_state = deepcopy(valid_state)
        explored_state["plan_sha256"] = hashlib.sha256(exploration_plan_path.read_bytes()).hexdigest()
        explored_state["exploration"] = {
            "status": "COMPLETED",
            "results": [
                {
                    "charter_id": "EXP-001",
                    "status": "NO_NEW_DEFECT",
                    "endpoint_id": "browser-a",
                    "summary": "重复操作和刷新后均未发现新问题",
                    "started_at": (now + timedelta(seconds=4)).isoformat(),
                    "finished_at": (now + timedelta(seconds=6)).isoformat(),
                    "completed_focuses": ["刷新后状态", "重复操作"],
                    "action_receipts": [exploration_receipt],
                    "observed_anomaly_ids": [],
                    "defect_ids": [],
                }
            ],
        }
        explored_results = {item["case_id"]: item for item in explored_state["results"]}
        explored_state["execution_outcome"] = execution_outcome(
            exploration_plan, explored_results, explored_state["exploration"]["results"]
        )
        explored_state["risk_advice"] = risk_advice(
            exploration_plan, explored_results, [], [], explored_state["exploration"]["results"]
        )
        assert explored_state["risk_advice"] == "LOW"
        assert risk_advice(exploration_plan, explored_results, [], [], []) == "HIGH"
        write_json(state_path, explored_state)
        assert not validate(exploration_plan_path, state_path, final=True)
        markdown, xlsx, defect_markdown, defect_xlsx = build_report(exploration_plan_path, state_path)
        assert all(path.is_file() for path in (markdown, xlsx, defect_markdown, defect_xlsx))
        workbook = load_workbook(xlsx, read_only=True)
        try:
            assert {"设计覆盖", "模块级探索", "历史缺陷基准", "代码审查风险", "主控干预"} <= set(workbook.sheetnames)
        finally:
            workbook.close()
        exploration_defect = deepcopy(explored_state)
        direct_defect = deepcopy(sample_defect)
        direct_defect.update({"source_exploration_id": "EXP-001", "related_case_ids": ["TC-001"]})
        exploration_defect["defects"] = [direct_defect]
        exploration_defect["exploration"]["results"][0].update(
            {"status": "DEFECT_CONFIRMED", "defect_ids": ["BUG-001"]}
        )
        exploration_defect["risk_advice"] = risk_advice(
            exploration_plan,
            explored_results,
            [],
            exploration_defect["defects"],
            exploration_defect["exploration"]["results"],
        )
        write_json(state_path, exploration_defect)
        assert not validate(exploration_plan_path, state_path, final=True)
        write_json(state_path, valid_state)

        fake = deepcopy(valid_state)
        fake["results"][0]["step_results"][0]["assertions"][0]["actual"] = "需交互验证"
        write_json(state_path, fake)
        assert any("占位" in error for error in validate(plan_path, state_path, final=True))

        weak = deepcopy(valid_state)
        weak["results"][0]["step_results"][0]["assertions"][0]["actual"] = "仅确认收藏入口存在"
        write_json(state_path, weak)
        assert any("不能作为行为 PASS" in error for error in validate(plan_path, state_path, final=True))

        unexpected = deepcopy(valid_state)
        unexpected["anomalies"] = [
            {
                "id": "ANOM-001",
                "case_id": "TC-001",
                "type": "CONSOLE_ERROR",
                "status": "ENVIRONMENT",
                "summary": "页面出现未预期错误日志",
                "actual": "Error: unexpected",
                "expected_context": "本用例不应出现错误日志",
                "classification_reason": "测试环境服务短暂不可用",
                "evidence": ["evidence/dom/TC-001.json"],
            }
        ]
        unexpected["results"][0]["observability"]["observed_anomaly_ids"] = ["ANOM-001"]
        sentinel_path = run_dir / unexpected["results"][0]["observability"]["sentinel_receipt"]
        sentinel = json.loads(sentinel_path.read_text(encoding="utf-8"))
        sentinel["anomaly_ids"] = ["ANOM-001"]
        write_json(sentinel_path, sentinel)
        write_json(state_path, unexpected)
        assert any("PASS 存在未解释异常" in error for error in validate(plan_path, state_path, final=True))
        sentinel["anomaly_ids"] = []
        write_json(sentinel_path, sentinel)

        silent_recovery = deepcopy(valid_state)
        silent_recovery["results"][0]["observability"]["unplanned_recovery_actions"] = ["刷新页面以恢复状态"]
        write_json(state_path, silent_recovery)
        assert any("静默恢复" in error for error in validate(plan_path, state_path, final=True))

        fake_receipt = deepcopy(valid_state)
        fake_path = run_dir / "evidence/receipts/fake.json"
        fake_path.write_text('{"kind":"playwright_action"}', encoding="utf-8")
        fake_receipt["results"][0]["performed_actions"][0]["execution_receipt"] = "evidence/receipts/fake.json"
        write_json(state_path, fake_receipt)
        assert any("回执" in error for error in validate(plan_path, state_path, final=True))

        action_receipt_path = run_dir / valid_state["results"][0]["performed_actions"][0]["execution_receipt"]
        action_receipt = json.loads(action_receipt_path.read_text(encoding="utf-8"))
        original_started = action_receipt["started_at"]
        action_receipt["started_at"] = (now - timedelta(hours=1)).isoformat()
        write_json(action_receipt_path, action_receipt)
        write_json(state_path, valid_state)
        assert any("越出批次" in error for error in validate(plan_path, state_path, final=True))
        action_receipt["started_at"] = original_started
        write_json(action_receipt_path, action_receipt)

        duplicate = run_dir / "evidence/receipts/duplicate.json"
        duplicate.write_text(action_receipt_path.read_text(encoding="utf-8"), encoding="utf-8")
        assert any("call_ref 重复" in error for error in validate(plan_path, state_path, final=True))
        duplicate.unlink()

        missing = deepcopy(valid_state)
        missing["results"] = missing["results"][:1]
        write_json(state_path, missing)
        assert any("缺少最终结果" in error for error in validate(plan_path, state_path, final=True))

        partial = deepcopy(missing)
        partial["run"]["status"] = "ABORTED"
        partial["run"]["finished_at"] = now.isoformat()
        partial["execution_outcome"] = "PARTIAL"
        partial["risk_advice"] = "HIGH"
        write_json(state_path, partial)
        partial_markdown, *_ = build_report(plan_path, state_path)
        assert "UNEXECUTED" in partial_markdown.read_text(encoding="utf-8")
        write_json(state_path, valid_state)

        collision = deepcopy(valid_state)
        collision["execution_plan"]["batches"][1]["endpoint_id"] = "browser-a"
        collision["execution_plan"]["batches"][1]["started_at"] = collision["execution_plan"]["batches"][0]["started_at"]
        collision["execution_plan"]["batches"][1]["finished_at"] = collision["execution_plan"]["batches"][0]["finished_at"]
        write_json(state_path, collision)
        assert any("时间重叠" in error for error in validate(plan_path, state_path, final=True))

        flaky_without_recovery = deepcopy(valid_state)
        flaky_without_recovery["results"][0]["stability"] = "FLAKY"
        flaky_without_recovery["results"][0]["attempts"] = 2
        write_json(state_path, flaky_without_recovery)
        assert any("Recovery" in error for error in validate(plan_path, state_path, final=True))

        undecided_plan = deepcopy(current_plan)
        undecided_plan["cases"][1]["execution"] = {
            "contract_status": "NEEDS_DECISION",
            "decision_blocker": "缺少接口口径",
        }
        undecided_path = root / "undecided-plan.json"
        write_json(undecided_path, undecided_plan)
        assert not validate(undecided_path)

        low_defect = {
            "TC-001": {
                "case_id": "TC-001",
                "status": "CONFIRMED_FAILED",
                "defect_severity": "LOW",
            },
            "TC-002": {"case_id": "TC-002", "status": "PASS"},
        }
        assert risk_advice(current_plan, low_defect, []) == "MEDIUM"

        changed_source = source_path.read_text(encoding="utf-8").replace("TC-002", "TC-099")
        source_path.write_text(changed_source, encoding="utf-8")
        assert any("源文件摘要" in error for error in validate(plan_path))
        source_path.write_text(
            "| 用例编号 | 用例标题 | 优先级 | 前置条件 | 测试步骤 | 预期结果 | 测试层级 | 测试数据 |\n"
            "|---|---|---|---|---|---|---|---|\n"
            "| TC-001 | 收藏后刷新仍保留 | P0 | 用户已登录 | 1. 点击收藏；2. 刷新页面 | 刷新后仍显示已收藏 | L0 | 模板=qa-template-001；初始收藏状态=否 |\n"
            "| TC-002 | 收藏后刷新仍保留 | P1 | 用户已登录 | 1. 点击收藏；2. 刷新页面 | 刷新后仍显示已收藏 | L1 | 模板=qa-template-001；初始收藏状态=否 |\n",
            encoding="utf-8",
        )

        script_path = root / "probe.py"
        script_path.write_text("print('{}')\n", encoding="utf-8")
        script_plan = deepcopy(current_plan)
        script_plan["scripts"] = [
            {
                "id": "probe",
                "path": str(script_path),
                "sha256": hashlib.sha256(script_path.read_bytes()).hexdigest(),
                "purpose": "只读探测",
                "operation": "readonly",
                "params": {},
                "timeout_seconds": 5,
            }
        ]
        script_plan_path = root / "script-plan.json"
        write_json(script_plan_path, script_plan)
        assert not validate(script_plan_path)
        script_path.write_text("print('{\"changed\":true}')\n", encoding="utf-8")
        assert any("脚本摘要" in error for error in validate(script_plan_path))

        source = Path(r"D:\code\testcase\AI生图-智能生图提示词模板扩充\test-cases-final.md")
        if source.is_file():
            imported = load_cases(source, "USER_PROVIDED")
            assert len(imported) == 135
            assert len({item["id"] for item in imported}) == 135

    print("contract smoke passed")


if __name__ == "__main__":
    main()
