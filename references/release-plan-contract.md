# release-plan.json 契约

`release-plan.json` 是执行前唯一机器事实源，schema 为 `3.2`。

## 顶层字段

```json
{
  "schema_version": "3.2",
  "requirement": {
    "name": "需求名",
    "environment": "test",
    "base_url": "https://example.test",
    "build_id": "unknown",
    "commit_hash": "unknown",
    "source_documents": [],
    "implementation_sources": []
  },
  "mode": "CASES_WITH_EXPLORATION",
  "authorization": {
    "status": "PENDING",
    "approved_at": null,
    "allowed_mutations": [],
    "approved_scope_exclusions": []
  },
  "worker_pool": {
    "parallel_preference": "multi_endpoint_first",
    "requested_endpoints": 2,
    "serial_fallback": true,
    "batch_size": 20
  },
  "risks": [],
  "code_review": {
    "status": "NOT_APPLICABLE",
    "trigger_reason": "未提供实现代码",
    "repositories": [],
    "findings": [],
    "quality_checks": [],
    "testability": {"status": "NOT_APPLICABLE", "manifest": [], "gaps": []}
  },
  "scripts": [],
  "exploration_charters": [],
  "historical_benchmarks": [],
  "source_manifests": [],
  "test_design": {},
  "cases": []
}
```

## 条件代码审查

`code_review.status` 允许 `NOT_APPLICABLE`、`COMPLETED`、`BLOCKED`。有代码输入时使用 `capture_code_scope.py` 锁定仓库范围：

```json
{
  "status": "COMPLETED",
  "trigger_reason": "提供了技术方案和前后端仓库",
    "basis_documents": [{
      "role": "PRD",
      "path": "D:\\code\\testcase\\需求\\prd-slim.md",
      "sha256": "..."
    }],
  "repositories": [{
    "id": "frontend",
    "path": "D:\\code\\web",
    "base_ref": "main",
    "head_ref": "feature/x",
    "base_commit": "...",
    "head_commit": "...",
    "diff_sha256": "...",
    "changed_files": ["src/x.ts"],
    "dirty_worktree": false,
    "dirty_paths": [],
    "file_reviews": [{
      "path": "src/x.ts",
      "status": "REVIEWED",
      "summary": "已核对输入限制分支与 PRD 边界"
    }]
  }],
  "checks": [{
    "id": "CR-CHECK-001",
    "module": "上传",
    "dimension": "状态清理",
    "precondition": "先选合法文件，再选择非法文件",
    "expected": "旧文件状态被清理，不可提交旧值",
    "source_refs": ["PRD#上传", "src/upload.ts:80"]
  }],
  "findings": [{
    "id": "CR-001",
    "severity": "HIGH",
    "category": "CODE_DEFECT",
    "confidence": "CONFIRMED",
    "repository_id": "frontend",
    "title": "非法重选后旧文件未清理",
    "location": "src/upload.ts:80",
    "mechanism": "校验失败直接 return，未清空旧值",
    "evidence": ["失败分支缺少状态清理"],
    "trigger": "合法文件后重选非法文件",
    "recommendation": "失败分支清空 file/preview",
    "disposition": "MUST_FIX",
    "runtime_validation": "REQUIRED",
    "target_assertions": [{"case_id": "TC-UPLOAD-008", "assertion_id": "ASSERT-INPUT-RESET"}],
    "target_exploration_focuses": []
  }],
  "open_questions": []
}
```

`basis_documents` 必须锁定输入文档路径、角色与摘要。提交差异和未提交文件必须逐项写入 `file_reviews`；`EXCLUDED` 还要写 `reason`。运行时验证允许 `REQUIRED` 或 `NOT_TESTABLE`；前者必须映射到具体 `case_id/assertion_id` 或 `exploration_id/focus`，后者必须说明原因。`CODE_DEFECT + CONFIRMED` 必须为 `MUST_FIX`，不得被 UI PASS 降级。产品确认和上线协同发现必须写入 `open_questions` 并关联 finding。

`COMPLETED` 代码审查还必须记录质量验证和可测性清单：

```json
{
  "quality_checks": [{
    "id": "QC-UNIT-001",
    "kind": "UNIT",
    "status": "PASSED",
    "scope": "本次收藏状态持久化分支",
    "command": "npm test -- collection-state",
    "evidence": ["collection-state.spec.ts: 4 passed"],
    "critical_paths": ["收藏写入与刷新恢复"],
    "effectiveness": "TARGETED_CHANGE_KILLED",
    "finding_ids": []
  }],
  "testability": {
    "status": "COMPLETE",
    "manifest": [{
      "id": "TESTABILITY-API-001",
      "kind": "API",
      "name": "收藏状态查询接口",
      "source_refs": ["src/api/collection.ts:18"],
      "test_implication": "刷新后校验接口和页面状态一致",
      "verification_route": "HYBRID",
      "status": "READY",
      "target_assertions": [{"case_id": "TC-001", "assertion_id": "ASSERT-1"}],
      "target_exploration_focuses": []
    }],
    "gaps": []
  }
}
```

`quality_checks.kind` 为 `STATIC`、`TYPE` 或 `UNIT`，状态为 `PASSED`、`FAILED`、`NOT_AVAILABLE` 或 `NOT_RUN`。已执行项必须有命令和证据；不可执行项必须有 `reason`。`UNIT` 的 `effectiveness` 为 `MUTATION_KILLED`、`TARGETED_CHANGE_KILLED`、`ASSERTION_REVIEWED`、`NOT_APPLICABLE` 或 `UNKNOWN`。失败质量检查必须关联 CR finding。

`testability.manifest.kind` 为 `API`、`DATA_CHANGE`、`CACHE`、`CONFIG`、`INTEGRATION` 或 `TEST_DATA`。每项提供来源、测试影响和验证路由；`READY` 必须映射具体断言或探索焦点，`PENDING` 必须给出 `blocking_reason`。它取代独立转测清单，仍是 `release-plan.json` 的一部分。

## 用例字段

## 测试设计依据与覆盖

`test_design` 将原始需求、精简工作索引和覆盖映射留在同一计划中，不创建旁路表：

```json
{
  "status": "COMPLETE",
  "basis": [
    {"id": "BASIS-PRD", "role": "ORIGINAL_PRD", "path": "D:\\code\\testcase\\需求\\prd.md", "sha256": "..."},
    {"id": "BASIS-SLIM", "role": "WORKING_INDEX", "path": "D:\\code\\testcase\\需求\\prd-slim.md", "sha256": "..."}
  ],
  "coverage": [
    {"id": "COV-REQ-001", "kind": "RULE", "source_ref": "prd.md#REQ-001", "status": "COVERED", "case_ids": ["TC-001"]},
    {"id": "COV-TABLE-01", "kind": "TABLE_ROW", "source_ref": "prd.md#状态表/行3", "status": "NEEDS_DECISION", "decision_blocker": "PRD 未定义取消后状态"}
  ],
  "matrices": [
    {"id": "MATRIX-ROLE", "source_ref": "roles.xlsx#权限", "strategy": "PAIRWISE", "case_ids": ["TC-002", "TC-003"], "uncovered": [], "uncovered_reason": ""}
  ],
  "baselines": [
    {"id": "BASE-ONLINE", "source_ref": "线上 2026-08-10 截图/接口记录", "status": "AVAILABLE"}
  ]
}
```

`COMPLETE` 必须同时引用 `ORIGINAL_PRD` 和 `WORKING_INDEX`；外部已评审用例可使用 `EXTERNAL_FINAL_CASES`，但必须登记 `CASE_DOCUMENT`。`coverage.kind` 为 `RULE`、`TABLE_ROW` 或 `MATRIX_BRANCH`；每项要么映射已有用例，要么标 `NEEDS_DECISION`。矩阵策略仅允许 `FULL`、`PAIRWISE`、`BRANCH`、`EQUIVALENCE`。

## 用例字段

```json
{
  "id": "TC-001",
  "source": "USER_PROVIDED",
  "source_ref": "cases.xlsx#TC-001",
  "title": "点击收藏后状态持久化",
  "priority": "P0",
  "test_level": "L0",
  "preconditions_text": "已登录，模板未收藏",
  "steps_text": "1. 点击收藏；2. 刷新页面",
  "expected_text": "刷新后仍为已收藏",
  "test_data_text": "模板=qa-template-001；初始收藏状态=否",
  "requirement_ids": ["REQ-001"],
  "execution": {
    "contract_status": "COMPILED",
    "interactive": true,
    "session_profile": "account-a",
    "execution_lane": "account-a-main",
    "state_phase": "query",
    "endpoint_preference": "any",
    "depends_on_case_ids": [],
    "exclusive_resources": ["account-a", "template:test"],
    "test_data_required": true,
    "test_data": {"template": "qa-unique-template"},
    "route": "BROWSER",
    "route_note": "",
    "evidence_level": "strong",
    "required_actions": [
      {"id": "ACT-1", "type": "click", "source_step_id": "SOURCE-STEP-1"},
      {"id": "ACT-2", "type": "reload", "source_step_id": "SOURCE-STEP-2"}
    ],
    "steps": [
      {
        "id": "STEP-1",
        "instruction": "收藏模板并刷新",
        "actions": ["ACT-1", "ACT-2"],
        "assertions": [
          {
            "id": "ASSERT-1",
            "type": "dom",
            "condition": "state_equals",
            "expected": "collected",
            "core": true,
            "source_step_id": "SOURCE-STEP-2"
          }
        ]
      }
    ]
  }
}
```

`source` 允许 `USER_PROVIDED`、`WORKFLOW_GENERATED`、`MODEL_SUPPLEMENTED`。`test_level` 为 L0/L1/L2，表示执行顺序，不等于 priority。`test_data_text` 是人工可读的具体值或构造规格；`execution.test_data` 是脚本和执行需要的结构化数据。导入器只写 `RAW_IMPORTED`，模型完成语义编译后才改为 `COMPILED`；无法确定时使用 `NEEDS_DECISION` 并记录 `decision_blocker`，它不阻塞其他用例。

`execution.route` 为 `BROWSER`、`API`、`DATA`、`HYBRID`、`MANUAL` 或 `SPECIAL_TOOL`。非 `BROWSER` 路由必须写 `route_note`；实际 API/数据操作仍只能调用顶层已登记脚本。

交互用例必须有动作；所有范围内用例必须有断言。核心断言必须有明确 expected 和来源步骤。

## Python 步骤

执行步骤可包含：

```json
{
  "id": "STEP-2",
  "instruction": "校验持久化状态",
  "python": {
    "script_ref": "verify-template-state",
    "args": {"template_id": "{{template_id}}"}
  },
  "assertions": []
}
```

`script_ref` 必须存在于顶层 `scripts`，mutating 脚本必须列入授权清单。

## 模块探索与历史缺陷基准

`CASES_WITH_EXPLORATION` 必须登记至少一个模块探索任务。探索任务不是开放式测试，必须明确模块、目标、seed 用例、关注点、停止条件、账号态、状态阶段和证据级别：

```json
{
  "id": "EXP-001",
  "module": "模板搜索",
  "objective": "检查搜索状态在连续输入与刷新后的边界行为",
  "seed_case_ids": ["TC-021"],
  "focuses": ["连续输入", "清空条件", "刷新持久化"],
  "stop_conditions": ["完成关注点", "发现确认缺陷"],
  "session_profile": "account-a",
  "state_phase": "query",
  "evidence_level": "strong"
}
```

历史缺陷基准只可引用 `_index.md` 中状态为 `verified` 的知识卡，并必须映射到具体断言或探索焦点：

```json
{
  "id": "HB-001",
  "knowledge_ref": "KB-TH-003",
  "title": "边界值回归",
  "risk": "HIGH",
  "check": "输入临界值与状态回滚",
  "target_assertions": [{"case_id": "TC-021", "assertion_id": "ASSERT-SEARCH-BOUNDARY"}],
  "target_exploration_focuses": [{"exploration_id": "EXP-001", "focus": "连续输入"}]
}
```

## 源清单

每个用户或工作流用例来源必须登记：

```json
{
  "source_path": "D:\\code\\testcase\\需求\\test-cases-final.md",
  "source_sha256": "...",
  "case_source": "USER_PROVIDED",
  "case_count": 135,
  "case_fingerprints": {"TC-001": "..."}
}
```

指纹只覆盖不可改写的原始字段。最终门禁重新读取源文件并核对摘要、数量、ID 和逐条指纹。

## 脚本登记

每条脚本必须登记 `id`、绝对 `path`、`sha256`、`purpose`、`operation`、`params` 和 `timeout_seconds`。执行前再次核对文件摘要；mutating 脚本还需要授权和 cleanup。
