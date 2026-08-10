"""release-plan.json 的结构与执行契约校验。"""

import hashlib
import json
import math
from pathlib import Path

from capture_code_scope import capture_scope
from import_cases import case_fingerprint, load_cases
from validation_common import (
    CASE_SOURCES,
    FORBIDDEN_SCRIPT_PARAMS,
    INTERACTIVE,
    load_json,
    parse_time,
    scan_secrets,
)


KNOWLEDGE_INDEX = Path("D:/code/test-knowledge-base/_index.md")
TEST_LEVELS = {"L0", "L1", "L2"}
EXECUTION_ROUTES = {"BROWSER", "API", "DATA", "HYBRID", "MANUAL", "SPECIAL_TOOL"}
DESIGN_COVERAGE_KINDS = {"RULE", "TABLE_ROW", "MATRIX_BRANCH"}
MATRIX_STRATEGIES = {"FULL", "PAIRWISE", "BRANCH", "EQUIVALENCE"}
QUALITY_CHECK_KINDS = {"STATIC", "TYPE", "UNIT"}
QUALITY_CHECK_STATUSES = {"PASSED", "FAILED", "NOT_AVAILABLE", "NOT_RUN"}
UNIT_EFFECTIVENESS = {
    "MUTATION_KILLED", "TARGETED_CHANGE_KILLED", "ASSERTION_REVIEWED", "NOT_APPLICABLE", "UNKNOWN"
}
TESTABILITY_KINDS = {"API", "DATA_CHANGE", "CACHE", "CONFIG", "INTEGRATION", "TEST_DATA"}
TESTABILITY_STATUSES = {"COMPLETE", "PARTIAL", "NOT_APPLICABLE"}
TESTABILITY_ITEM_STATUSES = {"READY", "PENDING", "NOT_APPLICABLE"}


def validate_test_design(plan: dict, case_ids: set[str], errors: list[str]) -> None:
    design = plan.get("test_design")
    if not isinstance(design, dict):
        errors.append("test_design 必须为对象")
        return
    status = design.get("status")
    if status not in {"COMPLETE", "EXTERNAL_FINAL_CASES"}:
        errors.append("test_design.status 非法")
        return
    basis = design.get("basis")
    if not isinstance(basis, list) or not basis:
        errors.append("test_design.basis 至少需要一条依据")
        basis = []
    basis_ids: set[str] = set()
    roles: set[str] = set()
    for index, item in enumerate(basis):
        where = f"test_design.basis[{index}]"
        if not isinstance(item, dict) or not item.get("id") or item.get("id") in basis_ids:
            errors.append(f"{where} id 缺失或重复")
            continue
        basis_ids.add(item["id"])
        role = item.get("role")
        path = Path(str(item.get("path", "")))
        if role not in {"ORIGINAL_PRD", "WORKING_INDEX", "ATTACHMENT", "BASELINE", "CASE_DOCUMENT"}:
            errors.append(f"{where}.role 非法")
        else:
            roles.add(role)
        if not path.is_absolute() or not path.is_file():
            errors.append(f"{where}.path 无效")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != item.get("sha256"):
            errors.append(f"{where} 摘要不一致")
    if status == "COMPLETE" and not {"ORIGINAL_PRD", "WORKING_INDEX"} <= roles:
        errors.append("完整测试设计必须同时登记 ORIGINAL_PRD 与 WORKING_INDEX")

    coverage = design.get("coverage", [])
    if not isinstance(coverage, list):
        errors.append("test_design.coverage 必须为数组")
        coverage = []
    if status == "COMPLETE" and not coverage:
        errors.append("完整测试设计缺少规则/表格覆盖映射")
    coverage_ids: set[str] = set()
    for index, item in enumerate(coverage):
        where = f"test_design.coverage[{index}]"
        if not isinstance(item, dict) or not item.get("id") or item.get("id") in coverage_ids:
            errors.append(f"{where} id 缺失或重复")
            continue
        coverage_ids.add(item["id"])
        if item.get("kind") not in DESIGN_COVERAGE_KINDS or not item.get("source_ref"):
            errors.append(f"{where} 缺少 kind 或 source_ref")
        state = item.get("status")
        mapped_cases = item.get("case_ids", [])
        if state == "COVERED":
            if not isinstance(mapped_cases, list) or not mapped_cases or not set(mapped_cases) <= case_ids:
                errors.append(f"{where} COVERED 必须映射已有用例")
        elif state == "NEEDS_DECISION":
            if not item.get("decision_blocker"):
                errors.append(f"{where} NEEDS_DECISION 缺少 decision_blocker")
        else:
            errors.append(f"{where}.status 非法")

    matrices = design.get("matrices", [])
    if not isinstance(matrices, list):
        errors.append("test_design.matrices 必须为数组")
        matrices = []
    matrix_ids: set[str] = set()
    for index, item in enumerate(matrices):
        where = f"test_design.matrices[{index}]"
        if not isinstance(item, dict) or not item.get("id") or item.get("id") in matrix_ids:
            errors.append(f"{where} id 缺失或重复")
            continue
        matrix_ids.add(item["id"])
        if item.get("strategy") not in MATRIX_STRATEGIES or not item.get("source_ref"):
            errors.append(f"{where} 缺少 strategy 或 source_ref")
        mapped_cases = item.get("case_ids", [])
        if not isinstance(mapped_cases, list) or not mapped_cases or not set(mapped_cases) <= case_ids:
            errors.append(f"{where} 必须映射已有用例")
        if item.get("uncovered") and not item.get("uncovered_reason"):
            errors.append(f"{where} 存在未覆盖组合但未说明原因")

    baselines = design.get("baselines", [])
    if not isinstance(baselines, list):
        errors.append("test_design.baselines 必须为数组")
        return
    for index, item in enumerate(baselines):
        where = f"test_design.baselines[{index}]"
        if not isinstance(item, dict) or not item.get("id") or not item.get("source_ref"):
            errors.append(f"{where} 缺少 id 或 source_ref")
        elif item.get("status") not in {"AVAILABLE", "NEEDS_DECISION", "NOT_APPLICABLE"}:
            errors.append(f"{where}.status 非法")


def assertion_ids_by_case(plan: dict) -> dict[str, set[str]]:
    return {
        case.get("id"): {
            assertion.get("id")
            for step in case.get("execution", {}).get("steps", [])
            if isinstance(step, dict)
            for assertion in step.get("assertions", [])
            if isinstance(assertion, dict) and assertion.get("id")
        }
        for case in plan.get("cases", [])
        if isinstance(case, dict) and case.get("id")
    }


def validate_runtime_targets(
    item: dict,
    where: str,
    assertion_by_case: dict[str, set[str]],
    charters_by_id: dict[str, dict],
    errors: list[str],
) -> tuple[list[dict], list[dict]]:
    assertions = item.get("target_assertions", [])
    focuses = item.get("target_exploration_focuses", [])
    if not isinstance(assertions, list) or not isinstance(focuses, list):
        errors.append(f"{where} 运行时目标必须为数组")
        return [], []
    seen_assertions: set[tuple[str, str]] = set()
    for target in assertions:
        if not isinstance(target, dict):
            errors.append(f"{where}.target_assertions 必须为对象数组")
            continue
        key = (target.get("case_id"), target.get("assertion_id"))
        if not all(key) or key in seen_assertions or key[1] not in assertion_by_case.get(key[0], set()):
            errors.append(f"{where}.target_assertions 引用了未知或重复断言")
            continue
        seen_assertions.add(key)
    seen_focuses: set[tuple[str, str]] = set()
    for target in focuses:
        if not isinstance(target, dict):
            errors.append(f"{where}.target_exploration_focuses 必须为对象数组")
            continue
        key = (target.get("exploration_id"), target.get("focus"))
        if (
            not all(key)
            or key in seen_focuses
            or key[1] not in charters_by_id.get(key[0], {}).get("focuses", [])
        ):
            errors.append(f"{where}.target_exploration_focuses 引用了未知或重复焦点")
            continue
        seen_focuses.add(key)
    return assertions, focuses


def verified_knowledge_ids() -> set[str]:
    if not KNOWLEDGE_INDEX.is_file():
        return set()
    verified: set[str] = set()
    for line in KNOWLEDGE_INDEX.read_text(encoding="utf-8").splitlines():
        columns = [item.strip() for item in line.split("|")]
        if len(columns) >= 5 and columns[1].startswith("KB-") and columns[4].lower() == "verified":
            verified.add(columns[1])
    return verified


def validate_code_review(plan: dict) -> list[str]:
    errors: list[str] = []
    review = plan.get("code_review")
    if not isinstance(review, dict):
        return ["code_review 必须为对象"]
    status = review.get("status")
    if status not in {"NOT_APPLICABLE", "COMPLETED", "BLOCKED"}:
        return ["code_review.status 非法"]
    if not review.get("trigger_reason"):
        errors.append("code_review 缺少 trigger_reason")
    if status == "NOT_APPLICABLE":
        if review.get("repositories") or review.get("findings"):
            errors.append("NOT_APPLICABLE 不得包含仓库或发现")
        return errors
    if status == "BLOCKED":
        if not review.get("blocker") or not review.get("provided_inputs"):
            errors.append("BLOCKED 代码审查缺少 blocker 或 provided_inputs")
        return errors

    basis = review.get("basis_documents")
    if not isinstance(basis, list) or not basis:
        errors.append("COMPLETED 代码审查缺少评审依据")
    else:
        for index, document in enumerate(basis):
            where = f"code_review.basis_documents[{index}]"
            if not isinstance(document, dict):
                errors.append(f"{where} 必须为对象")
                continue
            path = Path(str(document.get("path", "")))
            if not document.get("role") or not path.is_absolute() or not path.is_file():
                errors.append(f"{where} 缺少 role 或文件无效")
            elif hashlib.sha256(path.read_bytes()).hexdigest() != document.get("sha256"):
                errors.append(f"{where} 文件摘要不一致")
    repositories = review.get("repositories")
    if not isinstance(repositories, list) or not repositories:
        errors.append("COMPLETED 代码审查缺少仓库范围")
        repositories = []
    repository_ids: set[str] = set()
    for index, repository in enumerate(repositories):
        where = f"code_review.repositories[{index}]"
        if not isinstance(repository, dict):
            errors.append(f"{where} 必须为对象")
            continue
        repository_id = repository.get("id")
        if not repository_id or repository_id in repository_ids:
            errors.append(f"{where} id 缺失或重复")
            continue
        repository_ids.add(repository_id)
        try:
            current = capture_scope(
                Path(str(repository.get("path", ""))),
                str(repository.get("base_ref", "")),
                str(repository.get("head_ref", "")),
                repository_id,
            )
        except ValueError as exc:
            errors.append(f"{where} 无法复核 Git 范围: {exc}")
            continue
        for field in ("base_commit", "head_commit", "diff_sha256", "changed_files", "dirty_worktree", "dirty_paths"):
            if repository.get(field) != current.get(field):
                errors.append(f"{where}.{field} 与当前分支区间不一致")
        expected_paths = set(current["changed_files"]) | set(current["dirty_paths"])
        file_reviews = repository.get("file_reviews", [])
        reviewed_paths: set[str] = set()
        if not isinstance(file_reviews, list):
            errors.append(f"{where}.file_reviews 必须为数组")
            file_reviews = []
        for item in file_reviews:
            if not isinstance(item, dict) or item.get("path") in reviewed_paths:
                errors.append(f"{where}.file_reviews 存在无效或重复路径")
                continue
            if item.get("status") not in {"REVIEWED", "EXCLUDED"} or not item.get("summary"):
                errors.append(f"{where}.file_reviews 缺少状态或审查结论")
                continue
            if item.get("status") == "EXCLUDED" and not item.get("reason"):
                errors.append(f"{where}.file_reviews 排除项缺少原因")
            reviewed_paths.add(item["path"])
        if reviewed_paths != expected_paths:
            errors.append(f"{where} 变更和未提交文件未被逐项评审或明确排除")

    checks = review.get("checks")
    if not isinstance(checks, list) or not checks:
        errors.append("COMPLETED 代码审查缺少自拟检查项")
        checks = []
    check_ids: set[str] = set()
    for index, check in enumerate(checks):
        where = f"code_review.checks[{index}]"
        check_id = check.get("id") if isinstance(check, dict) else None
        if not check_id or check_id in check_ids:
            errors.append(f"{where} id 缺失或重复")
            continue
        check_ids.add(check_id)
        for field in ("module", "dimension", "precondition", "expected"):
            if not check.get(field):
                errors.append(f"{where} 缺少 {field}")
        if not isinstance(check.get("source_refs"), list) or not check.get("source_refs"):
            errors.append(f"{where} 缺少 source_refs")

    assertion_by_case = assertion_ids_by_case(plan)
    charters_by_id = {
        item.get("id"): item for item in plan.get("exploration_charters", []) if isinstance(item, dict) and item.get("id")
    }
    findings = review.get("findings")
    if not isinstance(findings, list):
        errors.append("code_review.findings 必须为数组")
        findings = []
    finding_ids: set[str] = set()
    for index, finding in enumerate(findings):
        where = f"code_review.findings[{index}]"
        finding_id = finding.get("id") if isinstance(finding, dict) else None
        if not finding_id or finding_id in finding_ids:
            errors.append(f"{where} id 缺失或重复")
            continue
        finding_ids.add(finding_id)
        if finding.get("severity") not in {"BLOCKER", "HIGH", "MEDIUM", "LOW"}:
            errors.append(f"{where}.severity 非法")
        if finding.get("category") not in {
            "CODE_DEFECT", "DATA_QUALITY", "PRODUCT_DECISION", "DEPLOYMENT_DEPENDENCY", "RISK"
        }:
            errors.append(f"{where}.category 非法")
        if finding.get("confidence") not in {"CONFIRMED", "LIKELY", "HYPOTHESIS"}:
            errors.append(f"{where}.confidence 非法")
        if finding.get("disposition") not in {
            "MUST_FIX", "RUNTIME_VALIDATE", "PRODUCT_CONFIRM", "DEPLOYMENT_COORDINATION", "INFORMATIONAL"
        }:
            errors.append(f"{where}.disposition 非法")
        if finding.get("category") == "CODE_DEFECT" and finding.get("confidence") == "CONFIRMED" and finding.get("disposition") != "MUST_FIX":
            errors.append(f"{where} 已确认代码缺陷必须标为 MUST_FIX")
        if finding.get("disposition") == "MUST_FIX" and finding.get("confidence") != "CONFIRMED":
            errors.append(f"{where} MUST_FIX 必须有 CONFIRMED 证据")
        for field in ("title", "location", "mechanism", "trigger", "recommendation"):
            if not finding.get(field):
                errors.append(f"{where} 缺少 {field}")
        if finding.get("repository_id") not in repository_ids:
            errors.append(f"{where}.repository_id 无效")
        if not isinstance(finding.get("evidence"), list) or not finding.get("evidence"):
            errors.append(f"{where} 缺少 evidence")
        target_assertions, target_focuses = validate_runtime_targets(
            finding, where, assertion_by_case, charters_by_id, errors
        )
        runtime_validation = finding.get("runtime_validation")
        if runtime_validation == "REQUIRED" and not (target_assertions or target_focuses):
            errors.append(f"{where} 要求运行时验证但未映射目标")
        elif runtime_validation == "NOT_TESTABLE" and not finding.get("non_testable_reason"):
            errors.append(f"{where} NOT_TESTABLE 缺少原因")
        elif runtime_validation not in {"REQUIRED", "NOT_TESTABLE"}:
            errors.append(f"{where}.runtime_validation 非法")
    questions = review.get("open_questions", [])
    if not isinstance(questions, list):
        errors.append("code_review.open_questions 必须为数组")
        questions = []
    question_ids: set[str] = set()
    question_finding_ids: set[str] = set()
    for index, question in enumerate(questions):
        where = f"code_review.open_questions[{index}]"
        question_id = question.get("id") if isinstance(question, dict) else None
        if not question_id or question_id in question_ids:
            errors.append(f"{where} id 缺失或重复")
            continue
        question_ids.add(question_id)
        if question.get("type") not in {"PRODUCT_CONFIRM", "DEPLOYMENT_COORDINATION"}:
            errors.append(f"{where}.type 非法")
        if question.get("finding_id") not in finding_ids:
            errors.append(f"{where}.finding_id 无效")
        else:
            question_finding_ids.add(question["finding_id"])
        for field in ("question", "recommendation"):
            if not question.get(field):
                errors.append(f"{where} 缺少 {field}")
    required_questions = {
        finding.get("id")
        for finding in findings
        if finding.get("disposition") in {"PRODUCT_CONFIRM", "DEPLOYMENT_COORDINATION"}
    }
    if required_questions - question_finding_ids:
        errors.append(f"代码审查发现缺少待确认/协同项: {sorted(required_questions - question_finding_ids)}")
    quality_checks = review.get("quality_checks")
    if not isinstance(quality_checks, list) or not quality_checks:
        errors.append("COMPLETED 代码审查缺少质量验证记录")
        quality_checks = []
    quality_check_ids: set[str] = set()
    for index, quality_check in enumerate(quality_checks):
        where = f"code_review.quality_checks[{index}]"
        check_id = quality_check.get("id") if isinstance(quality_check, dict) else None
        if not check_id or check_id in quality_check_ids:
            errors.append(f"{where} id 缺失或重复")
            continue
        quality_check_ids.add(check_id)
        if quality_check.get("kind") not in QUALITY_CHECK_KINDS:
            errors.append(f"{where}.kind 非法")
        status = quality_check.get("status")
        if status not in QUALITY_CHECK_STATUSES:
            errors.append(f"{where}.status 非法")
        if not quality_check.get("scope"):
            errors.append(f"{where} 缺少 scope")
        if status in {"PASSED", "FAILED"}:
            if not quality_check.get("command"):
                errors.append(f"{where} 已执行检查缺少 command")
            if not isinstance(quality_check.get("evidence"), list) or not quality_check.get("evidence"):
                errors.append(f"{where} 已执行检查缺少 evidence")
        elif not quality_check.get("reason"):
            errors.append(f"{where} 未执行检查缺少 reason")
        if quality_check.get("kind") == "UNIT":
            if quality_check.get("effectiveness") not in UNIT_EFFECTIVENESS:
                errors.append(f"{where}.effectiveness 非法")
            if status == "PASSED" and quality_check.get("effectiveness") in {"UNKNOWN", "NOT_APPLICABLE"}:
                errors.append(f"{where} 通过的 UNIT 检查缺少有效性结论")
        elif quality_check.get("effectiveness") not in {None, "NOT_APPLICABLE"}:
            errors.append(f"{where} 非 UNIT 检查 effectiveness 必须为 NOT_APPLICABLE")
        finding_refs = quality_check.get("finding_ids", [])
        if not isinstance(finding_refs, list) or not set(finding_refs) <= finding_ids:
            errors.append(f"{where}.finding_ids 引用了未知发现")
        if status == "FAILED" and not finding_refs:
            errors.append(f"{where} 失败检查必须关联 CR finding")
    testability = review.get("testability")
    if not isinstance(testability, dict) or testability.get("status") not in TESTABILITY_STATUSES:
        errors.append("COMPLETED 代码审查缺少合法 testability")
    else:
        manifest = testability.get("manifest", [])
        gaps = testability.get("gaps", [])
        if not isinstance(manifest, list) or not isinstance(gaps, list):
            errors.append("code_review.testability.manifest 与 gaps 必须为数组")
            manifest = []
            gaps = []
        status = testability.get("status")
        if status == "COMPLETE" and not manifest:
            errors.append("COMPLETE testability 至少需要一项可测性事实")
        if status == "PARTIAL" and not gaps:
            errors.append("PARTIAL testability 缺少 gaps")
        if status == "NOT_APPLICABLE" and (manifest or gaps):
            errors.append("NOT_APPLICABLE testability 不得包含 manifest 或 gaps")
        item_ids: set[str] = set()
        for index, item in enumerate(manifest):
            where = f"code_review.testability.manifest[{index}]"
            item_id = item.get("id") if isinstance(item, dict) else None
            if not item_id or item_id in item_ids:
                errors.append(f"{where} id 缺失或重复")
                continue
            item_ids.add(item_id)
            if item.get("kind") not in TESTABILITY_KINDS:
                errors.append(f"{where}.kind 非法")
            if not item.get("name") or not item.get("test_implication"):
                errors.append(f"{where} 缺少 name 或 test_implication")
            if not isinstance(item.get("source_refs"), list) or not item.get("source_refs"):
                errors.append(f"{where} 缺少 source_refs")
            if item.get("verification_route") not in EXECUTION_ROUTES:
                errors.append(f"{where}.verification_route 非法")
            item_status = item.get("status")
            if item_status not in TESTABILITY_ITEM_STATUSES:
                errors.append(f"{where}.status 非法")
            targets, focuses = validate_runtime_targets(item, where, assertion_by_case, charters_by_id, errors)
            if item_status == "READY" and not (targets or focuses):
                errors.append(f"{where} READY 项必须映射运行时目标")
            if item_status == "PENDING" and not item.get("blocking_reason"):
                errors.append(f"{where} PENDING 项缺少 blocking_reason")
    return errors


def validate_plan(plan_path: Path) -> tuple[list[str], dict]:
    errors: list[str] = []
    plan = load_json(plan_path, errors)
    if plan.get("schema_version") != "3.2":
        errors.append("release-plan schema_version 必须为 3.2")

    requirement = plan.get("requirement")
    if not isinstance(requirement, dict):
        errors.append("requirement 必须为对象")
        requirement = {}
    for field in ("name", "environment", "base_url"):
        if not requirement.get(field):
            errors.append(f"requirement 缺少 {field}")

    authorization = plan.get("authorization")
    if not isinstance(authorization, dict) or authorization.get("status") != "APPROVED":
        errors.append("执行准备完成前 authorization.status 必须为 APPROVED")
        authorization = authorization if isinstance(authorization, dict) else {}
    elif not parse_time(authorization.get("approved_at")):
        errors.append("authorization.approved_at 必须为有效时间")
    allowed_mutations = set(authorization.get("allowed_mutations", []))
    scope_exclusions = set(authorization.get("approved_scope_exclusions", []))

    pool = plan.get("worker_pool")
    if not isinstance(pool, dict):
        errors.append("worker_pool 必须为对象")
        pool = {}
    if pool.get("parallel_preference") != "multi_endpoint_first":
        errors.append("worker_pool.parallel_preference 必须为 multi_endpoint_first")
    if pool.get("requested_endpoints", 0) < 2:
        errors.append("默认必须请求至少两个 Playwright MCP endpoint")
    if pool.get("serial_fallback") is not True:
        errors.append("worker_pool.serial_fallback 必须为 true")
    if not 1 <= pool.get("batch_size", 0) <= 20:
        errors.append("worker_pool.batch_size 必须在 1..20")

    manifests = plan.get("source_manifests", [])
    if not isinstance(manifests, list) or not manifests:
        errors.append("source_manifests 至少需要一条源清单")
        manifests = []
    manifest_case_ids: set[str] = set()
    for index, manifest in enumerate(manifests):
        where = f"source_manifests[{index}]"
        if not isinstance(manifest, dict):
            errors.append(f"{where} 必须为对象")
            continue
        source_path = Path(str(manifest.get("source_path", "")))
        case_source = manifest.get("case_source")
        fingerprints = manifest.get("case_fingerprints", {})
        if case_source not in CASE_SOURCES or not source_path.is_absolute() or not source_path.is_file():
            errors.append(f"{where} 来源或源文件无效")
            continue
        if hashlib.sha256(source_path.read_bytes()).hexdigest() != manifest.get("source_sha256"):
            errors.append(f"{where} 源文件摘要不一致")
        try:
            imported = load_cases(source_path, case_source)
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            errors.append(f"{where} 无法重读源用例: {exc}")
            continue
        expected = {case["id"]: case_fingerprint(case) for case in imported}
        if manifest.get("case_count") != len(imported) or fingerprints != expected:
            errors.append(f"{where} 用例数量或指纹不一致")
        overlap = manifest_case_ids & set(expected)
        if overlap:
            errors.append(f"{where} 与其他源清单重复用例: {sorted(overlap)}")
        manifest_case_ids.update(expected)

    scripts = plan.get("scripts", [])
    if not isinstance(scripts, list):
        errors.append("scripts 必须为数组")
        scripts = []
    script_ids: set[str] = set()
    cleanup_refs: list[tuple[str, str]] = []
    for index, script in enumerate(scripts):
        where = f"scripts[{index}]"
        if not isinstance(script, dict):
            errors.append(f"{where} 必须为对象")
            continue
        script_id = script.get("id")
        if not script_id or script_id in script_ids:
            errors.append(f"{where} id 缺失或重复")
            continue
        script_ids.add(script_id)
        for field in ("path", "sha256", "purpose", "operation", "params", "timeout_seconds"):
            if field not in script:
                errors.append(f"{where} 缺少 {field}")
        script_path = Path(str(script.get("path", "")))
        if not script_path.is_absolute() or not script_path.is_file():
            errors.append(f"{where} 鑴氭湰涓嶅瓨鍦")
        elif hashlib.sha256(script_path.read_bytes()).hexdigest() != script.get("sha256"):
            errors.append(f"{where} 脚本摘要不一致")
        if script.get("operation") not in {"readonly", "mutating"}:
            errors.append(f"{where}.operation 非法")
        params = script.get("params", {})
        if not isinstance(params, dict):
            errors.append(f"{where}.params 必须为对象")
        elif FORBIDDEN_SCRIPT_PARAMS & {str(key).lower() for key in params}:
            errors.append(f"{where} 暴露任意 SQL 或自由命令参数")
        if script.get("operation") == "mutating":
            if script.get("requires_confirmation") is not True or script_id not in allowed_mutations:
                errors.append(f"{where} mutating 脚本未获授权")
            if not script.get("cleanup_script"):
                errors.append(f"{where} mutating 鑴氭湰缺少 cleanup_script")
            else:
                cleanup_refs.append((script_id, script["cleanup_script"]))
    for script_id, cleanup_ref in cleanup_refs:
        if cleanup_ref not in script_ids:
            errors.append(f"{script_id} cleanup_script 未登记")

    cases = plan.get("cases", [])
    if not isinstance(cases, list) or not cases:
        errors.append("release-plan 至少需要一条用例")
        cases = []
    case_ids: set[str] = set()
    model_count = 0
    for index, case in enumerate(cases):
        where = f"cases[{index}]"
        if not isinstance(case, dict):
            errors.append(f"{where} 必须为对象")
            continue
        case_id = case.get("id")
        if not case_id or case_id in case_ids:
            errors.append(f"{where} id 缺失或重复? {case_id}")
            continue
        case_ids.add(case_id)
        source = case.get("source")
        if source not in CASE_SOURCES:
            errors.append(f"{case_id} source 非法")
        model_count += source == "MODEL_SUPPLEMENTED"
        if source != "MODEL_SUPPLEMENTED":
            if case_id not in manifest_case_ids:
                errors.append(f"{case_id} 涓嶅湪婧愭竻鍗曚腑")
            elif not any(
                manifest.get("case_fingerprints", {}).get(case_id) == case_fingerprint(case)
                for manifest in manifests
                if isinstance(manifest, dict)
            ):
                errors.append(f"{case_id} 原始字段与源清单不一致")
        for field in ("source_ref", "title", "priority", "steps_text", "expected_text"):
            if not case.get(field):
                errors.append(f"{case_id} 缺少无损字段 {field}")
        if case.get("priority") not in {"P0", "P1", "P2"}:
            errors.append(f"{case_id} priority 非法")
        if case.get("test_level") not in TEST_LEVELS:
            errors.append(f"{case_id} test_level 必须为 L0/L1/L2")
        if not case.get("test_data_text"):
            errors.append(f"{case_id} 缺少具体 test_data_text")
        requirement_ids = case.get("requirement_ids")
        if not isinstance(requirement_ids, list) or not requirement_ids or "REQ-UNMAPPED" in requirement_ids:
            errors.append(f"{case_id} 未映射需求")

        execution = case.get("execution")
        if not isinstance(execution, dict) or execution.get("contract_status") not in {"COMPILED", "NEEDS_DECISION"}:
            errors.append(f"{case_id} 执行契约状态非法")
            continue
        if execution.get("contract_status") == "NEEDS_DECISION":
            if not execution.get("decision_blocker"):
                errors.append(f"{case_id} NEEDS_DECISION 缺少 decision_blocker")
            continue
        if execution.get("route") not in EXECUTION_ROUTES:
            errors.append(f"{case_id}.execution.route 非法")
        elif execution.get("route") != "BROWSER" and not execution.get("route_note"):
            errors.append(f"{case_id}.execution.route_note 缺少路由依据")
        for field in ("session_profile", "execution_lane", "state_phase", "evidence_level"):
            if not execution.get(field):
                errors.append(f"{case_id}.execution 缺少 {field}")
        if INTERACTIVE.search(str(case.get("steps_text", ""))) and execution.get("interactive") is not True:
            errors.append(f"{case_id} 原始步骤包含交互，但 interactive 未设为 true")

        actions = execution.get("required_actions", [])
        if execution.get("interactive") is True and not actions:
            errors.append(f"{case_id} 交互用例缺少 required_actions")
        action_ids: set[str] = set()
        for action in actions if isinstance(actions, list) else []:
            action_id = action.get("id") if isinstance(action, dict) else None
            if not action_id or action_id in action_ids:
                errors.append(f"{case_id} required_actions id 缺失或重复")
                continue
            action_ids.add(action_id)
            if not action.get("type") or not action.get("source_step_id"):
                errors.append(f"{case_id}/{action_id} 缺少 type 鎴?source_step_id")

        steps = execution.get("steps", [])
        if not isinstance(steps, list) or not steps:
            errors.append(f"{case_id} 缺少编译步骤")
            continue
        assertion_ids: set[str] = set()
        core_count = 0
        for step in steps:
            step_id = step.get("id") if isinstance(step, dict) else None
            if not step_id or not step.get("instruction"):
                errors.append(f"{case_id} 存在无 id 或 instruction 的步骤")
                continue
            for action_id in step.get("actions", []):
                if action_id not in action_ids:
                    errors.append(f"{case_id}/{step_id} 引用未知动作 {action_id}")
            python_step = step.get("python")
            if python_step and python_step.get("script_ref") not in script_ids:
                errors.append(f"{case_id}/{step_id} 引用未登记脚本")
            for assertion in step.get("assertions", []):
                assertion_id = assertion.get("id") if isinstance(assertion, dict) else None
                if not assertion_id or assertion_id in assertion_ids:
                    errors.append(f"{case_id} 鏂█ id 缺失或重复")
                    continue
                assertion_ids.add(assertion_id)
                if not assertion.get("type") or not assertion.get("condition") or "expected" not in assertion:
                    errors.append(f"{case_id}/{assertion_id} 鏂█涓嶅畬鏁")
                if not assertion.get("source_step_id"):
                    errors.append(f"{case_id}/{assertion_id} 缺少鏉ユ簮姝ラ")
                eventual = assertion.get("eventual")
                if eventual is not None:
                    if (
                        not isinstance(eventual, dict)
                        or not 1 <= eventual.get("max_wait_seconds", 0) <= 300
                        or not 1 <= eventual.get("poll_seconds", 0) <= eventual.get("max_wait_seconds", 0)
                        or not 1 <= eventual.get("stable_observations", 0) <= 5
                    ):
                        errors.append(f"{case_id}/{assertion_id} eventual 鏂█閰嶇疆非法")
                core_count += assertion.get("core") is True
        if not assertion_ids:
            errors.append(f"{case_id} 没有可验证断言")
        if case.get("priority") in {"P0", "P1"} and core_count == 0:
            errors.append(f"{case_id} P0/P1 缺少鏍稿績鏂█")
        if execution.get("test_data_required") is True and not execution.get("test_data"):
            errors.append(f"{case_id} 需要测试数据但未提供")

    validate_test_design(plan, case_ids, errors)

    non_model_count = len(cases) - model_count
    planned_source_ids = {
        case.get("id")
        for case in cases
        if isinstance(case, dict) and case.get("source") != "MODEL_SUPPLEMENTED"
    }
    if planned_source_ids != manifest_case_ids:
        errors.append("计划中的源用例与 source_manifests 未完整对应")
    if not scope_exclusions <= case_ids:
        errors.append("approved_scope_exclusions 包含未知用例")
    if model_count > math.ceil(non_model_count * 0.2):
        errors.append("模型补充用例超过原用例数的 20%")
    if plan.get("mode") in {"CASES_WITH_EXPLORATION", "STRICT_CASES"} and non_model_count == 0:
        errors.append("当前模式至少需要一条用户或工作流最终用例")

    charters = plan.get("exploration_charters", [])
    if not isinstance(charters, list):
        errors.append("exploration_charters 必须为数组")
        charters = []
    charter_ids: set[str] = set()
    for index, charter in enumerate(charters):
        where = f"exploration_charters[{index}]"
        if not isinstance(charter, dict):
            errors.append(f"{where} 必须为对象")
            continue
        charter_id = charter.get("id")
        if not charter_id or charter_id in charter_ids:
            errors.append(f"{where} id 缺失或重复")
            continue
        charter_ids.add(charter_id)
        for field in ("module", "objective", "session_profile", "state_phase", "evidence_level"):
            if not charter.get(field):
                errors.append(f"{where} 缺少 {field}")
        seed_case_ids = charter.get("seed_case_ids")
        if not isinstance(seed_case_ids, list) or not seed_case_ids or not set(seed_case_ids) <= case_ids:
            errors.append(f"{where} seed_case_ids 必须引用已有用例")
        if not isinstance(charter.get("focuses"), list) or not charter.get("focuses"):
            errors.append(f"{where} 缺少 focuses")
        if not isinstance(charter.get("stop_conditions"), list) or not charter.get("stop_conditions"):
            errors.append(f"{where} 缺少 stop_conditions")
    if plan.get("mode") == "CASES_WITH_EXPLORATION" and not charters:
        errors.append("CASES_WITH_EXPLORATION 至少需要一个模块探索任务")

    benchmarks = plan.get("historical_benchmarks", [])
    if not isinstance(benchmarks, list):
        errors.append("historical_benchmarks 必须为数组")
        benchmarks = []
    benchmark_ids: set[str] = set()
    verified_knowledge = verified_knowledge_ids()
    for index, benchmark in enumerate(benchmarks):
        where = f"historical_benchmarks[{index}]"
        if not isinstance(benchmark, dict):
            errors.append(f"{where} 必须为对象")
            continue
        benchmark_id = benchmark.get("id")
        if not benchmark_id or benchmark_id in benchmark_ids:
            errors.append(f"{where} id 缺失或重复")
            continue
        benchmark_ids.add(benchmark_id)
        for field in ("knowledge_ref", "title", "risk", "check"):
            if not benchmark.get(field):
                errors.append(f"{where} 缺少 {field}")
        if benchmark.get("knowledge_ref") not in verified_knowledge:
            errors.append(f"{where}.knowledge_ref 不是知识库中已验证卡片")
        if benchmark.get("risk") not in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}:
            errors.append(f"{where} risk 非法")
        target_assertions, target_focuses = validate_runtime_targets(
            benchmark, where, assertion_ids_by_case(plan), {item.get("id"): item for item in charters if isinstance(item, dict)}, errors
        )
        if not (target_assertions or target_focuses):
            errors.append(f"{where} 缺少具体断言或探索焦点")

    errors.extend(validate_code_review(plan))

    scan_secrets(plan, "release-plan", errors)
    return errors, plan

