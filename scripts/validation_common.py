"""计划与 Run 校验共用的常量、JSON、时间和证据工具。"""

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any


CASE_SOURCES = {"USER_PROVIDED", "WORKFLOW_GENERATED", "MODEL_SUPPLEMENTED"}
CASE_STATUSES = {
    "PASS",
    "CONFIRMED_FAILED",
    "BLOCKED",
    "BLOCKED_BY_BUG",
    "AUTOMATION_ERROR",
    "NOT_RUN",
    "NEEDS_DECISION",
}
NOT_RUN_REASONS = {"MANUAL_ONLY", "OUT_OF_SCOPE", "CROSS_TIME_WINDOW"}
INSIGHT_TYPES = {"OBSERVED_RISK", "IMPLEMENTATION_RISK", "OPEN_QUESTION"}
RISK_LEVELS = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
DEFECT_SEVERITIES = {"BLOCKER", "HIGH", "MEDIUM", "LOW"}
ANOMALY_TYPES = {
    "CONSOLE_ERROR",
    "PAGE_ERROR",
    "REQUEST_FAILURE",
    "UNEXPECTED_HTTP_ERROR",
    "UNEXPECTED_NAVIGATION",
    "UNEXPECTED_DIALOG",
    "UNEXPECTED_TOAST",
    "STATE_DEVIATION",
}
ANOMALY_STATUSES = {
    "OPEN",
    "EXPECTED",
    "DISMISSED",
    "CONFIRMED_DEFECT",
    "AUTOMATION_ERROR",
    "ENVIRONMENT",
    "REQUIREMENT_GAP",
}
DEFECT_SOURCES = {"PLANNED_ASSERTION_FAILURE", "CONFIRMED_ANOMALY"}
DEFECT_STATUSES = {"OPEN", "ACKNOWLEDGED", "FIXED", "WONT_FIX"}
EXPLORATION_STATUSES = {"NO_NEW_DEFECT", "DEFECT_CONFIRMED", "BLOCKED", "AUTOMATION_ERROR", "NOT_RUN"}
STABILITIES = {"STABLE", "FLAKY"}
PLACEHOLDER = re.compile(r"^(?:需|需要|待|尚待|未).*(?:验证|执行|确认|测试).*$", re.I)
WEAK_ASSERTION = re.compile(
    r"(?:仅|只).{0,16}(?:确认|检查|验证).{0,20}(?:存在|显示|入口)|"
    r"(?:存在|显示).{0,24}(?:表明|说明).{0,16}(?:必填|可用|正常)|"
    r"(?:未实际|无法).{0,16}(?:验证|操作)|"
    r"(?:默认|当前).{0,16}(?:分辨率|状态).{0,16}(?:正常|可用)",
    re.I,
)
INTERACTIVE = re.compile(
    r"点击|输入|上传|悬停|移入|移出|选择|刷新|删除|新建|拖拽|粘贴|键盘|"
    r"\b(click|fill|type|upload|hover|select|reload|delete|create|drag|paste|press)\b",
    re.I,
)
SECRET_KEY = re.compile(r"(?:password|passwd|pwd|secret|token|cookie)", re.I)
SECRET_METADATA_KEYS = {"credential_ref", "sensitive_fields"}
FORBIDDEN_SCRIPT_PARAMS = {"table", "where", "sql", "command", "cmd"}


def load_json(path: Path, errors: list[str]) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        errors.append(f"无法读取 {path}: {exc}")
        return {}
    if not isinstance(value, dict):
        errors.append(f"{path.name} 顶层必须是对象")
        return {}
    return value


def parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def scan_secrets(value: Any, location: str, errors: list[str]) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            child_location = f"{location}.{key}"
            if key not in SECRET_METADATA_KEYS and SECRET_KEY.search(str(key)) and child not in (None, "", [], {}):
                errors.append(f"{child_location} 疑似包含明文敏感信息")
            scan_secrets(child, child_location, errors)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            scan_secrets(child, f"{location}[{index}]", errors)


def validate_evidence(values: Any, run_dir: Path, location: str, errors: list[str]) -> None:
    if not isinstance(values, list) or not values:
        errors.append(f"{location} 必须包含证据引用")
        return
    for index, value in enumerate(values):
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{location}[{index}] 必须是非空相对路径")
            continue
        relative = Path(value)
        if relative.is_absolute():
            errors.append(f"{location}[{index}] 必须是相对路径")
            continue
        resolved = (run_dir / relative).resolve()
        try:
            resolved.relative_to(run_dir)
        except ValueError:
            errors.append(f"{location}[{index}] 越出 Run 目录")
            continue
        if not resolved.is_file():
            errors.append(f"{location}[{index}] 证据不存在: {value}")


def load_receipt(value: Any, run_dir: Path, location: str, expected: dict[str, Any], errors: list[str]) -> dict:
    if not isinstance(value, str) or not value:
        errors.append(f"{location} 缺少执行回执")
        return {}
    relative = Path(value)
    if relative.is_absolute():
        errors.append(f"{location} 回执必须是相对路径")
        return {}
    receipt_path = (run_dir / relative).resolve()
    try:
        receipt_path.relative_to(run_dir / "evidence" / "receipts")
    except ValueError:
        errors.append(f"{location} 回执必须位于 evidence/receipts")
        return {}
    receipt = load_json(receipt_path, errors)
    for field, expected_value in expected.items():
        if receipt.get(field) != expected_value:
            errors.append(f"{location} 回执 {field} 不匹配")
    for field in ("producer", "call_ref", "started_at", "finished_at"):
        if not receipt.get(field):
            errors.append(f"{location} 回执缺少 {field}")
    start, finish = parse_time(receipt.get("started_at")), parse_time(receipt.get("finished_at"))
    if not start or not finish or finish < start:
        errors.append(f"{location} 回执时间非法")
    return receipt


def receipt_within_batch(receipt: dict, batch: dict, location: str, errors: list[str]) -> None:
    start, finish = parse_time(batch.get("started_at")), parse_time(batch.get("finished_at"))
    receipt_start, receipt_finish = parse_time(receipt.get("started_at")), parse_time(receipt.get("finished_at"))
    if start and finish and receipt_start and receipt_finish and (receipt_start < start or receipt_finish > finish):
        errors.append(f"{location} 回执时间越出批次执行区间")
