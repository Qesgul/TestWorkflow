#!/usr/bin/env python3
"""从两个事实源生成 Markdown 与 XLSX 测试报告。"""

import argparse
import json
from collections import Counter
from pathlib import Path

from validate_contract import validate
from merge_shards import benchmark_statuses, code_review_statuses, testability_statuses


def escaped(value: object) -> str:
    return str(value or "").replace("|", r"\|").replace("\n", " ")


def runtime_targets(item: dict) -> str:
    assertions = [f"{target.get('case_id')}/{target.get('assertion_id')}" for target in item.get("target_assertions", [])]
    focuses = [f"{target.get('exploration_id')}:{target.get('focus')}" for target in item.get("target_exploration_focuses", [])]
    return ", ".join(assertions + focuses)


def core_assertion_rows(case: dict, result: dict) -> list[list[str]]:
    planned = {
        assertion["id"]: assertion
        for step in case.get("execution", {}).get("steps", [])
        for assertion in step.get("assertions", [])
        if assertion.get("core") is True
    }
    actual = {
        assertion.get("assertion_id"): assertion
        for step in result.get("step_results", [])
        for assertion in step.get("assertions", [])
    }
    return [
        [
            case["id"],
            assertion_id,
            planned_assertion.get("source_step_id", ""),
            planned_assertion.get("expected", ""),
            actual.get(assertion_id, {}).get("actual", ""),
            actual.get(assertion_id, {}).get("status", ""),
            ", ".join(actual.get(assertion_id, {}).get("evidence", [])),
            actual.get(assertion_id, {}).get("execution_receipt", ""),
        ]
        for assertion_id, planned_assertion in planned.items()
    ]


def report_result(result_by_id: dict[str, dict], case_id: str) -> dict:
    return result_by_id.get(
        case_id,
        {
            "case_id": case_id,
            "status": "UNEXECUTED",
            "stability": "-",
            "attempts": 0,
            "summary": "Run 在该用例前结束，未产生执行结果",
        },
    )


def build_defect_markdown(plan: dict, state: dict) -> str:
    requirement = plan.get("requirement", {})
    defects = state.get("defects", [])
    lines = [
        f"# {requirement.get('name', '需求')} 缺陷报告",
        "",
        f"- Run：`{state.get('run', {}).get('run_id', '')}`",
        f"- 环境：`{requirement.get('environment', '')}`",
        f"- Build：`{requirement.get('build_id', 'unknown')}`",
        f"- 缺陷数：{len(defects)}",
    ]
    static_defects = [
        item
        for item in plan.get("code_review", {}).get("findings", [])
        if item.get("category") == "CODE_DEFECT" and item.get("confidence") == "CONFIRMED"
    ]
    if not defects and not static_defects:
        return "\n".join(lines + ["", "本轮未确认运行时或代码审查缺陷。", ""])
    for defect in defects:
        reproducibility = defect.get("reproducibility", {})
        lines.extend(
            [
                "",
                f"## {defect.get('id')} {defect.get('title')}",
                "",
                f"- 状态/严重度：`{defect.get('status')}` / `{defect.get('severity')}`",
                f"- 失败签名：`{defect.get('failure_signature')}`",
                f"- 模块/场景：{defect.get('module')} / {defect.get('scenario')}",
                f"- 页面：{defect.get('page_url')}",
                f"- 账号态/Endpoint：{defect.get('session_profile')} / {defect.get('endpoint_id')}",
                f"- 首次用例/关联用例：{defect.get('first_case_id')} / {', '.join(defect.get('related_case_ids', []))}",
                f"- 来源：{defect.get('source')}；CR：{defect.get('source_code_review_id') or '-'}；发现时间：{defect.get('discovered_at')}",
                f"- 复现率：{reproducibility.get('reproduced', 0)}/{reproducibility.get('attempts', 0)}",
                f"- 影响范围：{defect.get('impact_scope')}；存在替代路径：{'是' if defect.get('workaround_available') else '否'}",
                "",
                "### 前置条件",
                "",
                str(defect.get("preconditions", "")),
                "",
                "### 复现步骤",
                "",
            ]
        )
        lines.extend(f"{index}. {step}" for index, step in enumerate(defect.get("reproduction_steps", []), 1))
        lines.extend(
            [
                "",
                "### 实际结果",
                "",
                str(defect.get("actual", "")),
                "",
                "### 预期结果",
                "",
                str(defect.get("expected", "")),
                "",
                "### 证据",
                "",
            ]
        )
        lines.extend(f"- {item}" for item in defect.get("evidence", []))
    if static_defects:
        lines.extend(["", "## 代码审查确认缺陷", ""])
        for item in static_defects:
            lines.extend(
                [
                    f"### {item.get('id')} {item.get('title')}",
                    f"- 严重度/位置：`{item.get('severity')}` / {item.get('location')}",
                    f"- 机制：{item.get('mechanism')}",
                    f"- 触发条件：{item.get('trigger')}",
                    f"- 建议：{item.get('recommendation')}",
                ]
            )
    return "\n".join(lines) + "\n"


def build_defect_xlsx(path: Path, plan: dict, state: dict) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    requirement = plan.get("requirement", {})
    workbook = Workbook()
    defects_sheet = workbook.active
    defects_sheet.title = "缺陷列表"
    defects_sheet.append(
        [
            "编号", "失败签名", "标题", "状态", "严重度", "模块", "场景", "环境", "Build", "页面", "账号态", "Endpoint",
            "前置条件", "实际结果", "预期结果", "复现率", "影响范围", "替代路径", "来源", "CR发现", "首次用例",
            "关联用例", "发现时间", "风险因素", "证据",
        ]
    )
    steps_sheet = workbook.create_sheet("复现步骤")
    steps_sheet.append(["缺陷编号", "序号", "步骤"])
    code_sheet = workbook.create_sheet("代码审查确认缺陷")
    code_sheet.append(["编号", "标题", "严重度", "位置", "机制", "触发条件", "建议"])
    for defect in state.get("defects", []):
        reproducibility = defect.get("reproducibility", {})
        defects_sheet.append(
            [
                defect.get("id", ""), defect.get("failure_signature", ""), defect.get("title", ""), defect.get("status", ""), defect.get("severity", ""),
                defect.get("module", ""), defect.get("scenario", ""), requirement.get("environment", ""),
                requirement.get("build_id", "unknown"), defect.get("page_url", ""), defect.get("session_profile", ""),
                defect.get("endpoint_id", ""), defect.get("preconditions", ""), defect.get("actual", ""),
                defect.get("expected", ""), f"{reproducibility.get('reproduced', 0)}/{reproducibility.get('attempts', 0)}",
                defect.get("impact_scope", ""), "是" if defect.get("workaround_available") else "否", defect.get("source", ""),
                defect.get("source_code_review_id", ""), defect.get("first_case_id", ""),
                ", ".join(defect.get("related_case_ids", [])), defect.get("discovered_at", ""),
                ", ".join(defect.get("risk_factors", [])), ", ".join(defect.get("evidence", [])),
            ]
        )
        for index, step in enumerate(defect.get("reproduction_steps", []), 1):
            steps_sheet.append([defect.get("id", ""), index, step])
    for item in plan.get("code_review", {}).get("findings", []):
        if item.get("category") == "CODE_DEFECT" and item.get("confidence") == "CONFIRMED":
            code_sheet.append(
                [
                    item.get("id", ""), item.get("title", ""), item.get("severity", ""), item.get("location", ""),
                    item.get("mechanism", ""), item.get("trigger", ""), item.get("recommendation", ""),
                ]
            )
    for sheet in workbook.worksheets:
        sheet.freeze_panes = "A2"
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for column in sheet.columns:
            letter = column[0].column_letter
            sheet.column_dimensions[letter].width = min(60, max(12, max(len(str(cell.value or "")) for cell in column) + 2))
    workbook.save(path)


def build_markdown(plan: dict, state: dict) -> str:
    cases = plan["cases"]
    result_by_id = {result["case_id"]: result for result in state["results"]}
    counts = Counter(result.get("status") for result in state["results"])
    missing_result_count = len([case for case in cases if case["id"] not in result_by_id])
    exploration = state.get("exploration", {}).get("results", [])
    benchmarks = benchmark_statuses(plan, result_by_id, exploration)
    lines = [
        f"# {plan['requirement']['name']} 测试报告",
        "",
        "## 结论",
        "",
        f"- 执行完整度：`{state['execution_outcome']}`",
        f"- 发布风险建议：`{state['risk_advice']}`",
        f"- Run：`{state['run']['run_id']}`",
        f"- 环境模式：`{state['environment']['execution_mode']}`",
        "",
        "发布风险仅供决策参考，不代替人工发布决定。",
        "",
        "## 执行统计",
        "",
        "| 状态 | 数量 |",
        "|---|---:|",
    ]
    for status in (
        "PASS",
        "CONFIRMED_FAILED",
        "BLOCKED_BY_BUG",
        "BLOCKED",
        "AUTOMATION_ERROR",
        "NOT_RUN",
        "NEEDS_DECISION",
    ):
        lines.append(f"| {status} | {counts[status]} |")
    lines.append(f"| UNEXECUTED | {missing_result_count} |")
    lines.append(f"| 异常事实 | {len(state.get('anomalies', []))} |")
    lines.append(f"| 正式缺陷 | {len(state.get('defects', []))} |")

    design = plan.get("test_design", {})
    level_counts = Counter(case.get("test_level", "") for case in cases)
    route_counts = Counter(case.get("execution", {}).get("route", "") for case in cases)
    coverage = design.get("coverage", [])
    matrices = design.get("matrices", [])
    lines.extend(
        [
            "",
            "## 设计覆盖",
            "",
            f"- 设计状态：`{design.get('status', '')}`；覆盖项：{len(coverage)}；待确认项：{sum(item.get('status') == 'NEEDS_DECISION' for item in coverage)}；矩阵：{len(matrices)}。",
            "",
            "| 测试层级 | 用例数 | 执行路由 | 用例数 |",
            "|---|---:|---|---:|",
        ]
    )
    for level, route in zip(("L0", "L1", "L2"), ("BROWSER", "API", "DATA")):
        lines.append(f"| {level} | {level_counts[level]} | {route} | {route_counts[route]} |")
    lines.append(f"| - | - | HYBRID/MANUAL/SPECIAL_TOOL | {route_counts['HYBRID'] + route_counts['MANUAL'] + route_counts['SPECIAL_TOOL']} |")

    lines.extend(
        [
            "",
            "## 用例结果",
            "",
            "| 用例 | 层级 | 优先级 | 路由 | 状态 | 稳定性 | 尝试 | 摘要 |",
            "|---|---|---|---|---|---|---:|---|",
        ]
    )
    for case in cases:
        result = report_result(result_by_id, case["id"])
        lines.append(
            f"| {case['id']} {escaped(case['title'])} | {case.get('test_level', '')} | {case['priority']} | {case.get('execution', {}).get('route', '')} | "
            f"{result['status']} | {result.get('stability', 'STABLE')} | "
            f"{result.get('attempts', 0)} | {escaped(result.get('summary'))} |"
        )

    lines.extend(
        [
            "",
            "## 核心断言追溯",
            "",
            "| 用例 | 断言 | 来源步骤 | Expected | Actual | 结果 | 证据 | 执行回执 |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    for case in cases:
        result = result_by_id.get(case["id"])
        for row in core_assertion_rows(case, result) if result else []:
            lines.append("| " + " | ".join(escaped(value) for value in row) + " |")

    lines.extend(
        [
            "",
            "## 缺陷与阻塞",
            "",
            "| 用例 | 状态 | Issue/Bug | 严重度 | 影响范围/原因 | 证据来源 |",
            "|---|---|---|---|---|---|",
        ]
    )
    problem_results = [
        result
        for result in state["results"]
        if result.get("status") in {
            "CONFIRMED_FAILED",
            "BLOCKED_BY_BUG",
            "BLOCKED",
            "AUTOMATION_ERROR",
            "NOT_RUN",
            "NEEDS_DECISION",
        }
    ]
    if problem_results:
        for result in problem_results:
            refs = result.get("blocker_evidence", [])
            lines.append(
                "| "
                + " | ".join(
                    escaped(value)
                    for value in (
                        result["case_id"],
                        result["status"],
                        result.get("issue_id") or result.get("blocked_by_bug_id") or "",
                        result.get("defect_severity", ""),
                        result.get("impact_scope")
                        or result.get("decision_blocker")
                        or result.get("disposition_reason", ""),
                        ", ".join(refs),
                    )
                )
                + " |"
            )
    else:
        lines.append("| - | - | - | - | 本轮无缺陷或阻塞 | - |")

    lines.extend(
        [
            "",
            "## 异常观察",
            "",
            "| ID | 用例 | 类型 | 分类 | 现象 | 证据 |",
            "|---|---|---|---|---|---|",
        ]
    )
    if state.get("anomalies"):
        for item in state["anomalies"]:
            lines.append(
                f"| {escaped(item.get('id'))} | {escaped(item.get('case_id'))} | {escaped(item.get('type'))} | "
                f"{escaped(item.get('status'))} | {escaped(item.get('summary'))} | "
                f"{escaped(', '.join(item.get('evidence', [])))} |"
            )
    else:
        lines.append("| - | - | - | - | 本轮未观察到未预期信号 | - |")

    lines.extend(
        [
            "",
            "## 正式缺陷",
            "",
            "详细内容见 `defect-report.md` 与 `defect-report.xlsx`。",
            "",
            "| ID | 来源 | 首次用例 | 严重度 | 标题 | 实际/预期 | 复现 | 证据 |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    if state.get("defects"):
        for item in state["defects"]:
            lines.append(
                f"| {escaped(item.get('id'))} | {escaped(item.get('source'))} | {escaped(item.get('first_case_id'))} | "
                f"{escaped(item.get('severity'))} | {escaped(item.get('title'))} | "
                f"{escaped(item.get('actual'))} / {escaped(item.get('expected'))} | "
                f"{escaped(' → '.join(item.get('reproduction_steps', [])))} | {escaped(', '.join(item.get('evidence', [])))} |"
            )
    else:
        lines.append("| - | - | - | - | 本轮未确认产品缺陷 | - | - | - |")

    lines.extend(
        [
            "",
            "## 模块级探索",
            "",
            "| 任务 | 模块 | 状态 | 摘要 | 异常 | 缺陷 |",
            "|---|---|---|---|---|---|",
        ]
    )
    charter_by_id = {item.get("id"): item for item in plan.get("exploration_charters", [])}
    if exploration:
        for item in exploration:
            charter = charter_by_id.get(item.get("charter_id"), {})
            lines.append(
                f"| {escaped(item.get('charter_id'))} | {escaped(charter.get('module'))} | {escaped(item.get('status'))} | "
                f"{escaped(item.get('summary'))} | {escaped(', '.join(item.get('observed_anomaly_ids', [])))} | "
                f"{escaped(', '.join(item.get('defect_ids', [])))} |"
            )
    else:
        lines.append("| - | - | - | 本轮未配置模块探索 | - | - |")

    lines.extend(
        [
            "",
            "## 历史缺陷基准集",
            "",
            "| 基准 | 知识来源 | 风险 | 必查项 | 目标 | 结果 |",
            "|---|---|---|---|---|---|",
        ]
    )
    if plan.get("historical_benchmarks"):
        for item in plan["historical_benchmarks"]:
            lines.append(
                f"| {escaped(item.get('id'))} | {escaped(item.get('knowledge_ref'))} | {escaped(item.get('risk'))} | "
                f"{escaped(item.get('check'))} | {escaped(runtime_targets(item))} | "
                f"{escaped(benchmarks.get(item.get('id')))} |"
            )
    else:
        lines.append("| - | - | - | 本轮未命中已验证历史缺陷基准 | - | - |")

    review = plan.get("code_review", {})
    review_statuses = code_review_statuses(plan, result_by_id, exploration, state.get("defects", []))
    lines.extend(
        [
            "",
            "## 代码审查风险验证",
            "",
            f"代码审查状态：`{review.get('status', 'NOT_APPLICABLE')}`",
            "",
            "| 发现 | 严重度 | 类别 | 处置 | 运行时目标 | 验证结果 |",
            "|---|---|---|---|---|---|",
        ]
    )
    if review.get("findings"):
        for item in review["findings"]:
            lines.append(
                f"| {escaped(item.get('id'))} {escaped(item.get('title'))} | {escaped(item.get('severity'))} | "
                f"{escaped(item.get('category'))} | {escaped(item.get('disposition'))} | "
                f"{escaped(runtime_targets(item))} | {escaped(review_statuses.get(item.get('id')))} |"
            )
    else:
        lines.append("| - | - | - | - | - | 本轮无代码审查风险映射 |")

    testability_status = testability_statuses(plan, result_by_id, state.get("exploration", {}).get("results", []))
    lines.extend(
        [
            "",
            "## 可测性验证",
            "",
            f"可测性状态：`{review.get('testability', {}).get('status', 'NOT_APPLICABLE')}`",
            "",
            "| 项目 | 类型 | 测试影响 | 验证路由 | 计划状态 | 运行时结果 | 阻塞原因 |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    items = review.get("testability", {}).get("manifest", [])
    for item in items:
        lines.append(
            f"| {escaped(item.get('name'))} | {escaped(item.get('kind'))} | {escaped(item.get('test_implication'))} | "
            f"{escaped(item.get('verification_route'))} | {escaped(item.get('status'))} | "
            f"{escaped(testability_status.get(item.get('id')))} | {escaped(item.get('blocking_reason'))} |"
        )
    if not items:
        lines.append("| - | - | - | - | - | 本轮无可测性清单 | - |")

    lines.extend(
        [
            "",
            "## Recovery",
            "",
            "| 用例 | 错误分类 | 补救动作 | 重建 Session | 重试结果 |",
            "|---|---|---|---|---|",
        ]
    )
    entries = state.get("recovery", {}).get("entries", [])
    if entries:
        for entry in entries:
            lines.append(
                "| "
                + " | ".join(
                    escaped(value)
                    for value in (
                        entry["case_id"],
                        entry["error_class"],
                        ", ".join(entry.get("remedy_actions", [])),
                        entry.get("session_rebuilt"),
                        entry.get("result_status"),
                    )
                )
                + " |"
            )
    else:
        lines.append("| - | - | 本轮无需 Recovery | - | - |")

    lines.extend(
        [
            "",
            "## 主控干预与重派",
            "",
            "| ID | 批次 | 问题 | 处置 | 结果 | 证据 |",
            "|---|---|---|---|---|---|",
        ]
    )
    interventions = state.get("orchestration", {}).get("interventions", [])
    if interventions:
        for item in interventions:
            lines.append(
                f"| {escaped(item.get('id'))} | {escaped(item.get('batch_id'))} | "
                f"{escaped(item.get('problem_type'))}: {escaped(item.get('detail'))} | "
                f"{escaped(item.get('action'))} | {escaped(item.get('outcome'))} | "
                f"{escaped(', '.join(item.get('evidence', [])))} |"
            )
    else:
        lines.append("| - | - | 本轮无主控干预 | - | - | - |")

    lines.extend(["", "## 测试数据清理", "", "| 数据 | 结果 | 说明 |", "|---|---|---|"])
    registry = state.get("data_registry", {})
    names = {item.get("id"): item.get("name", "") for item in registry.get("items", [])}
    cleanup = registry.get("cleanup", [])
    if cleanup:
        for entry in cleanup:
            lines.append(f"| {escaped(names.get(entry.get('data_id'), entry.get('data_id')))} | {escaped(entry.get('status'))} | {escaped(entry.get('detail'))} |")
    else:
        lines.append("| - | - | 本轮未登记需清理的测试数据 |")

    lines.extend(
        [
            "",
            "## 实现盲区洞察",
            "",
            "| ID | 类型 | 风险 | 标题 | 证据/实现引用 | 建议 |",
            "|---|---|---|---|---|---|",
        ]
    )
    if state.get("insights"):
        for insight in state["insights"]:
            refs = insight.get("runtime_evidence", []) + insight.get("implementation_refs", [])
            lines.append(
                f"| {insight['id']} | {insight['type']} | {insight['risk']} | "
                f"{escaped(insight['title'])} | {escaped(', '.join(refs))} | "
                f"{escaped(insight['recommendation'])} |"
            )
    else:
        lines.append("| - | - | - | 本轮未发现新增盲区洞察 | - | - |")

    lines.extend(["", "## Endpoint 与批次", "", "| 批次 | Lane | Endpoint | 用例数 |", "|---|---|---|---:|"])
    for batch in state.get("execution_plan", {}).get("batches", []):
        lines.append(
            f"| {batch['batch_id']} | {batch['lane_id']} | {batch['endpoint_id']} | "
            f"{len(batch['case_ids'])} |"
        )
    return "\n".join(lines) + "\n"


def build_xlsx(path: Path, plan: dict, state: dict) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    result_by_id = {result["case_id"]: result for result in state["results"]}
    workbook = Workbook()
    cases_sheet = workbook.active
    cases_sheet.title = "用例结果"
    cases_sheet.append(["用例编号", "标题", "层级", "优先级", "执行路由", "状态", "稳定性", "尝试次数", "摘要"])
    for case in plan["cases"]:
        result = report_result(result_by_id, case["id"])
        cases_sheet.append(
            [
                case["id"],
                case["title"],
                case.get("test_level", ""),
                case["priority"],
                case.get("execution", {}).get("route", ""),
                result["status"],
                result.get("stability", "STABLE"),
                result.get("attempts", 0),
                result.get("summary", ""),
            ]
        )

    design_sheet = workbook.create_sheet("设计覆盖")
    design_sheet.append(["类型", "编号", "状态/策略", "来源", "关联用例", "说明"])
    design = plan.get("test_design", {})
    for item in design.get("basis", []):
        design_sheet.append(["依据", item.get("id", ""), item.get("role", ""), item.get("path", ""), "", ""])
    for item in design.get("coverage", []):
        design_sheet.append(
            ["覆盖", item.get("id", ""), item.get("status", ""), item.get("source_ref", ""), ", ".join(item.get("case_ids", [])), item.get("decision_blocker", "")]
        )
    for item in design.get("matrices", []):
        design_sheet.append(
            ["矩阵", item.get("id", ""), item.get("strategy", ""), item.get("source_ref", ""), ", ".join(item.get("case_ids", [])), item.get("uncovered_reason", "")]
        )
    for item in design.get("baselines", []):
        design_sheet.append(["基线", item.get("id", ""), item.get("status", ""), item.get("source_ref", ""), "", ""])

    assertions_sheet = workbook.create_sheet("核心断言")
    assertions_sheet.append(
        ["用例编号", "断言编号", "来源步骤", "Expected", "Actual", "结果", "证据", "执行回执"]
    )
    for case in plan["cases"]:
        result = result_by_id.get(case["id"])
        for row in core_assertion_rows(case, result) if result else []:
            assertions_sheet.append(row)

    problems_sheet = workbook.create_sheet("缺陷与阻塞")
    problems_sheet.append(
        ["用例编号", "状态", "Issue/Bug", "严重度", "影响范围", "处置原因", "阻塞证据"]
    )
    for result in state["results"]:
        if result.get("status") == "PASS":
            continue
        problems_sheet.append(
            [
                result["case_id"],
                result["status"],
                result.get("issue_id") or result.get("blocked_by_bug_id") or "",
                result.get("defect_severity", ""),
                result.get("impact_scope", ""),
                result.get("decision_blocker") or result.get("disposition_reason", ""),
                ", ".join(result.get("blocker_evidence", [])),
            ]
        )

    exploration_sheet = workbook.create_sheet("模块级探索")
    exploration_sheet.append(["任务编号", "模块", "状态", "摘要", "异常", "缺陷", "动作回执"])
    charter_by_id = {item.get("id"): item for item in plan.get("exploration_charters", [])}
    for item in state.get("exploration", {}).get("results", []):
        charter = charter_by_id.get(item.get("charter_id"), {})
        exploration_sheet.append(
            [
                item.get("charter_id", ""), charter.get("module", ""), item.get("status", ""), item.get("summary", ""),
                ", ".join(item.get("observed_anomaly_ids", [])), ", ".join(item.get("defect_ids", [])),
                ", ".join(item.get("action_receipts", [])),
            ]
        )

    benchmark_sheet = workbook.create_sheet("历史缺陷基准")
    benchmark_sheet.append(["编号", "知识来源", "风险", "必查项", "目标", "结果"])
    benchmarks = benchmark_statuses(plan, result_by_id, state.get("exploration", {}).get("results", []))
    for item in plan.get("historical_benchmarks", []):
        benchmark_sheet.append(
            [
                item.get("id", ""), item.get("knowledge_ref", ""), item.get("risk", ""), item.get("check", ""),
                runtime_targets(item),
                benchmarks.get(item.get("id"), ""),
            ]
        )

    code_review_sheet = workbook.create_sheet("代码审查风险")
    code_review_sheet.append(["编号", "标题", "严重度", "类别", "处置", "运行时目标", "验证结果"])
    review_statuses = code_review_statuses(
        plan, result_by_id, state.get("exploration", {}).get("results", []), state.get("defects", [])
    )
    for item in plan.get("code_review", {}).get("findings", []):
        code_review_sheet.append(
            [
                item.get("id", ""), item.get("title", ""), item.get("severity", ""), item.get("category", ""),
                item.get("disposition", ""),
                runtime_targets(item),
                review_statuses.get(item.get("id"), ""),
            ]
        )
    testability_sheet = workbook.create_sheet("可测性验证")
    testability_sheet.append(["编号", "类型", "名称", "测试影响", "验证路由", "计划状态", "运行时结果", "阻塞原因"])
    testability_status = testability_statuses(plan, result_by_id, state.get("exploration", {}).get("results", []))
    for item in plan.get("code_review", {}).get("testability", {}).get("manifest", []):
        testability_sheet.append([
            item.get("id", ""), item.get("kind", ""), item.get("name", ""), item.get("test_implication", ""),
            item.get("verification_route", ""), item.get("status", ""), testability_status.get(item.get("id"), ""), item.get("blocking_reason", ""),
        ])

    anomalies_sheet = workbook.create_sheet("异常观察")
    anomalies_sheet.append(["编号", "用例编号", "类型", "状态", "现象", "实际", "分类原因", "证据"])
    for item in state.get("anomalies", []):
        anomalies_sheet.append(
            [
                item.get("id", ""), item.get("case_id", ""), item.get("type", ""), item.get("status", ""),
                item.get("summary", ""), item.get("actual", ""), item.get("classification_reason", ""),
                ", ".join(item.get("evidence", [])),
            ]
        )

    defects_sheet = workbook.create_sheet("正式缺陷")
    defects_sheet.append(["编号", "来源", "首次用例", "关联用例", "严重度", "标题", "实际", "预期", "复现步骤", "证据"])
    for item in state.get("defects", []):
        defects_sheet.append(
            [
                item.get("id", ""), item.get("source", ""), item.get("first_case_id", ""),
                ", ".join(item.get("related_case_ids", [])), item.get("severity", ""), item.get("title", ""),
                item.get("actual", ""), item.get("expected", ""), "\n".join(item.get("reproduction_steps", [])),
                ", ".join(item.get("evidence", [])),
            ]
        )

    insights_sheet = workbook.create_sheet("实现盲区洞察")
    insights_sheet.append(["编号", "类型", "风险", "标题", "说明", "建议"])
    for insight in state.get("insights", []):
        insights_sheet.append(
            [
                insight["id"],
                insight["type"],
                insight["risk"],
                insight["title"],
                insight["description"],
                insight["recommendation"],
            ]
        )

    recovery_sheet = workbook.create_sheet("Recovery")
    recovery_sheet.append(
        ["用例编号", "错误分类", "原始尝试", "重试尝试", "补救动作", "重建Session", "重试结果"]
    )
    for entry in state.get("recovery", {}).get("entries", []):
        recovery_sheet.append(
            [
                entry["case_id"],
                entry["error_class"],
                entry["original_attempt"],
                entry["retry_attempt"],
                ", ".join(entry.get("remedy_actions", [])),
                entry["session_rebuilt"],
                entry["result_status"],
            ]
        )

    orchestration_sheet = workbook.create_sheet("主控干预")
    orchestration_sheet.append(["编号", "批次", "问题类型", "现场说明", "处置动作", "结果", "证据", "记录时间"])
    for item in state.get("orchestration", {}).get("interventions", []):
        orchestration_sheet.append(
            [
                item.get("id", ""), item.get("batch_id", ""), item.get("problem_type", ""), item.get("detail", ""),
                item.get("action", ""), item.get("outcome", ""), ", ".join(item.get("evidence", [])),
                item.get("recorded_at", ""),
            ]
        )

    for sheet in workbook.worksheets:
        sheet.freeze_panes = "A2"
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for column in sheet.columns:
            letter = column[0].column_letter
            sheet.column_dimensions[letter].width = min(
                60,
                max(12, max(len(str(cell.value or "")) for cell in column) + 2),
            )
    workbook.save(path)


def build_report(plan_path: Path, state_path: Path) -> tuple[Path, Path, Path, Path]:
    state = json.loads(state_path.read_text(encoding="utf-8"))
    partial = state.get("run", {}).get("status") in {"ABORTED", "BUILD_CHANGED"}
    errors = validate(plan_path, state_path, final=not partial)
    if errors:
        label = "部分执行契约校验" if partial else "最终契约校验"
        raise ValueError(label + "失败:\n- " + "\n- ".join(errors))
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    markdown_path = state_path.parent / "test-report.md"
    xlsx_path = state_path.parent / "test-report.xlsx"
    defect_markdown_path = state_path.parent / "defect-report.md"
    defect_xlsx_path = state_path.parent / "defect-report.xlsx"
    markdown_path.write_text(build_markdown(plan, state), encoding="utf-8")
    build_xlsx(xlsx_path, plan, state)
    defect_markdown_path.write_text(build_defect_markdown(plan, state), encoding="utf-8")
    build_defect_xlsx(defect_xlsx_path, plan, state)
    return markdown_path, xlsx_path, defect_markdown_path, defect_xlsx_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--run-state", required=True)
    args = parser.parse_args()
    try:
        outputs = build_report(Path(args.plan).resolve(), Path(args.run_state).resolve())
    except ValueError as exc:
        print(exc)
        return 1
    print(json.dumps({"status": "GENERATED", "reports": [str(path) for path in outputs]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
