#!/usr/bin/env python3
"""从 release-plan.json 的 code_review 事实生成独立 CR 报告。"""

import argparse
import json
from pathlib import Path

from validation_plan import validate_code_review


def escaped(value: object) -> str:
    return str(value or "").replace("|", r"\|").replace("\n", " ")


def basis_summary(documents: list[dict]) -> str:
    return ", ".join(f"{item.get('role', '')}: {item.get('path', '')}" for item in documents)


def assertion_targets(item: dict) -> str:
    return ", ".join(f"{target.get('case_id')}/{target.get('assertion_id')}" for target in item.get("target_assertions", []))


def exploration_targets(item: dict) -> str:
    return ", ".join(f"{target.get('exploration_id')}:{target.get('focus')}" for target in item.get("target_exploration_focuses", []))


def quality_summary(item: dict) -> str:
    return "; ".join(item.get("evidence", []) or [item.get("reason", "")])


def build_markdown(plan: dict) -> str:
    review = plan["code_review"]
    lines = [
        f"# {plan.get('requirement', {}).get('name', '需求')} 代码审查报告",
        "",
        "## 审查结论",
        "",
        f"- 状态：`{review['status']}`",
        f"- 触发原因：{review.get('trigger_reason', '')}",
        f"- 评审依据：{basis_summary(review.get('basis_documents', [])) or '-'}",
    ]
    if review["status"] == "BLOCKED":
        lines.append(f"- 阻塞原因：{review.get('blocker', '')}")
    lines.extend(["", "## 代码范围", "", "| 仓库 | Base | Head | Commit 区间 | 变更文件 | 未提交变更 |", "|---|---|---|---|---:|---|"])
    for repository in review.get("repositories", []):
        lines.append(
            f"| {escaped(repository.get('id'))} | {escaped(repository.get('base_ref'))} | "
            f"{escaped(repository.get('head_ref'))} | {escaped(repository.get('base_commit'))[:8]}..."
            f"{escaped(repository.get('head_commit'))[:8]} | {len(repository.get('changed_files', []))} | "
            f"{'是' if repository.get('dirty_worktree') else '否'} |"
        )
    if not review.get("repositories"):
        lines.append("| - | - | - | - | 0 | - |")

    lines.extend(["", "## 自拟审查检查项", "", "| 编号 | 模块 | 维度 | 前置/触发 | 期望 | 来源 |", "|---|---|---|---|---|---|"])
    for check in review.get("checks", []):
        lines.append(
            f"| {escaped(check.get('id'))} | {escaped(check.get('module'))} | {escaped(check.get('dimension'))} | "
            f"{escaped(check.get('precondition'))} | {escaped(check.get('expected'))} | "
            f"{escaped(', '.join(check.get('source_refs', [])))} |"
        )
    if not review.get("checks"):
        lines.append("| - | - | - | - | - | - |")

    lines.extend(
        [
            "",
            "## 审查发现",
            "",
            "| 编号 | 严重度 | 类别 | 置信度 | 标题 | 位置 | 机制/证据 | 触发条件 | 建议 | 处置 |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
    )
    for finding in review.get("findings", []):
        lines.append(
            f"| {escaped(finding.get('id'))} | {escaped(finding.get('severity'))} | {escaped(finding.get('category'))} | "
            f"{escaped(finding.get('confidence'))} | {escaped(finding.get('title'))} | {escaped(finding.get('location'))} | "
            f"{escaped(finding.get('mechanism'))}; {escaped('; '.join(finding.get('evidence', [])))} | "
            f"{escaped(finding.get('trigger'))} | {escaped(finding.get('recommendation'))} | "
            f"{escaped(finding.get('disposition'))} |"
        )
    if not review.get("findings"):
        lines.append("| - | - | - | - | 本轮未发现代码问题 | - | - | - | - | - |")

    lines.extend(["", "## 质量验证", "", "| 编号 | 类型 | 状态 | 范围 | 命令 | 单测有效性 | 证据/原因 | 关联发现 |", "|---|---|---|---|---|---|---|---|"])
    for item in review.get("quality_checks", []):
        lines.append(
            f"| {escaped(item.get('id'))} | {escaped(item.get('kind'))} | {escaped(item.get('status'))} | "
            f"{escaped(item.get('scope'))} | {escaped(item.get('command'))} | {escaped(item.get('effectiveness'))} | "
            f"{escaped(quality_summary(item))} | {escaped(', '.join(item.get('finding_ids', [])))} |"
        )
    if not review.get("quality_checks"):
        lines.append("| - | - | - | 未记录 | - | - | - | - |")

    testability = review.get("testability", {})
    lines.extend(["", "## 可测性清单", "", f"- 状态：`{testability.get('status', '-')}`", "", "| 编号 | 类型 | 名称 | 测试影响 | 验证路由 | 状态 | 用例 | 模块探索 | 阻塞原因 |", "|---|---|---|---|---|---|---|---|---|"])
    for item in testability.get("manifest", []):
        lines.append(
            f"| {escaped(item.get('id'))} | {escaped(item.get('kind'))} | {escaped(item.get('name'))} | "
            f"{escaped(item.get('test_implication'))} | {escaped(item.get('verification_route'))} | {escaped(item.get('status'))} | "
            f"{escaped(assertion_targets(item))} | {escaped(exploration_targets(item))} | {escaped(item.get('blocking_reason'))} |"
        )
    if not testability.get("manifest"):
        lines.append("| - | - | - | - | - | - | - | - | - |")
    if testability.get("gaps"):
        lines.append("\n- 可测性缺口：" + "; ".join(map(str, testability["gaps"])))

    lines.extend(["", "## 后续测试强化", "", "| 发现 | 运行时验证 | 用例 | 模块探索 | 不可测试原因 |", "|---|---|---|---|---|"])
    for finding in review.get("findings", []):
        lines.append(
            f"| {escaped(finding.get('id'))} | {escaped(finding.get('runtime_validation'))} | "
            f"{escaped(assertion_targets(finding))} | "
            f"{escaped(exploration_targets(finding))} | "
            f"{escaped(finding.get('non_testable_reason'))} |"
        )
    if not review.get("findings"):
        lines.append("| - | - | - | - | - |")

    lines.extend(["", "## 待确认与上线协同", "", "| 编号 | 类型 | 问题 | 建议默认处理 | 负责人 |", "|---|---|---|---|---|"])
    for item in review.get("open_questions", []):
        lines.append(
            f"| {escaped(item.get('id'))}/{escaped(item.get('finding_id'))} | {escaped(item.get('type'))} | {escaped(item.get('question'))} | "
            f"{escaped(item.get('recommendation'))} | {escaped(item.get('owner'))} |"
        )
    if not review.get("open_questions"):
        lines.append("| - | - | 本轮无待确认或协同项 | - | - |")
    return "\n".join(lines) + "\n"


def build_xlsx(path: Path, plan: dict) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    review = plan["code_review"]
    workbook = Workbook()
    overview = workbook.active
    overview.title = "概览"
    overview.append(["项目", "状态", "触发原因", "评审依据", "仓库数", "发现数", "质量检查数", "可测性状态"])
    overview.append(
        [
            plan.get("requirement", {}).get("name", ""), review.get("status", ""), review.get("trigger_reason", ""),
            basis_summary(review.get("basis_documents", [])), len(review.get("repositories", [])), len(review.get("findings", [])),
            len(review.get("quality_checks", [])), review.get("testability", {}).get("status", ""),
        ]
    )
    checks = workbook.create_sheet("审查检查项")
    checks.append(["编号", "模块", "维度", "前置/触发", "期望", "来源"])
    for item in review.get("checks", []):
        checks.append(
            [item.get("id", ""), item.get("module", ""), item.get("dimension", ""), item.get("precondition", ""),
             item.get("expected", ""), ", ".join(item.get("source_refs", []))]
        )
    findings = workbook.create_sheet("评审发现")
    findings.append(
        ["编号", "严重度", "类别", "置信度", "仓库", "位置", "标题", "机制", "证据", "触发条件", "建议", "处置", "断言目标", "探索焦点"]
    )
    for item in review.get("findings", []):
        findings.append(
            [
                item.get("id", ""), item.get("severity", ""), item.get("category", ""), item.get("confidence", ""),
                item.get("repository_id", ""), item.get("location", ""), item.get("title", ""), item.get("mechanism", ""),
                "; ".join(item.get("evidence", [])), item.get("trigger", ""), item.get("recommendation", ""),
                item.get("disposition", ""), assertion_targets(item), exploration_targets(item),
            ]
        )
    quality = workbook.create_sheet("质量验证")
    quality.append(["编号", "类型", "状态", "范围", "命令", "单测有效性", "证据/原因", "关联发现"])
    for item in review.get("quality_checks", []):
        quality.append([
            item.get("id", ""), item.get("kind", ""), item.get("status", ""), item.get("scope", ""),
            item.get("command", ""), item.get("effectiveness", ""), quality_summary(item), ", ".join(item.get("finding_ids", [])),
        ])
    testability = workbook.create_sheet("可测性清单")
    testability.append(["编号", "类型", "名称", "来源", "测试影响", "验证路由", "状态", "断言目标", "探索焦点", "阻塞原因"])
    for item in review.get("testability", {}).get("manifest", []):
        testability.append([
            item.get("id", ""), item.get("kind", ""), item.get("name", ""), ", ".join(item.get("source_refs", [])),
            item.get("test_implication", ""), item.get("verification_route", ""), item.get("status", ""),
            assertion_targets(item), exploration_targets(item), item.get("blocking_reason", ""),
        ])
    questions = workbook.create_sheet("待确认清单")
    questions.append(["编号", "关联发现", "类型", "问题", "建议默认处理", "负责人", "确认结论"])
    for item in review.get("open_questions", []):
        questions.append(
            [item.get("id", ""), item.get("finding_id", ""), item.get("type", ""), item.get("question", ""), item.get("recommendation", ""), item.get("owner", ""), ""]
        )
    for sheet in workbook.worksheets:
        sheet.freeze_panes = "A2"
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for column in sheet.columns:
            letter = column[0].column_letter
            sheet.column_dimensions[letter].width = min(60, max(12, max(len(str(cell.value or "")) for cell in column) + 2))
    workbook.save(path)


def build_reports(plan_path: Path, output: Path) -> tuple[Path, Path]:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    errors = validate_code_review(plan)
    if errors:
        raise ValueError("代码审查契约校验失败:\n- " + "\n- ".join(errors))
    output.mkdir(parents=True, exist_ok=True)
    markdown = output / "code-review-report.md"
    xlsx = output / "code-review-findings.xlsx"
    markdown.write_text(build_markdown(plan), encoding="utf-8")
    build_xlsx(xlsx, plan)
    return markdown, xlsx


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--output")
    args = parser.parse_args()
    plan_path = Path(args.plan).resolve()
    try:
        reports = build_reports(plan_path, Path(args.output).resolve() if args.output else plan_path.parent)
    except ValueError as exc:
        print(exc)
        return 1
    print(json.dumps({"status": "GENERATED", "reports": [str(path) for path in reports]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
